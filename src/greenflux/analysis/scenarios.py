"""Per-period weather aggregation + a Monte Carlo scenario ensemble for planning.

Aggregates raw weather into per-day (mean outdoor temperature, solar light sum) buckets, then
draws a Monte Carlo ensemble of (weather, gas-price) scenarios. Each sampled scenario carries
uniform weight 1/N — the Monte Carlo / sample-average-approximation estimator of the
expectation, so no per-scenario probability need be computed. The RNG is seeded for
reproducibility. Weather perturbations use day-to-day variability estimated from the dataset
itself (temperature via a stationary AR(1) process for realistic cold/warm spells, plus a
per-scenario seasonal offset; solar via a per-day lognormal multiplier); the gas price is a
per-scenario lognormal draw.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from greenflux.weather.schema import WeatherDataset

# PAR is ~45% of global shortwave; 1 J of PAR ~ 4.57 umol of photons.
_PAR_FRACTION = 0.45
_UMOL_PER_J_PAR = 4.57


@dataclass(frozen=True)
class PeriodWeather:
    """Aggregated exogenous drivers for one planning period."""

    mean_outdoor_temperature_c: float
    solar_light_sum_mol_m2_day: float
    days: float


@dataclass(frozen=True)
class PlanningScenario:
    """One realization: per-period weather + a gas price + its probability."""

    period_outdoor_temperature_c: tuple[float, ...]
    period_solar_light_sum_mol_m2_day: tuple[float, ...]
    gas_price_per_kwh: float
    probability: float
    spot_price_per_kg: float | None = None


def aggregate_weather_to_periods(
    weather: WeatherDataset, *, period_days: float
) -> tuple[PeriodWeather, ...]:
    """Bucket weather records into fixed-length periods; mean temp + daily light sum."""

    if not weather.records:
        raise ValueError("weather dataset is empty")
    period_s = period_days * 86400.0
    t0 = weather.records[0].time_s
    buckets: dict[int, list] = {}
    for record in weather.records:
        idx = int((record.time_s - t0) // period_s)
        buckets.setdefault(idx, []).append(record)

    periods = []
    for idx in sorted(buckets):
        recs = buckets[idx]
        temps = [r.temperature_c for r in recs if r.temperature_c is not None]
        # integrate PAR photon flux over the bucket -> mol/m2, then per day
        ghi = np.array([(r.global_horizontal_w_m2 or 0.0) for r in recs], dtype=float)
        # assume uniform record spacing within the bucket
        if len(recs) > 1:
            dt_s = (recs[-1].time_s - recs[0].time_s) / (len(recs) - 1)
        else:
            dt_s = period_s
        par_umol_m2 = float(np.sum(ghi * _PAR_FRACTION * _UMOL_PER_J_PAR * dt_s))
        span_days = max((len(recs) * dt_s) / 86400.0, 1e-9)
        light_sum_mol_m2_day = (par_umol_m2 / 1e6) / span_days
        periods.append(
            PeriodWeather(
                mean_outdoor_temperature_c=float(np.mean(temps)) if temps else 0.0,
                solar_light_sum_mol_m2_day=light_sum_mol_m2_day,
                days=span_days,
            )
        )
    return tuple(periods)


def estimate_weather_variability(
    base_periods: tuple[PeriodWeather, ...],
) -> tuple[float, float]:
    """Estimate day-to-day (temperature °C, solar relative) innovation scales from the data.

    Uses first differences of the daily series as a trend-robust estimate of the day-to-day
    innovation standard deviation (dividing by √2 assumes roughly independent daily innovations).
    Returns ``(temperature_daily_sigma_c, solar_relative_sigma)``.
    """

    temps = np.asarray([p.mean_outdoor_temperature_c for p in base_periods], dtype=float)
    solars = np.asarray([p.solar_light_sum_mol_m2_day for p in base_periods], dtype=float)
    if len(temps) < 2:
        return 0.0, 0.0
    temp_sigma = float(np.std(np.diff(temps)) / math.sqrt(2.0))
    mean_solar = float(np.mean(solars))
    solar_sigma = float(np.std(np.diff(solars)) / math.sqrt(2.0))
    solar_relative_sigma = solar_sigma / mean_solar if mean_solar > 0 else 0.0
    return temp_sigma, solar_relative_sigma


def blend_forecast_center(
    realized_periods, base_periods, *, skill_days: float
) -> tuple[PeriodWeather, ...]:
    """Centre a forecast on the truth near-term and on climatology far out.

    Forecast skill is correlation with what will actually happen, not merely a narrower spread:
    a sharp ensemble centred on climatology is *confidently wrong*. The centre therefore decays
    from the realized path to the climatological base as ``exp(-lead / skill_days)``.
    ``skill_days <= 0`` disables it and returns the base unchanged (no forecast information).
    """

    if skill_days <= 0.0:
        return tuple(base_periods)
    n = min(len(realized_periods), len(base_periods))
    weights = np.exp(-np.arange(n, dtype=float) / skill_days)
    blended = []
    for i in range(n):
        w = float(weights[i])
        realized, base = realized_periods[i], base_periods[i]
        blended.append(
            PeriodWeather(
                mean_outdoor_temperature_c=w * realized.mean_outdoor_temperature_c
                + (1.0 - w) * base.mean_outdoor_temperature_c,
                solar_light_sum_mol_m2_day=w * realized.solar_light_sum_mol_m2_day
                + (1.0 - w) * base.solar_light_sum_mol_m2_day,
                days=base.days,
            )
        )
    return tuple(blended)


def sample_scenarios(
    base_periods: tuple[PeriodWeather, ...],
    *,
    n_scenarios: int,
    seed: int,
    temperature_season_sigma_c: float,
    temperature_ar1_rho: float,
    temperature_daily_sigma_c: float,
    solar_relative_sigma: float,
    solar_season_sigma: float,
    gas_price_mean: float,
    gas_price_sigma_log: float,
    spot_price_mean: float | None = None,
    spot_price_sigma_log: float = 0.0,
    forecast_skill_days: float = 0.0,
    forecast_day1_sigma_c: float | None = None,
) -> tuple[PlanningScenario, ...]:
    """Draw a Monte Carlo ensemble of weather × gas-price scenarios (each weighted 1/N).

    Per scenario: a seasonal temperature offset ``N(0, σ_season)`` plus a stationary AR(1)
    daily deviation (marginal std ``σ_day``, persistence ``ρ``) → realistic cold/warm spells;
    a per-scenario seasonal solar scale (lognormal, log-std ``σ_solar_season``, correlated
    across the whole horizon → cloudy/sunny seasons) times a per-day lognormal solar multiplier
    (relative std ``σ_solar``, mean 1); and a lognormal gas price with mean ``gas_price_mean``
    and log-std ``σ_log``. The seasonal solar scale is what creates scenario-level spread in
    *cumulative* production (per-day noise averages out over a long horizon).

    **Forecast skill.** With ``forecast_skill_days > 0`` the ensemble behaves like a forecast
    rather than like climatology: the AR(1) deviation starts from the *known* current state (with
    only ``forecast_day1_sigma_c`` of day-1 error) and the climatological offset is ramped in as
    ``1 - exp(-lead / forecast_skill_days)``, so spread grows from ~day-1 error to the full
    climatological spread over a couple of weeks. This matters for any receding-horizon study: with
    the default flat ensemble the planner is equally ignorant about tomorrow and about week 12, so
    re-planning can never gain from better information.
    """

    if n_scenarios <= 0:
        raise ValueError("n_scenarios must be positive")
    rng = np.random.default_rng(seed)
    n_days = len(base_periods)
    base_temp = np.asarray([p.mean_outdoor_temperature_c for p in base_periods], dtype=float)
    base_solar = np.asarray([p.solar_light_sum_mol_m2_day for p in base_periods], dtype=float)
    rho = float(temperature_ar1_rho)
    innov_std = temperature_daily_sigma_c * math.sqrt(max(0.0, 1.0 - rho * rho))
    probability = 1.0 / n_scenarios

    scenarios = []
    for _ in range(n_scenarios):
        # seasonal offset (inter-scenario shift) + AR(1) daily deviations
        offset = rng.normal(0.0, temperature_season_sigma_c)
        deviations = np.empty(n_days)
        if forecast_skill_days > 0.0:
            # start from today's KNOWN state: only day-1 forecast error, then diffuse
            start_sigma = (
                forecast_day1_sigma_c
                if forecast_day1_sigma_c is not None
                else 0.5 * temperature_daily_sigma_c
            )
            prev = rng.normal(0.0, start_sigma) if n_days else 0.0
        else:
            prev = rng.normal(0.0, temperature_daily_sigma_c) if n_days else 0.0
        for day in range(n_days):
            if day == 0:
                deviations[day] = prev
            else:
                prev = rho * prev + rng.normal(0.0, innov_std)
                deviations[day] = prev
        if forecast_skill_days > 0.0:
            # climatological uncertainty is not knowable at short lead times: ramp it in
            skill = 1.0 - np.exp(-np.arange(n_days, dtype=float) / forecast_skill_days)
            temperature = base_temp + offset * skill + deviations
        else:
            temperature = base_temp + offset + deviations

        # seasonal solar scale (correlated across the horizon) × per-day lognormal multiplier
        ss = solar_season_sigma
        season_scale = math.exp(rng.normal(0.0, ss) - 0.5 * ss * ss) if ss > 0 else 1.0
        s = solar_relative_sigma
        solar_mult = np.exp(rng.normal(0.0, s, size=n_days) - 0.5 * s * s)
        if forecast_skill_days > 0.0:
            skill = 1.0 - np.exp(-np.arange(n_days, dtype=float) / forecast_skill_days)
            season_profile = 1.0 + (season_scale - 1.0) * skill
        else:
            season_profile = season_scale
        solar = np.maximum(0.0, base_solar * season_profile * solar_mult)

        # lognormal gas price with mean gas_price_mean
        g = gas_price_sigma_log
        gas_price = gas_price_mean * math.exp(rng.normal(0.0, g) - 0.5 * g * g)

        # the SALE price is uncertain too: this is what a forward contract exists to remove
        spot_price = None
        if spot_price_mean is not None:
            sp = spot_price_sigma_log
            spot_price = spot_price_mean * math.exp(rng.normal(0.0, sp) - 0.5 * sp * sp)

        scenarios.append(
            PlanningScenario(
                period_outdoor_temperature_c=tuple(float(x) for x in temperature),
                period_solar_light_sum_mol_m2_day=tuple(float(x) for x in solar),
                gas_price_per_kwh=float(gas_price),
                probability=probability,
                spot_price_per_kg=None if spot_price is None else float(spot_price),
            )
        )
    return tuple(scenarios)
