"""The weather process that lets a replan use what it has seen."""

import math
import unittest
from dataclasses import replace

import numpy as np

from greenflux.analysis.scenarios import PeriodWeather, sample_scenarios
from greenflux.analysis.weather_process import WeatherProcess


def _base_periods(n_days=20, *, temperature_c=10.0, solar=8.0):
    return tuple(
        PeriodWeather(
            mean_outdoor_temperature_c=temperature_c,
            solar_light_sum_mol_m2_day=solar,
            days=1.0,
        )
        for _ in range(n_days)
    )


def _process(**overrides):
    fields = dict(
        temperature_ar1_rho=0.7,
        temperature_daily_sigma_c=1.4,
        temperature_season_sigma_c=2.0,
        solar_relative_sigma=0.22,
        solar_season_sigma=0.3,
        gas_price_mean=0.06,
        gas_price_sigma_log=0.25,
        spot_price_mean=2.4,
        spot_price_sigma_log=0.15,
    )
    fields.update(overrides)
    return WeatherProcess(**fields)


class WeatherProcessStateTest(unittest.TestCase):
    def test_the_prior_state_carries_no_information(self):
        process = _process()
        state = process.initial_state()

        self.assertEqual(state.day_index, 0)
        self.assertEqual(state.n_observed, 0)
        self.assertEqual(state.temperature_residual_sum_c, 0.0)
        self.assertEqual(state.solar_log_ratio_sum, 0.0)
        self.assertEqual(state.temperature_deviation_c, 0.0)
        self.assertEqual(state.temperature_season_offset_c, 0.0)
        self.assertEqual(state.solar_season_log_scale, 0.0)
        self.assertEqual(
            process.remaining_season_sigma_c(state),
            process.temperature_season_sigma_c,
        )

    def test_observing_a_warm_day_shifts_the_season_estimate_up(self):
        process = _process()
        base = _base_periods(1)[0]
        residual = 3.0

        state = process.advance(
            process.initial_state(),
            observed_temperature_c=base.mean_outdoor_temperature_c + residual,
            observed_solar_mol_m2_day=base.solar_light_sum_mol_m2_day,
            base=base,
        )

        self.assertGreater(state.temperature_season_offset_c, 0.0)
        self.assertLess(state.temperature_season_offset_c, residual)

    def test_the_season_estimate_converges_on_repeated_evidence(self):
        """Sixty +3 C residuals move the estimate to 2.867 C and sigma to 0.421 C."""

        process = _process()
        base = _base_periods(1)[0]
        state = process.initial_state()
        estimates = []
        remaining = [process.remaining_season_sigma_c(state)]

        for _ in range(60):
            state = process.advance(
                state,
                observed_temperature_c=base.mean_outdoor_temperature_c + 3.0,
                observed_solar_mol_m2_day=base.solar_light_sum_mol_m2_day,
                base=base,
            )
            estimates.append(state.temperature_season_offset_c)
            remaining.append(process.remaining_season_sigma_c(state))

        self.assertGreater(estimates[-1], 2.5)
        self.assertLess(estimates[-1], 3.0)
        self.assertTrue(all(a <= b for a, b in zip(estimates, estimates[1:])))
        self.assertTrue(all(a >= b for a, b in zip(remaining, remaining[1:])))

    def test_the_ar1_carries_what_the_season_does_not_explain(self):
        process = _process()
        base = _base_periods(1)[0]
        residual = 4.0

        state = process.advance(
            process.initial_state(),
            observed_temperature_c=base.mean_outdoor_temperature_c + residual,
            observed_solar_mol_m2_day=base.solar_light_sum_mol_m2_day,
            base=base,
        )

        self.assertEqual(
            state.temperature_deviation_c,
            residual - state.temperature_season_offset_c,
        )

    def test_a_zero_season_sigma_is_not_a_division(self):
        process = _process(temperature_season_sigma_c=0.0, solar_season_sigma=0.0)
        base = _base_periods(1)[0]

        state = process.advance(
            process.initial_state(),
            observed_temperature_c=base.mean_outdoor_temperature_c + 3.0,
            observed_solar_mol_m2_day=2.0 * base.solar_light_sum_mol_m2_day,
            base=base,
        )

        self.assertEqual(state.temperature_season_offset_c, 0.0)
        self.assertEqual(state.solar_season_log_scale, 0.0)
        self.assertEqual(process.remaining_season_sigma_c(state), 0.0)
        self.assertEqual(process.remaining_solar_season_sigma(state), 0.0)

    def test_noiseless_observations_resolve_season_uncertainty(self):
        process = _process(temperature_daily_sigma_c=0.0, solar_relative_sigma=0.0)
        prior = process.initial_state()
        base = _base_periods(1)[0]

        self.assertEqual(
            process.remaining_season_sigma_c(prior), process.temperature_season_sigma_c
        )
        self.assertEqual(
            process.remaining_solar_season_sigma(prior), process.solar_season_sigma
        )
        state = process.advance(
            prior,
            observed_temperature_c=base.mean_outdoor_temperature_c + 3.0,
            observed_solar_mol_m2_day=2.0 * base.solar_light_sum_mol_m2_day,
            base=base,
        )
        self.assertEqual(state.temperature_season_offset_c, 3.0)
        self.assertAlmostEqual(state.solar_season_log_scale, math.log(2.0))
        self.assertEqual(process.remaining_season_sigma_c(state), 0.0)
        self.assertEqual(process.remaining_solar_season_sigma(state), 0.0)

    def test_zero_solar_observations_and_bases_are_guarded(self):
        process = _process()
        zero_base = _base_periods(1, solar=0.0)[0]
        positive_base = _base_periods(1, solar=8.0)[0]

        state = process.advance(
            process.initial_state(),
            observed_temperature_c=10.0,
            observed_solar_mol_m2_day=0.0,
            base=zero_base,
        )
        state = process.advance(
            state,
            observed_temperature_c=10.0,
            observed_solar_mol_m2_day=0.0,
            base=positive_base,
        )

        self.assertTrue(math.isfinite(state.solar_log_ratio_sum))
        self.assertTrue(math.isfinite(state.solar_season_log_scale))

    def test_advance_rejects_non_finite_observations(self):
        """A NaN/Inf observation or base field must fail loudly rather than poison the state."""

        process = _process()
        base = _base_periods(1)[0]
        state = process.initial_state()
        for name, overrides in (
            ("nan temperature", {"observed_temperature_c": math.nan}),
            ("inf temperature", {"observed_temperature_c": math.inf}),
            ("nan solar", {"observed_solar_mol_m2_day": math.nan}),
            ("-inf solar", {"observed_solar_mol_m2_day": -math.inf}),
            ("nan base temperature", {"base": replace(base, mean_outdoor_temperature_c=math.nan)}),
            ("inf base solar", {"base": replace(base, solar_light_sum_mol_m2_day=math.inf)}),
        ):
            kwargs = dict(
                observed_temperature_c=base.mean_outdoor_temperature_c,
                observed_solar_mol_m2_day=base.solar_light_sum_mol_m2_day,
                base=base,
            )
            kwargs.update(overrides)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "finite"):
                process.advance(state, **kwargs)

    def test_invalid_process_parameters_name_the_bad_value(self):
        invalid = (
            ("temperature_ar1_rho", 1.0),
            ("temperature_daily_sigma_c", -1.0),
            ("solar_season_sigma", -0.1),
            ("gas_price_mean", 0.0),
        )
        for name, value in invalid:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, str(value)):
                _process(**{name: value})

    def test_every_numeric_process_parameter_rejects_non_finite_values(self):
        fields = (
            "temperature_ar1_rho",
            "temperature_daily_sigma_c",
            "temperature_season_sigma_c",
            "solar_relative_sigma",
            "solar_season_sigma",
            "gas_price_mean",
            "gas_price_sigma_log",
            "spot_price_mean",
            "spot_price_sigma_log",
            "forecast_day1_sigma_c",
        )
        for name in fields:
            for value in (math.nan, math.inf, -math.inf):
                with self.subTest(name=name, value=value), self.assertRaisesRegex(
                    ValueError, name
                ):
                    _process(**{name: value})

    def test_solar_shrinkage_uses_iid_count_and_is_independent_of_temperature_rho(self):
        n_observed = 10
        log_ratio = math.log(1.5)
        states = []
        for rho in (0.0, 0.7, 0.95):
            process = _process(temperature_ar1_rho=rho)
            state = replace(
                process.initial_state(),
                n_observed=n_observed,
                solar_log_ratio_sum=n_observed * log_ratio,
            )
            states.append(
                (
                    process._shrunk_solar_scale(
                        log_ratio_sum=state.solar_log_ratio_sum,
                        n_observed=state.n_observed,
                    ),
                    process.remaining_solar_season_sigma(state),
                )
            )

        ratio = _process().solar_relative_sigma**2 / _process().solar_season_sigma**2
        expected_scale = log_ratio * n_observed / (n_observed + ratio)
        expected_sigma = _process().solar_season_sigma / math.sqrt(
            1.0 + n_observed / ratio
        )
        for scale, sigma in states:
            self.assertAlmostEqual(scale, expected_scale)
            self.assertAlmostEqual(sigma, expected_sigma)
        self.assertEqual(states[0], states[1])
        self.assertEqual(states[1], states[2])

    def test_temperature_posterior_keeps_the_ar1_effective_count(self):
        state = replace(_process().initial_state(), n_observed=10)

        independent = _process(temperature_ar1_rho=0.0).remaining_season_sigma_c(state)
        persistent = _process(temperature_ar1_rho=0.9).remaining_season_sigma_c(state)

        self.assertGreater(persistent, independent)

    def test_the_ar1_effective_count_reproduces_the_declared_overconfidence(self):
        """At n=40, rho=0.7 the raw-count posterior sd is ~2.29x too sharp; n_eff fixes it.

        The module docstring ships this magnitude claim, so it is reproduced here from simulated
        AR(1) residuals rather than asserted by hand: the n_eff-corrected remaining season sd
        matches the empirical standard error of the season-mean estimate, while the raw-count
        form is about 2.3x too small.
        """

        rng = np.random.default_rng(20260807)
        rho, daily_sigma, n_observed = 0.7, 1.4, 40
        season_sigma = 2.0
        n_trials = 20_000
        sample_means = np.empty(n_trials)
        for trial in range(n_trials):
            innovations = rng.normal(0.0, daily_sigma, size=n_observed)
            series = np.empty(n_observed)
            series[0] = innovations[0]
            for t in range(1, n_observed):
                series[t] = (
                    rho * series[t - 1]
                    + math.sqrt(1.0 - rho**2) * innovations[t]
                )
            sample_means[trial] = series.mean()
        empirical_sd = float(sample_means.std(ddof=1))

        process = _process(
            temperature_ar1_rho=rho,
            temperature_daily_sigma_c=daily_sigma,
            temperature_season_sigma_c=season_sigma,
        )
        ratio = daily_sigma**2 / season_sigma**2
        corrected = season_sigma / math.sqrt(
            1.0 + process._effective_observation_count(n_observed) / ratio
        )
        raw = season_sigma / math.sqrt(1.0 + n_observed / ratio)

        self.assertAlmostEqual(corrected / empirical_sd, 1.0, delta=0.10)
        self.assertGreater(empirical_sd / raw, 1.5)
        self.assertAlmostEqual(corrected / raw, 2.29, delta=0.15)


class ForwardSamplingTest(unittest.TestCase):
    def test_the_ensemble_is_uniformly_weighted_and_the_right_shape(self):
        process = _process()
        ensemble = process.sample_ensemble(
            process.initial_state(),
            base_periods=_base_periods(17),
            n_scenarios=8,
            seed=1,
        )

        self.assertEqual(len(ensemble), 8)
        self.assertAlmostEqual(sum(item.probability for item in ensemble), 1.0)
        self.assertTrue(all(item.probability == 1.0 / 8.0 for item in ensemble))
        self.assertTrue(all(len(item.period_outdoor_temperature_c) == 17 for item in ensemble))
        self.assertTrue(
            all(len(item.period_solar_light_sum_mol_m2_day) == 17 for item in ensemble)
        )

    def test_the_same_seed_and_state_reproduce_the_ensemble(self):
        process = _process()
        state = process.initial_state(day_index=4)
        base = _base_periods(12)
        first = process.sample_ensemble(state, base_periods=base, n_scenarios=10, seed=42)
        second = process.sample_ensemble(state, base_periods=base, n_scenarios=10, seed=42)

        for left, right in zip(first, second):
            self.assertEqual(
                left.period_outdoor_temperature_c, right.period_outdoor_temperature_c
            )
            self.assertEqual(
                left.period_solar_light_sum_mol_m2_day,
                right.period_solar_light_sum_mol_m2_day,
            )
            self.assertEqual(left.gas_price_per_kwh, right.gas_price_per_kwh)
            self.assertEqual(left.spot_price_per_kg, right.spot_price_per_kg)
            self.assertEqual(left.probability, right.probability)

    def test_a_learned_state_shifts_and_narrows_the_ensemble(self):
        """Forty warm days shift 9.998 to 12.998 C and narrow sd 2.441 to 0.515 C."""

        process = _process()
        base_day = _base_periods(1)[0]
        prior = process.initial_state()
        learned = prior
        for _ in range(40):
            learned = process.advance(
                learned,
                observed_temperature_c=13.0,
                observed_solar_mol_m2_day=base_day.solar_light_sum_mol_m2_day,
                base=base_day,
            )

        horizon = _base_periods(20)
        prior_ensemble = process.sample_ensemble(
            prior, base_periods=horizon, n_scenarios=4000, seed=21
        )
        learned_ensemble = process.sample_ensemble(
            learned, base_periods=horizon, n_scenarios=4000, seed=22
        )
        prior_day_one = np.asarray(
            [item.period_outdoor_temperature_c[0] for item in prior_ensemble]
        )
        learned_day_one = np.asarray(
            [item.period_outdoor_temperature_c[0] for item in learned_ensemble]
        )

        self.assertGreater(learned_day_one.mean(), prior_day_one.mean() + 2.5)
        self.assertLess(learned_day_one.std(), 0.3 * prior_day_one.std())

    def test_spread_widens_with_lead_time_under_forecast_skill(self):
        """At fixed seeds, cross-scenario temperature sd widens from 0.502 to 5.102 C."""

        process = _process(
            temperature_daily_sigma_c=1.0,
            temperature_season_sigma_c=5.0,
            solar_relative_sigma=0.1,
            solar_season_sigma=0.2,
            spot_price_mean=None,
        )
        ensemble = process.sample_ensemble(
            process.initial_state(),
            base_periods=_base_periods(84),
            n_scenarios=4000,
            seed=8,
            forecast_skill_days=10.0,
        )
        temperatures = np.asarray(
            [item.period_outdoor_temperature_c for item in ensemble]
        )

        self.assertLess(temperatures[:, 0].std(), temperatures[:, -1].std())
        self.assertGreater(temperatures[:, -1].std(), 5.0 * temperatures[:, 0].std())

    def test_forecast_skill_does_not_suppress_the_learned_temperature_center(self):
        process = _process(
            temperature_daily_sigma_c=0.0,
            temperature_season_sigma_c=2.0,
            solar_relative_sigma=0.0,
            solar_season_sigma=0.0,
        )
        state = replace(
            process.initial_state(),
            n_observed=1,
            temperature_season_offset_c=3.0,
        )

        scenario = process.sample_forward(
            state,
            base_periods=_base_periods(3),
            rng=np.random.default_rng(8),
            forecast_skill_days=10.0,
        )

        self.assertEqual(scenario.period_outdoor_temperature_c[0], 13.0)

    def test_forecast_skill_does_not_suppress_the_learned_solar_center(self):
        process = _process(
            temperature_daily_sigma_c=0.0,
            temperature_season_sigma_c=0.0,
            solar_relative_sigma=0.0,
            solar_season_sigma=0.3,
        )
        state = replace(
            process.initial_state(),
            n_observed=1,
            solar_season_log_scale=math.log(1.5),
        )

        scenario = process.sample_forward(
            state,
            base_periods=_base_periods(3, solar=8.0),
            rng=np.random.default_rng(8),
            forecast_skill_days=10.0,
        )

        self.assertAlmostEqual(scenario.period_solar_light_sum_mol_m2_day[0], 12.0)

    def test_a_carried_state_day_zero_is_a_persistence_point_under_skill(self):
        """After observations under forecast skill, day-0 has zero cross-scenario variance.

        The carried deviation is treated as exact (declared approximation) and the unresolved
        season component ramps in at zero weight on day 0, so the first forecast day is a shared
        persistence point. Pinned here so the declared lower-bound behaviour cannot drift silently.
        """

        process = _process(
            temperature_daily_sigma_c=0.0,
            temperature_season_sigma_c=2.0,
            solar_relative_sigma=0.0,
            solar_season_sigma=0.0,
        )
        state = replace(
            process.initial_state(),
            n_observed=3,
            temperature_season_offset_c=2.0,
            temperature_deviation_c=-0.5,
        )
        ensemble = process.sample_ensemble(
            state,
            base_periods=_base_periods(4),
            n_scenarios=200,
            seed=11,
            forecast_skill_days=10.0,
        )
        day_zero = np.asarray(
            [item.period_outdoor_temperature_c[0] for item in ensemble]
        )

        # base 10.0 + learned offset 2.0 + deviation -0.5 = 11.5 for every scenario.
        self.assertEqual(day_zero.std(), 0.0)
        self.assertAlmostEqual(day_zero.mean(), 11.5)

    def test_the_fresh_state_day_zero_spread_uses_forecast_day1_sigma_when_set(self):
        """The set branch of _initial_deviation_sigma mirrors scenarios.py:188-197.

        With the season factor and daily noise off, day-0 cross-scenario sd must equal
        forecast_day1_sigma_c (1.5) when set, and the 0.5 * daily fallback (0.5) when not.
        """

        process = _process(
            temperature_daily_sigma_c=1.0,
            temperature_season_sigma_c=0.0,
            solar_relative_sigma=0.0,
            solar_season_sigma=0.0,
            forecast_day1_sigma_c=1.5,
        )
        ensemble = process.sample_ensemble(
            process.initial_state(),
            base_periods=_base_periods(10),
            n_scenarios=4000,
            seed=3,
            forecast_skill_days=10.0,
        )
        day_zero = np.asarray(
            [item.period_outdoor_temperature_c[0] for item in ensemble]
        )
        self.assertAlmostEqual(day_zero.std(), 1.5, delta=0.08)

        fallback = _process(
            temperature_daily_sigma_c=1.0,
            temperature_season_sigma_c=0.0,
            solar_relative_sigma=0.0,
            solar_season_sigma=0.0,
            forecast_day1_sigma_c=None,
        )
        fallback_ensemble = fallback.sample_ensemble(
            fallback.initial_state(),
            base_periods=_base_periods(10),
            n_scenarios=4000,
            seed=3,
            forecast_skill_days=10.0,
        )
        fallback_day_zero = np.asarray(
            [item.period_outdoor_temperature_c[0] for item in fallback_ensemble]
        )
        self.assertAlmostEqual(fallback_day_zero.std(), 0.5, delta=0.05)

    def test_rejects_an_empty_horizon_and_a_non_positive_ensemble_size(self):
        process = _process()
        state = process.initial_state()
        with self.assertRaisesRegex(ValueError, "base_periods"):
            process.sample_forward(
                state,
                base_periods=(),
                rng=np.random.default_rng(1),
            )
        for count in (0, -2):
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, str(count)):
                process.sample_ensemble(
                    state,
                    base_periods=_base_periods(2),
                    n_scenarios=count,
                    seed=1,
                )

    def test_zero_rho_makes_the_carried_deviation_irrelevant_after_day_one(self):
        process = _process(temperature_ar1_rho=0.0)
        base = _base_periods(5)
        state = replace(process.initial_state(), n_observed=1, temperature_deviation_c=4.0)
        other_state = replace(state, temperature_deviation_c=-4.0)

        warm_start = process.sample_forward(
            state, base_periods=base, rng=np.random.default_rng(5)
        )
        cold_start = process.sample_forward(
            other_state, base_periods=base, rng=np.random.default_rng(5)
        )

        self.assertNotEqual(
            warm_start.period_outdoor_temperature_c[0],
            cold_start.period_outdoor_temperature_c[0],
        )
        self.assertEqual(
            warm_start.period_outdoor_temperature_c[1:],
            cold_start.period_outdoor_temperature_c[1:],
        )


class SpecialCaseEquivalenceTest(unittest.TestCase):
    def test_a_fresh_state_reproduces_sample_scenarios_distributionally(self):
        """The fresh-state distributions agree under both forecast-skill branches.

        This comparison is distributional rather than bit-for-bit because a stage-conditional
        sampler may consume its RNG in a different order from a whole-horizon draw.  Byte equality
        would therefore test implementation order, not the weather distribution.  At N=4000 the
        largest measured deviations for skill 0/10 days were: temperature mean 0.092/0.087 C,
        temperature sd 0.056/0.054 relative, cumulative-solar mean 0.0054/0.0046 relative, and
        cumulative-solar sd 0.0070/0.0067 relative.  The limits are 0.20 C and 0.08 relative.
        Comparing two independent estimates adds sqrt(2) Monte Carlo noise, and the maximum spans
        about 224 temperature comparisons, so its expected extreme is roughly three sigma.
        """

        n_days = 56
        base = tuple(
            PeriodWeather(
                mean_outdoor_temperature_c=float(
                    1.7 + 5.2 * np.cos(day / (n_days - 1) * np.pi)
                ),
                solar_light_sum_mol_m2_day=float(
                    7.0 + 4.0 * np.sin(day / (n_days - 1) * np.pi)
                ),
                days=1.0,
            )
            for day in range(n_days)
        )
        process = _process()

        for forecast_skill_days in (0.0, 10.0):
            with self.subTest(forecast_skill_days=forecast_skill_days):
                incumbent = sample_scenarios(
                    base,
                    n_scenarios=4000,
                    seed=712,
                    temperature_season_sigma_c=process.temperature_season_sigma_c,
                    temperature_ar1_rho=process.temperature_ar1_rho,
                    temperature_daily_sigma_c=process.temperature_daily_sigma_c,
                    solar_relative_sigma=process.solar_relative_sigma,
                    solar_season_sigma=process.solar_season_sigma,
                    gas_price_mean=process.gas_price_mean,
                    gas_price_sigma_log=process.gas_price_sigma_log,
                    spot_price_mean=process.spot_price_mean,
                    spot_price_sigma_log=process.spot_price_sigma_log,
                    forecast_skill_days=forecast_skill_days,
                    forecast_day1_sigma_c=None,
                )
                stagewise = process.sample_ensemble(
                    process.initial_state(),
                    base_periods=base,
                    n_scenarios=4000,
                    seed=913,
                    forecast_skill_days=forecast_skill_days,
                )
                incumbent_temperature = np.asarray(
                    [item.period_outdoor_temperature_c for item in incumbent]
                )
                stagewise_temperature = np.asarray(
                    [item.period_outdoor_temperature_c for item in stagewise]
                )
                incumbent_solar = np.asarray(
                    [item.period_solar_light_sum_mol_m2_day for item in incumbent]
                )
                stagewise_solar = np.asarray(
                    [item.period_solar_light_sum_mol_m2_day for item in stagewise]
                )

                max_temperature_mean_error_c = float(
                    np.max(
                        np.abs(
                            stagewise_temperature.mean(axis=0)
                            - incumbent_temperature.mean(axis=0)
                        )
                    )
                )
                max_temperature_sd_relative_error = float(
                    np.max(
                        np.abs(
                            stagewise_temperature.std(axis=0)
                            - incumbent_temperature.std(axis=0)
                        )
                        / incumbent_temperature.std(axis=0)
                    )
                )
                incumbent_cumulative_solar = incumbent_solar.sum(axis=1)
                stagewise_cumulative_solar = stagewise_solar.sum(axis=1)
                cumulative_solar_mean_relative_error = abs(
                    stagewise_cumulative_solar.mean()
                    - incumbent_cumulative_solar.mean()
                ) / incumbent_cumulative_solar.mean()
                cumulative_solar_sd_relative_error = abs(
                    stagewise_cumulative_solar.std()
                    - incumbent_cumulative_solar.std()
                ) / incumbent_cumulative_solar.std()

                self.assertLess(max_temperature_mean_error_c, 0.20)
                self.assertLess(max_temperature_sd_relative_error, 0.08)
                self.assertLess(cumulative_solar_mean_relative_error, 0.08)
                self.assertLess(cumulative_solar_sd_relative_error, 0.08)


if __name__ == "__main__":
    unittest.main()
