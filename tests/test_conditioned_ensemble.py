"""The conditioned-ensemble wiring behind ``use_weather_process`` (Plan 04-02).

Covers the Phase 3 weather-process builders in ``studies.planning_common``: the process
construction, the carried-state advance, the conditioned ensemble draw, the disturbance
contract, the ``_forecast_center`` double-count resolution, and the ``path=None`` fallback.
"""

import math
import unittest
from dataclasses import replace

import numpy as np

from greenflux.analysis.scenarios import PeriodWeather, PlanningScenario, sample_scenarios
from greenflux.studies.params import PlanningStudyParams
from greenflux.studies.planning_common import (
    _planning_inputs,
    _weather_process,
    conditioned_state_at_week,
    sample_conditioned_ensemble,
    scenario_disturbances,
)


def _params(**overrides):
    mapping = dict(
        horizon_days=20,
        regime_length_days=5,
        calibration_window_days=5.0,
        base_temperature_c=10.0,
        boiler_efficiency=0.9,
        rated_heat_w_m2=200.0,
        calibration_dt_s=300.0,
        calibration_setpoints_c=(18.0, 16.0),
        calibration_light_w_m2=(0.0, 50.0),
        min_temperature_c=16.0,
        max_temperature_c=24.0,
        max_light_w_m2=100.0,
        light_w_to_mol_m2_day=0.2,
        max_co2_ppm=0.0,
        electricity_price_per_kwh=0.1,
        co2_price_per_kg=0.1,
        spot_price_per_kg=10.0,
        light_kwh_per_w=0.024,
        co2_kg_per_ppm=1e-4,
        cdd_required=100.0,
        n_scenarios=20,
        temperature_season_sigma_c=2.0,
        temperature_ar1_rho=0.7,
        solar_season_sigma=0.3,
        gas_price_mean=0.06,
        gas_price_sigma_log=0.3,
        spot_price_sigma_log=0.3,
        seed=7,
        offtake={
            "n_deliveries": 2,
            "interval_days": 10,
            "first_delivery_day": 10,
            "quantity_kg_m2": 0.1,
            "price_per_kg": 80.0,
            "shortfall_penalty_per_kg": 95.0,
            "surplus_penalty_per_kg": 19.0,
        },
    )
    mapping.update(overrides)
    return PlanningStudyParams.from_mapping(mapping)


def _days(n=20, temperature_c=10.0, solar=8.0):
    """Days with a mild deterministic seasonal pattern plus seeded noise, so the estimated
    daily sigma (first-difference variance) is nonzero."""

    rng = np.random.default_rng(1)
    return tuple(
        PeriodWeather(
            mean_outdoor_temperature_c=float(
                temperature_c + 0.5 * np.sin(day / 3.0) + rng.normal(0.0, 0.4)
            ),
            solar_light_sum_mol_m2_day=float(solar + rng.normal(0.0, 0.3)),
            days=1.0,
        )
        for day in range(n)
    )


def _path(n=20, temperature_c=10.0, solar=8.0, gas=0.06):
    return PlanningScenario(
        period_outdoor_temperature_c=(temperature_c,) * n,
        period_solar_light_sum_mol_m2_day=(solar,) * n,
        gas_price_per_kwh=gas,
        probability=1.0,
    )


class WeatherProcessWiringTest(unittest.TestCase):
    def test_the_process_uses_the_full_study_sampler_configuration(self):
        p = _params()
        days = _days()
        process = _weather_process(p, days)
        # gas/spot mirror _sample_planning_scenarios (NOT the calibration script's zeroed gas)
        self.assertEqual(process.gas_price_sigma_log, p.gas_price_sigma_log)
        self.assertEqual(process.spot_price_mean, p.spot_price_per_kg)
        self.assertEqual(process.temperature_ar1_rho, p.temperature_ar1_rho)
        self.assertEqual(process.temperature_season_sigma_c, p.temperature_season_sigma_c)
        # the daily sigmas come from the calibration season, computed once
        self.assertGreater(process.temperature_daily_sigma_c, 0.0)
        self.assertGreater(process.solar_relative_sigma, 0.0)

    def test_state_advance_is_deterministic_and_short_path_safe(self):
        p = _params()
        days = _days()
        process = _weather_process(p, days)
        warm = replace(_path(temperature_c=13.0), probability=1.0)
        a = conditioned_state_at_week(process, days, p, week=2, path=warm)
        b = conditioned_state_at_week(process, days, p, week=2, path=warm)
        self.assertEqual(a, b)  # deterministic
        self.assertEqual(a.n_observed, 2 * p.regime_length_days)
        # a short path clamps without raising
        short = replace(_path(n=4, temperature_c=13.0), probability=1.0)
        state = conditioned_state_at_week(process, days, p, week=5, path=short)
        self.assertEqual(state.n_observed, 4)
        # path=None returns the prior state (conditioned=False handled by the caller)
        prior = conditioned_state_at_week(process, days, p, week=3, path=None)
        self.assertEqual(prior.n_observed, 0)

    def test_conditioned_ensemble_centres_on_the_realized_season(self):
        """After warm observations the conditioned ensemble's near-term mean shifts above the
        raw base WITHOUT blend_forecast_center (the double-count resolution). This is a
        design-resolution smoke, not a posterior-correctness proof."""

        p = _params()
        days = _days(temperature_c=10.0)
        process = _weather_process(p, days)
        warm = _path(temperature_c=14.0)
        state = conditioned_state_at_week(process, days, p, week=1, path=warm)
        scenarios, disturbances, conditioned = sample_conditioned_ensemble(
            process, state, days, p, seed=7, path=warm
        )
        self.assertTrue(conditioned)
        ensemble_mean = float(
            np.mean([s.period_outdoor_temperature_c[0] for s in scenarios])
        )
        # the learned warm offset shifts the near-term forecast above the 10 C base
        self.assertGreater(ensemble_mean, 10.0 + 0.5)
        self.assertEqual(len(disturbances), len(scenarios))

    def test_path_none_falls_back_explicitly(self):
        p = _params()
        days = _days()
        process = _weather_process(p, days)
        state = process.initial_state()
        scenarios, disturbances, conditioned = sample_conditioned_ensemble(
            process, state, days, p, seed=7, path=None
        )
        self.assertFalse(conditioned)
        self.assertIsNone(disturbances)
        self.assertTrue(all(np.isfinite(s.period_outdoor_temperature_c).all() for s in scenarios))

    def test_disturbance_vectors_match_the_contract(self):
        p = _params()
        days = _days()
        process = _weather_process(p, days)
        scenarios, disturbances, conditioned = sample_conditioned_ensemble(
            process, process.initial_state(), days, p, seed=7,
            path=_path(temperature_c=12.0),
        )
        n_regimes = (len(days) + p.regime_length_days - 1) // p.regime_length_days
        self.assertTrue(conditioned)
        self.assertEqual(len(disturbances), len(scenarios))
        for w in disturbances:
            self.assertEqual(w.shape, (n_regimes * 3,))
            self.assertTrue(np.isfinite(w).all())
        # regime-major channel order: [temp, solar, gas] per regime; gas is scenario-constant
        first = disturbances[0]
        self.assertNotEqual(first[0], 0.0)  # a temperature deviation is present
        self.assertNotEqual(first[3], 0.0)  # second regime temperature deviation too
        # gas channel: same value on every regime (scenario-constant price)
        self.assertAlmostEqual(first[2], first[5])

    def test_conditioned_ensemble_determinism(self):
        p = _params()
        days = _days()
        process = _weather_process(p, days)
        warm = _path(temperature_c=13.0)
        state = conditioned_state_at_week(process, days, p, week=1, path=warm)
        a = sample_conditioned_ensemble(process, state, days, p, seed=11, path=warm)
        b = sample_conditioned_ensemble(process, state, days, p, seed=11, path=warm)
        self.assertEqual(a[0], b[0])
        self.assertTrue(all(np.array_equal(x, y) for x, y in zip(a[1], b[1])))
        self.assertEqual(a[2], b[2])

    def test_week_zero_conditioned_equals_incumbent_distribution(self):
        """At a fresh state the conditioned ensemble is distributionally equivalent to
        sample_scenarios on the raw base (RNG aside) — the Phase 3 special case."""

        p = _params()
        days = _days()
        process = _weather_process(p, days)
        fresh = process.initial_state()
        conditioned = process.sample_ensemble(
            fresh, base_periods=days, n_scenarios=p.n_scenarios, seed=3,
            forecast_skill_days=p.forecast_skill_days,
        )
        incumbent = sample_scenarios(
            days, n_scenarios=p.n_scenarios, seed=9,
            temperature_season_sigma_c=p.temperature_season_sigma_c,
            temperature_ar1_rho=p.temperature_ar1_rho,
            temperature_daily_sigma_c=process.temperature_daily_sigma_c,
            solar_relative_sigma=process.solar_relative_sigma,
            solar_season_sigma=p.solar_season_sigma,
            gas_price_mean=p.gas_price_mean,
            gas_price_sigma_log=p.gas_price_sigma_log,
            spot_price_mean=p.spot_price_per_kg if p.spot_price_sigma_log > 0 else None,
            spot_price_sigma_log=p.spot_price_sigma_log,
            forecast_skill_days=p.forecast_skill_days,
            forecast_day1_sigma_c=p.forecast_day1_sigma_c,
        )
        cond_mean = float(np.mean([s.period_outdoor_temperature_c[0] for s in conditioned]))
        inc_mean = float(np.mean([s.period_outdoor_temperature_c[0] for s in incumbent]))
        # N=20 Monte Carlo: two independent estimates of a ~2.4 C sd mean -> SE ~ 0.76 C
        self.assertAlmostEqual(cond_mean, inc_mean, delta=0.8)
        cond_sd = float(np.std([s.period_outdoor_temperature_c[0] for s in conditioned]))
        inc_sd = float(np.std([s.period_outdoor_temperature_c[0] for s in incumbent]))
        self.assertAlmostEqual(cond_sd, inc_sd, delta=0.25 * max(inc_sd, 1e-6))

    def test_branch_selection_rule(self):
        """use_weather_process selects the conditioned ensemble for any replanning mode (the
        builder is mode-agnostic), and the affine option is active only when disturbances are
        present — the mean-collapse branch deactivates it rather than raising."""

        p = _params()
        days = _days()
        process = _weather_process(p, days)
        warm = _path(temperature_c=13.0)
        # the same conditioned builder serves stochastic_mpc and adaptive_mpc alike
        state = conditioned_state_at_week(process, days, p, week=1, path=warm)
        scenarios, disturbances, conditioned = sample_conditioned_ensemble(
            process, state, days, p, seed=7, path=warm
        )
        self.assertTrue(conditioned)
        # affine_rule=True with no disturbances (mean collapse) is deactivated, not an error
        no_d = _planning_inputs(
            p, None, scenarios, n_days=len(days), contracts=p.contracts,
            cdd_required_per_contract={p.contracts[0].due_period: p.cdd_required},
            affine_rule=True, scenario_disturbances=None,
        )
        self.assertFalse(no_d.affine_rule)
        # affine_rule=True with disturbances is active
        with_d = _planning_inputs(
            p, None, scenarios, n_days=len(days), contracts=p.contracts,
            cdd_required_per_contract={p.contracts[0].due_period: p.cdd_required},
            affine_rule=True, scenario_disturbances=disturbances,
        )
        self.assertTrue(with_d.affine_rule)
        self.assertEqual(len(with_d.scenario_disturbances), len(disturbances))

    def test_stochastic_planning_study_type_rejects_adaptive_options(self):
        """The open-loop stochastic_planning study cannot consume the closed-loop options; it
        rejects them loudly instead of silently ignoring them (the guard runs before any heavy
        work, so project=None is safe)."""

        from greenflux.studies.runners import run_planning_study

        for key in ("affine_rule", "use_weather_process"):
            params = dict(
                horizon_days=8,
                regime_length_days=4,
                calibration_window_days=4.0,
                base_temperature_c=10.0,
                boiler_efficiency=0.9,
                rated_heat_w_m2=200.0,
                calibration_dt_s=300.0,
                calibration_setpoints_c=(18.0,),
                calibration_light_w_m2=(0.0,),
                min_temperature_c=16.0,
                max_temperature_c=24.0,
                max_light_w_m2=100.0,
                light_w_to_mol_m2_day=0.2,
                max_co2_ppm=0.0,
                electricity_price_per_kwh=0.1,
                co2_price_per_kg=0.1,
                spot_price_per_kg=10.0,
                light_kwh_per_w=0.024,
                co2_kg_per_ppm=1e-4,
                cdd_required=100.0,
                n_scenarios=4,
                temperature_season_sigma_c=2.0,
                temperature_ar1_rho=0.7,
                solar_season_sigma=0.3,
                gas_price_mean=0.06,
                gas_price_sigma_log=0.3,
                seed=7,
                contracts=[
                    {"quantity_kg_m2": 0.1, "due_day": 8, "price_per_kg": 80.0,
                     "shortfall_penalty_per_kg": 95.0},
                ],
                **{key: True},
            )
            with self.assertRaisesRegex(ValueError, "stochastic_mpc"):
                run_planning_study(None, params, data_root="")

    def test_params_round_trip_default_off(self):
        p = _params()
        self.assertFalse(p.use_weather_process)
        self.assertFalse(p.affine_rule)
        on = _params(use_weather_process=True, affine_rule=True)
        self.assertTrue(on.use_weather_process)
        self.assertTrue(on.affine_rule)


if __name__ == "__main__":
    unittest.main()
