"""A stagewise weather process that preserves information across replans.

The baseline :mod:`greenflux.analysis.scenarios` sampler restarts its AR(1) deviation from
``N(0, day1_sigma)`` (lines 190-197) and re-draws its season offset (line 186) for every replan.
Consequently, a grower eight weeks into a cold winter plans from the same prior they started with.
This module instead carries the AR(1) deviation and shrinkage point estimates of the temperature
and solar season factors, so future scenarios are conditional on the observed history.  The
baseline module is deliberately untouched because it remains the comparison point for the planning
studies.

The season estimates are point estimates that condition the sampler, not belief states placed in
an optimiser's state vector.  Temperature shrinkage uses the first-order effective count
``n_eff = n * (1 - rho) / (1 + rho)`` because the AR(1) residuals are autocorrelated.  Treating them
as independent would make the remaining temperature-season standard deviation 2.29 times too
sharp at ``n=40`` and ``rho=0.7``.  This correction is still an approximation to the residual
likelihood, rather than an exact AR(1) posterior.  Solar multipliers are iid, so their shrinkage
uses the raw observation count.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np

from greenflux.analysis.scenarios import PeriodWeather, PlanningScenario


@dataclass(frozen=True)
class WeatherProcess:
    """The stagewise weather process: carried AR(1) deviation plus learned season factors."""

    temperature_ar1_rho: float
    temperature_daily_sigma_c: float
    temperature_season_sigma_c: float
    solar_relative_sigma: float
    solar_season_sigma: float
    gas_price_mean: float
    gas_price_sigma_log: float
    spot_price_mean: float | None = None
    spot_price_sigma_log: float = 0.0
    forecast_day1_sigma_c: float | None = None

    def __post_init__(self) -> None:
        """Validate process parameters before the process is sampled or advanced."""

        numeric_fields = (
            ("temperature_ar1_rho", self.temperature_ar1_rho),
            ("temperature_daily_sigma_c", self.temperature_daily_sigma_c),
            ("temperature_season_sigma_c", self.temperature_season_sigma_c),
            ("solar_relative_sigma", self.solar_relative_sigma),
            ("solar_season_sigma", self.solar_season_sigma),
            ("gas_price_mean", self.gas_price_mean),
            ("gas_price_sigma_log", self.gas_price_sigma_log),
            ("spot_price_mean", self.spot_price_mean),
            ("spot_price_sigma_log", self.spot_price_sigma_log),
            ("forecast_day1_sigma_c", self.forecast_day1_sigma_c),
        )
        for name, value in numeric_fields:
            if value is not None and not math.isfinite(value):
                raise ValueError(f"{name} must be finite; got {value}")

        if not 0.0 <= self.temperature_ar1_rho < 1.0:
            raise ValueError(
                "temperature_ar1_rho must be in [0, 1); "
                f"got {self.temperature_ar1_rho}"
            )
        sigmas = (
            ("temperature_daily_sigma_c", self.temperature_daily_sigma_c),
            ("temperature_season_sigma_c", self.temperature_season_sigma_c),
            ("solar_relative_sigma", self.solar_relative_sigma),
            ("solar_season_sigma", self.solar_season_sigma),
            ("gas_price_sigma_log", self.gas_price_sigma_log),
            ("spot_price_sigma_log", self.spot_price_sigma_log),
        )
        for name, value in sigmas:
            if value < 0.0:
                raise ValueError(f"{name} must be non-negative; got {value}")
        if self.forecast_day1_sigma_c is not None and self.forecast_day1_sigma_c < 0.0:
            raise ValueError(
                "forecast_day1_sigma_c must be non-negative when set; "
                f"got {self.forecast_day1_sigma_c}"
            )
        if self.gas_price_mean <= 0.0:
            raise ValueError(f"gas_price_mean must be positive; got {self.gas_price_mean}")

    def initial_state(self, *, day_index: int = 0) -> WeatherProcessState:
        """Return the prior-mean state, leaving all prior uncertainty for scenario draws."""

        return WeatherProcessState(
            day_index=day_index,
            temperature_deviation_c=0.0,
            temperature_season_offset_c=0.0,
            solar_season_log_scale=0.0,
            n_observed=0,
            temperature_residual_sum_c=0.0,
            solar_log_ratio_sum=0.0,
        )

    def advance(
        self,
        state: WeatherProcessState,
        *,
        observed_temperature_c: float,
        observed_solar_mol_m2_day: float,
        base: PeriodWeather,
    ) -> WeatherProcessState:
        """Condition the process on one observed day and return its next immutable state.

        The season factor is a shrinkage point estimate used to condition the sampler, not a
        posterior distribution added to an optimiser's state vector.  Temperature AR(1) residuals
        are autocorrelated, so that estimate replaces the raw observation count with
        ``n_eff = n * (1 - rho) / (1 + rho)``.  This first-order effective-sample-size correction
        avoids severe over-confidence (2.29x too sharp at ``n=40`` and ``rho=0.7``), but it is not
        an exact AR(1) likelihood.  Solar multipliers are iid and use the raw count.
        """

        # A single non-finite observation would silently poison the carried state and every
        # downstream scenario (rng.normal(nan, sigma) is nan), so reject it before it enters
        # the residual sums — the same validate-preconditions-at-the-top rule as __post_init__.
        for name, value in (
            ("observed_temperature_c", observed_temperature_c),
            ("observed_solar_mol_m2_day", observed_solar_mol_m2_day),
            ("base.mean_outdoor_temperature_c", base.mean_outdoor_temperature_c),
            ("base.solar_light_sum_mol_m2_day", base.solar_light_sum_mol_m2_day),
        ):
            if not math.isfinite(value):
                raise ValueError(f"{name} must be finite; got {value}")

        residual = observed_temperature_c - base.mean_outdoor_temperature_c
        n_observed = state.n_observed + 1
        residual_sum = state.temperature_residual_sum_c + residual
        temperature_offset = self._shrunk_temperature_offset(
            residual_sum=residual_sum,
            n_observed=n_observed,
        )

        tiny = float.fromhex("0x1.0p-1022")
        log_ratio = math.log(
            max(observed_solar_mol_m2_day, tiny)
            / max(base.solar_light_sum_mol_m2_day, tiny)
        )
        solar_log_ratio_sum = state.solar_log_ratio_sum + log_ratio
        solar_scale = self._shrunk_solar_scale(
            log_ratio_sum=solar_log_ratio_sum,
            n_observed=n_observed,
        )

        return WeatherProcessState(
            day_index=state.day_index + 1,
            temperature_deviation_c=residual - temperature_offset,
            temperature_season_offset_c=temperature_offset,
            solar_season_log_scale=solar_scale,
            n_observed=n_observed,
            temperature_residual_sum_c=residual_sum,
            solar_log_ratio_sum=solar_log_ratio_sum,
        )

    def remaining_season_sigma_c(self, state: WeatherProcessState) -> float:
        """Return the temperature-season posterior standard deviation after observations."""

        return self._remaining_sigma(
            prior_sigma=self.temperature_season_sigma_c,
            observation_sigma=self.temperature_daily_sigma_c,
            n_observed=state.n_observed,
        )

    def remaining_solar_season_sigma(self, state: WeatherProcessState) -> float:
        """Return the solar-season log-scale posterior standard deviation."""

        return self._remaining_sigma(
            prior_sigma=self.solar_season_sigma,
            observation_sigma=self.solar_relative_sigma,
            n_observed=state.n_observed,
            effective_n_observed=float(state.n_observed),
        )

    def sample_forward(
        self,
        state: WeatherProcessState,
        *,
        base_periods: tuple[PeriodWeather, ...],
        rng: np.random.Generator,
        forecast_skill_days: float = 0.0,
    ) -> PlanningScenario:
        """Draw one future conditional on the process state.

        Unlike the incumbent, the temperature season offset is drawn from
        ``N(offset_hat, remaining_sigma)`` rather than ``N(0, sigma_season)``.  A fresh state has
        ``offset_hat == 0`` and the full prior sigma, so it reduces to the incumbent distribution;
        after observations the draw is re-centred and narrower.  The observed AR(1) deviation is
        treated as exact even though it is anti-correlated with the season estimate inferred from
        the same residual.  Preserving that covariance requires a posterior belief state (a Kalman
        filter), which is outside this point-estimate sampler.

        Declared consequence of treating the deviation as exact while the skill ramp suppresses
        the unresolved season component: at ``n_observed > 0`` the first forecast day is a
        persistence point with **zero cross-scenario variance** (the carried deviation is shared
        and ``skill(0) == 0``).  A fresh state avoids this because each scenario draws its own
        day-1 error.  This under-states near-term risk in replans after the first; keeping the
        full covariance would require the Kalman belief state cut with SDDP.  Phase 4/5 should
        treat the day-0 spread as a declared lower bound, not a measured one.
        """

        if not base_periods:
            raise ValueError("base_periods must not be empty; got 0 periods")

        n_days = len(base_periods)
        base_temp = np.asarray(
            [period.mean_outdoor_temperature_c for period in base_periods], dtype=float
        )
        base_solar = np.asarray(
            [period.solar_light_sum_mol_m2_day for period in base_periods], dtype=float
        )

        # The state estimate re-centres this draw; at the prior it is exactly N(0, season_sigma).
        offset = rng.normal(
            state.temperature_season_offset_c,
            self.remaining_season_sigma_c(state),
        )
        dev0_sigma = (
            self._initial_deviation_sigma(forecast_skill_days=forecast_skill_days)
            if state.n_observed == 0
            else 0.0
        )
        # The carried state fixes the centre after an observation; a fresh state draws per scenario.
        deviation = rng.normal(state.temperature_deviation_c, dev0_sigma)
        deviations = np.empty(n_days)
        innov_std = self.temperature_daily_sigma_c * math.sqrt(
            max(0.0, 1.0 - self.temperature_ar1_rho**2)
        )
        for day in range(n_days):
            if day == 0:
                deviations[day] = deviation
            else:
                deviation = self.temperature_ar1_rho * deviation + rng.normal(
                    0.0, innov_std
                )
                deviations[day] = deviation

        if forecast_skill_days > 0.0:
            skill = 1.0 - np.exp(
                -np.arange(n_days, dtype=float) / forecast_skill_days
            )
        else:
            skill = 1.0
        learned_temperature_offset = state.temperature_season_offset_c
        unresolved_temperature_offset = offset - learned_temperature_offset
        temperature = (
            base_temp
            + learned_temperature_offset
            + unresolved_temperature_offset * skill
            + deviations
        )

        remaining_solar_sigma = self.remaining_solar_season_sigma(state)
        if remaining_solar_sigma > 0.0:
            # The carried solar estimate is known; only the unresolved multiplicative draw ramps.
            season_log_draw = rng.normal(
                state.solar_season_log_scale, remaining_solar_sigma
            )
            unresolved_season_scale = math.exp(
                season_log_draw
                - state.solar_season_log_scale
                - 0.5 * remaining_solar_sigma**2
            )
        else:
            unresolved_season_scale = 1.0
        learned_season_scale = math.exp(state.solar_season_log_scale)
        solar_sigma = self.solar_relative_sigma
        solar_multiplier = np.exp(
            rng.normal(0.0, solar_sigma, size=n_days) - 0.5 * solar_sigma**2
        )
        if forecast_skill_days > 0.0:
            season_profile = learned_season_scale * (
                1.0 + (unresolved_season_scale - 1.0) * skill
            )
        else:
            season_profile = learned_season_scale * unresolved_season_scale
        solar = np.maximum(0.0, base_solar * season_profile * solar_multiplier)

        gas_sigma = self.gas_price_sigma_log
        gas_price = self.gas_price_mean * math.exp(
            rng.normal(0.0, gas_sigma) - 0.5 * gas_sigma**2
        )
        spot_price = None
        if self.spot_price_mean is not None:
            spot_sigma = self.spot_price_sigma_log
            spot_price = self.spot_price_mean * math.exp(
                rng.normal(0.0, spot_sigma) - 0.5 * spot_sigma**2
            )

        return PlanningScenario(
            period_outdoor_temperature_c=tuple(float(x) for x in temperature),
            period_solar_light_sum_mol_m2_day=tuple(float(x) for x in solar),
            gas_price_per_kwh=float(gas_price),
            probability=1.0,
            spot_price_per_kg=None if spot_price is None else float(spot_price),
        )

    def sample_ensemble(
        self,
        state: WeatherProcessState,
        *,
        base_periods: tuple[PeriodWeather, ...],
        n_scenarios: int,
        seed: int,
        forecast_skill_days: float = 0.0,
    ) -> tuple[PlanningScenario, ...]:
        """Draw a deterministic, uniformly weighted ensemble from a carried state."""

        if n_scenarios <= 0:
            raise ValueError(f"n_scenarios must be positive; got {n_scenarios}")
        rng = np.random.default_rng(seed)
        probability = 1.0 / n_scenarios
        return tuple(
            replace(
                self.sample_forward(
                    state,
                    base_periods=base_periods,
                    rng=rng,
                    forecast_skill_days=forecast_skill_days,
                ),
                probability=probability,
            )
            for _ in range(n_scenarios)
        )

    def _effective_observation_count(self, n_observed: int) -> float:
        return n_observed * (1.0 - self.temperature_ar1_rho) / (
            1.0 + self.temperature_ar1_rho
        )

    def _shrunk_temperature_offset(self, *, residual_sum: float, n_observed: int) -> float:
        if self.temperature_season_sigma_c == 0.0:
            return 0.0
        sample_mean = residual_sum / max(n_observed, 1)
        if self.temperature_daily_sigma_c == 0.0:
            return sample_mean
        ratio = (
            self.temperature_daily_sigma_c**2 / self.temperature_season_sigma_c**2
        )
        n_eff = self._effective_observation_count(n_observed)
        return sample_mean * n_eff / (n_eff + ratio)

    def _shrunk_solar_scale(self, *, log_ratio_sum: float, n_observed: int) -> float:
        if self.solar_season_sigma == 0.0:
            return 0.0
        sample_mean = log_ratio_sum / max(n_observed, 1)
        if self.solar_relative_sigma == 0.0:
            return sample_mean
        ratio = self.solar_relative_sigma**2 / self.solar_season_sigma**2
        return sample_mean * n_observed / (n_observed + ratio)

    def _remaining_sigma(
        self,
        *,
        prior_sigma: float,
        observation_sigma: float,
        n_observed: int,
        effective_n_observed: float | None = None,
    ) -> float:
        if prior_sigma == 0.0:
            return 0.0
        if n_observed == 0:
            return prior_sigma
        if observation_sigma == 0.0:
            return 0.0
        ratio = observation_sigma**2 / prior_sigma**2
        n_eff = (
            self._effective_observation_count(n_observed)
            if effective_n_observed is None
            else effective_n_observed
        )
        return prior_sigma / math.sqrt(1.0 + n_eff / ratio)

    def _initial_deviation_sigma(self, *, forecast_skill_days: float) -> float:
        if forecast_skill_days > 0.0:
            return (
                self.forecast_day1_sigma_c
                if self.forecast_day1_sigma_c is not None
                else 0.5 * self.temperature_daily_sigma_c
            )
        return self.temperature_daily_sigma_c


@dataclass(frozen=True)
class WeatherProcessState:
    """What the process carries between stages — the whole point of the phase."""

    day_index: int
    temperature_deviation_c: float
    temperature_season_offset_c: float
    solar_season_log_scale: float
    n_observed: int
    temperature_residual_sum_c: float
    solar_log_ratio_sum: float
