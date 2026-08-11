"""The conditioned-ensemble wiring behind ``use_weather_process`` (Plan 04-02).

Covers the Phase 3 weather-process builders in ``studies.planning_common``: the process
construction, the carried-state advance, the conditioned ensemble draw, the disturbance
contract, the ``_forecast_center`` double-count resolution, and the ``path=None`` fallback —
plus the shared ``make_mode_plan_remaining`` builder that every harness entry point uses.
"""

import unittest
from dataclasses import replace
from unittest import mock

import numpy as np

from greenflux.analysis.planning_surrogate import MacroCoefficients
from greenflux.analysis.scenarios import PeriodWeather, PlanningScenario, sample_scenarios
from greenflux.studies.params import PlanningStudyParams
from greenflux.studies.planning_common import (
    ADAPTIVE_AFFINE_CONDITIONED,
    ADAPTIVE_AFFINE_INCUMBENT,
    ADAPTIVE_AFFINE_OFF,
    ADAPTIVE_NOT_APPLICABLE,
    PlanConfiguration,
    ReplanDiagnostics,
    _planning_inputs,
    build_weather_process,
    conditioned_state_at_week,
    disturbance_spread,
    ensemble_disturbances,
    make_mode_plan_remaining,
    sample_conditioned_ensemble,
    scenario_disturbances,
)

try:  # cvxpy is an optional extra; the solve-backed tests skip without it
    import cvxpy  # noqa: F401

    HAS_CVXPY = True
except ImportError:  # pragma: no cover - environment dependent
    HAS_CVXPY = False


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
        process = build_weather_process(p, days)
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
        process = build_weather_process(p, days)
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
        process = build_weather_process(p, days)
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
        """No path -> the incumbent sampler draws the ensemble and conditioned is False.

        The disturbances are still formed: they describe the ENSEMBLE, not the sampler, so an
        affine rule remains fittable on the fallback draw. Tying them to the sampler is what
        made ``affine_rule`` unreachable without ``use_weather_process``.
        """

        p = _params()
        days = _days()
        process = build_weather_process(p, days)
        state = process.initial_state()
        scenarios, disturbances, conditioned = sample_conditioned_ensemble(
            process, state, days, p, seed=7, path=None
        )
        self.assertFalse(conditioned)
        self.assertIsNotNone(disturbances)
        self.assertEqual(len(disturbances), len(scenarios))
        self.assertTrue(all(np.isfinite(s.period_outdoor_temperature_c).all() for s in scenarios))

    def test_disturbance_vectors_match_the_contract(self):
        p = _params()
        days = _days()
        process = build_weather_process(p, days)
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
        process = build_weather_process(p, days)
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
        process = build_weather_process(p, days)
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
        builder is mode-agnostic), and ``affine_rule`` is passed to the LP unmodified — an
        inconsistent combination is refused, never silently downgraded."""

        p = _params()
        days = _days()
        process = build_weather_process(p, days)
        warm = _path(temperature_c=13.0)
        # the same conditioned builder serves stochastic_mpc and adaptive_mpc alike
        state = conditioned_state_at_week(process, days, p, week=1, path=warm)
        scenarios, disturbances, conditioned = sample_conditioned_ensemble(
            process, state, days, p, seed=7, path=warm
        )
        self.assertTrue(conditioned)
        # affine_rule=True with no disturbances is a caller error, not a quiet downgrade
        with self.assertRaisesRegex(ValueError, "scenario_disturbances"):
            _planning_inputs(
                p, None, scenarios, n_days=len(days), contracts=p.contracts,
                cdd_required_per_contract={p.contracts[0].due_period: p.cdd_required},
                affine_rule=True, scenario_disturbances=None,
            )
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
        self.assertIsNone(p.affine_lookback_regimes)
        on = _params(use_weather_process=True, affine_rule=True, affine_lookback_regimes=3)
        self.assertTrue(on.use_weather_process)
        self.assertTrue(on.affine_rule)
        self.assertEqual(on.affine_lookback_regimes, 3)


class DisturbanceContractTest(unittest.TestCase):
    """The disturbance vectors and their spread diagnostic."""

    def _scenarios(self, p, days, *, seed=7):
        process = build_weather_process(p, days)
        scenarios, disturbances, _ = sample_conditioned_ensemble(
            process, process.initial_state(), days, p, seed=seed, path=_path(temperature_c=12.0)
        )
        return scenarios, disturbances

    def test_a_non_positive_gas_price_is_refused_not_clamped(self):
        """A zero/negative price is a data defect. Clamping it to a floor would map it to
        log(1e-12) ~ -27.6 and hand the affine rule an enormous spurious deviation to fit."""

        p = _params()
        days = _days()
        scenarios, _ = self._scenarios(p, days)
        broken = list(scenarios)
        broken[2] = replace(broken[2], gas_price_per_kwh=0.0)
        with self.assertRaisesRegex(ValueError, "scenario 2 has a non-positive gas price"):
            scenario_disturbances(
                tuple(broken), n_regimes=4, regime_length_days=p.regime_length_days
            )

    def test_spread_reports_a_degenerate_regime(self):
        """A regime whose channels do not vary across scenarios is a dead affine regressor and
        must be visible in the diagnostic, not inferred from the instance."""

        p = _params()
        days = _days()
        scenarios, disturbances = self._scenarios(p, days)
        n_regimes = len(days) // p.regime_length_days
        spread = disturbance_spread(disturbances, n_regimes=n_regimes)
        self.assertEqual(len(spread), n_regimes)
        self.assertTrue(all(len(row) == 3 for row in spread))
        self.assertTrue(all(x >= 0.0 for row in spread for x in row))
        # a hand-built degenerate ensemble: every scenario identical -> every channel zero
        flat = tuple(np.zeros(n_regimes * 3) for _ in range(5))
        self.assertEqual(
            disturbance_spread(flat, n_regimes=n_regimes),
            tuple((0.0, 0.0, 0.0) for _ in range(n_regimes)),
        )

    def test_spread_rejects_a_width_mismatch(self):
        with self.assertRaisesRegex(ValueError, "expected"):
            disturbance_spread((np.zeros(9),), n_regimes=4)

    def test_ensemble_disturbances_matches_the_direct_call(self):
        p = _params()
        days = _days()
        scenarios, _ = self._scenarios(p, days)
        n_regimes = len(days) // p.regime_length_days
        a = ensemble_disturbances(scenarios, p, n_days=len(days))
        b = scenario_disturbances(
            scenarios, n_regimes=n_regimes, regime_length_days=p.regime_length_days
        )
        self.assertTrue(all(np.array_equal(x, y) for x, y in zip(a, b)))


class DegeneracyIndicatorTest(unittest.TestCase):
    """The dead-regressor indicator must be able to fire in a SHIPPED configuration.

    ``degenerate_regimes()`` used to require every channel of a regime to be flat. But
    ``scenario_disturbances`` writes the gas channel as a scenario-constant log deviation
    repeated identically into every regime, so with any ``gas_price_sigma_log > 0`` (the shipped
    studies use 0.3) channel 2 has nonzero spread everywhere and no regime could ever be
    reported degenerate. The old test passed only because it hand-built an all-zero ensemble,
    which the sampler cannot produce.
    """

    def _diagnostics(self, channel_spread, *, n_regimes=None):
        return ReplanDiagnostics(
            week=1,
            n_regimes=len(channel_spread) if n_regimes is None else n_regimes,
            n_scenarios=20,
            conditioned=True,
            affine_active=True,
            channel_spread=tuple(channel_spread),
        )

    def test_a_live_gas_channel_no_longer_masks_a_dead_weather_regime(self):
        """The exact shape the sampler produces: weather flat, gas alive."""

        d = self._diagnostics([(0.0, 0.0, 0.313772), (0.21, 0.27, 0.313772)])
        self.assertEqual(d.degenerate_regimes(), (0,))
        mapping = d.to_mapping()
        self.assertEqual(mapping["n_degenerate_regimes"], 1)
        self.assertEqual(mapping["first_degenerate_regime"], 0)

    def test_dead_columns_are_counted_per_regime_and_channel(self):
        d = self._diagnostics([(0.0, 0.22, 0.31), (0.21, 0.0, 0.31)])
        self.assertEqual(d.dead_columns(), ((0, 0), (1, 1)))
        mapping = d.to_mapping()
        self.assertEqual(mapping["n_dead_regressor_columns"], 2)
        self.assertEqual(
            mapping["first_dead_column"], {"regime": 0, "channel": "temperature_c"}
        )
        self.assertEqual(mapping["dead_columns_per_regime"], [1, 1])

    def test_a_fully_live_ensemble_reports_nothing_dead(self):
        d = self._diagnostics([(0.21, 0.27, 0.31), (0.18, 0.24, 0.31)])
        self.assertEqual(d.dead_columns(), ())
        self.assertEqual(d.degenerate_regimes(), ())
        self.assertIsNone(d.to_mapping()["first_dead_column"])

    def test_a_dead_gas_channel_alone_is_not_a_degenerate_regime(self):
        """Zero gas-price noise flattens channel 2 in EVERY regime. That says nothing about the
        regressors the affine rule actually needs, so it must not report every regime dead."""

        d = self._diagnostics([(0.21, 0.27, 0.0), (0.18, 0.24, 0.0)])
        self.assertEqual(d.degenerate_regimes(), ())
        # ...but the dead columns are still counted, because those B columns really are dead
        self.assertEqual(d.dead_columns(), ((0, 2), (1, 2)))

    def test_the_day_zero_collapse_is_flagged_with_gas_noise_on(self):
        """End-to-end through the REAL builder at the production shape: one-day regimes,
        conditioned process, forecast skill, gas noise at the shipped 0.3.

        Day 0 of the remaining horizon is already observed from week 1 onward, so its
        temperature regressor collapses to exactly zero across the ensemble — the Phase 3
        persistence point this diagnostic exists to surface. The all-channel test read
        'nothing degenerate' here; the per-column one names it.
        """

        p = _params(
            affine_rule=True,
            use_weather_process=True,
            regime_length_days=1,
            forecast_skill_days=3.0,
            gas_price_sigma_log=0.3,
            n_scenarios=20,
        )
        days = _days()
        _captured, configuration = _drive_builder(
            p, days, mode="adaptive_mpc", path=_path(temperature_c=13.0), weeks=3
        )
        week0, week1, week2 = configuration.replans
        # week 0 has observed nothing yet: every regressor is alive
        self.assertEqual(week0.dead_columns(), ())
        for later in (week1, week2):
            self.assertGreater(later.channel_spread[0][2], 0.0, "gas noise must be ON")
            self.assertEqual(later.channel_spread[0][0], 0.0, "day-0 temperature must be dead")
            self.assertIn((0, 0), later.dead_columns())
            mapping = later.to_mapping()
            self.assertGreaterEqual(mapping["n_dead_regressor_columns"], 1)
            self.assertEqual(
                mapping["first_dead_column"], {"regime": 0, "channel": "temperature_c"}
            )


class _CapturedPlan:
    """A stand-in for ``StochasticPlan`` so the builder can be exercised without a solver."""

    status = "optimal"

    def __init__(self, n_regimes):
        self.temperature_c = (18.0,) * n_regimes
        self.light_w_m2 = (10.0,) * n_regimes
        self.co2_ppm = (0.0,) * n_regimes
        self.expected_margin = 0.0


def _interior_params(**overrides):
    """A parameter bag whose LP optimum is INTERIOR to the lever box.

    The default ``_params()`` bag pins every lever to a bound: the delivery obligation is
    unreachable, so the planner buys all the light and heat it is allowed and the committed
    setpoints stop depending on the ensemble at all. Any test that asserts "same inputs, same
    plan" against that bag passes by construction.

    Three changes make the optimum interior: a reachable delivery quantity (so the light level
    is set by the target rather than by ``max_light_w_m2``), headroom above it, and a degree-day
    requirement that stays feasible on the SHRUNK horizon of the later replans.
    """

    mapping = dict(
        affine_rule=True,
        use_weather_process=True,
        n_scenarios=6,
        max_light_w_m2=200.0,
        cdd_required=40.0,
        offtake={
            "n_deliveries": 2,
            "interval_days": 10,
            "first_delivery_day": 10,
            "quantity_kg_m2": 0.02,
            "price_per_kg": 80.0,
            "shortfall_penalty_per_kg": 95.0,
            "surplus_penalty_per_kg": 19.0,
        },
    )
    mapping.update(overrides)
    return _params(**mapping)


def _solve_adaptive_season(p, days, path, *, weeks=2):
    """Build an adaptive planner, run ``weeks`` replans through the REAL solver, and report
    both the committed setpoints and what the LP actually solved."""

    from greenflux.studies import planning_common

    solved = []
    real_solve = planning_common.solve_stochastic_plan

    def wrapped(inputs):
        plan = real_solve(inputs)
        solved.append(
            (plan.status, plan.expected_margin, tuple(plan.light_w_m2),
             tuple(plan.temperature_c))
        )
        return plan

    plan_remaining, configuration = make_mode_plan_remaining(
        p, _coefficients(), days, mode="adaptive_mpc", path=path
    )
    with mock.patch.object(planning_common, "solve_stochastic_plan", side_effect=wrapped):
        committed = [plan_remaining(week, 0.0, 0.0) for week in range(weeks)]
    return committed, solved, configuration


def _coefficients():
    return MacroCoefficients(
        gas_kwh_per_degreeday_m2=0.5,
        biomass_kg_per_light_mol=1e-4,
        biomass_kg_per_co2_ppm=0.0,
        heating_offset_c_per_light_w=0.0,
    )


def _drive_builder(p, days, *, mode, path, weeks=2):
    """Drive the REAL builder for ``weeks`` replans, capturing the PlanningInputs the LP saw.

    Returns ``(captured_inputs, configuration)``. The solver is stubbed, so this exercises the
    branch selection, the ensemble draw and the diagnostics — not the LP.
    """

    captured = []

    def fake_solve(inputs):
        captured.append(inputs)
        return _CapturedPlan(inputs.n_regimes())

    plan_remaining, configuration = make_mode_plan_remaining(
        p, _coefficients(), days, mode=mode, path=path
    )
    with mock.patch(
        "greenflux.studies.planning_common.solve_stochastic_plan", side_effect=fake_solve
    ):
        for week in range(weeks):
            plan_remaining(week, 0.0, 0.0)
    return captured, configuration


class SharedPlanBuilderTest(unittest.TestCase):
    """``make_mode_plan_remaining`` — the one builder every harness entry point uses.

    Exercised through the REAL builder (not a copy, not a mock of the runner): the previous
    duplicates were tested only via hand-fabricated results, which is how a permanently
    deactivated adaptive arm survived review.
    """

    def _run_weeks(self, p, days, *, mode, path, weeks=2):
        return _drive_builder(p, days, mode=mode, path=path, weeks=weeks)

    def test_affine_without_the_weather_process_still_reaches_the_lp(self):
        """The two toggles are INDEPENDENT: ``affine_rule=True, use_weather_process=False`` must
        put a real affine rule in the LP. This cell was unreachable — the disturbances were only
        computed inside the conditioned branch — which made Phase 5's 2x2 decomposition
        impossible and would have confounded sampler with planner."""

        p = _params(affine_rule=True, use_weather_process=False)
        days = _days()
        captured, configuration = self._run_weeks(
            p, days, mode="adaptive_mpc", path=_path(temperature_c=12.0)
        )
        for inputs in captured:
            self.assertTrue(inputs.affine_rule)
            self.assertIsNotNone(inputs.scenario_disturbances)
            self.assertEqual(len(inputs.scenario_disturbances), p.n_scenarios)
        self.assertTrue(configuration.affine_active)
        self.assertFalse(configuration.conditioned)
        self.assertEqual(configuration.ensemble, "incumbent_sampler")
        self.assertEqual(configuration.adaptive_state, ADAPTIVE_AFFINE_INCUMBENT)

    def test_adaptive_with_a_path_is_fully_conditioned_and_affine(self):
        p = _params(affine_rule=True, use_weather_process=True)
        days = _days()
        captured, configuration = self._run_weeks(
            p, days, mode="adaptive_mpc", path=_path(temperature_c=13.0)
        )
        self.assertTrue(configuration.conditioned)
        self.assertTrue(configuration.affine_active)
        self.assertEqual(configuration.ensemble, "conditioned_process")
        self.assertEqual(configuration.adaptive_state, ADAPTIVE_AFFINE_CONDITIONED)
        self.assertIsNone(configuration.ensemble_fallback_reason)
        for inputs in captured:
            self.assertTrue(inputs.affine_rule)
            self.assertIsNotNone(inputs.scenario_disturbances)
        # the per-replan diagnostics record the spread the rule was fitted against
        self.assertEqual([d.week for d in configuration.replans], [0, 1])
        self.assertTrue(all(d.channel_spread for d in configuration.replans))

    def test_path_none_is_recorded_not_silently_degraded(self):
        p = _params(affine_rule=True, use_weather_process=True)
        days = _days()
        _captured, configuration = self._run_weeks(p, days, mode="adaptive_mpc", path=None)
        self.assertFalse(configuration.conditioned)
        self.assertEqual(configuration.ensemble, "incumbent_sampler")
        self.assertIn("path=None", configuration.ensemble_fallback_reason)
        # the affine mechanism is still live, so the arm is NOT a duplicate of stochastic_mpc
        self.assertTrue(configuration.affine_active)

    def test_the_other_modes_are_never_affine(self):
        p = _params(affine_rule=True, use_weather_process=True)
        days = _days()
        path = _path(temperature_c=13.0)
        for mode in ("stochastic_mpc", "deterministic_mpc"):
            captured, configuration = self._run_weeks(p, days, mode=mode, path=path)
            self.assertFalse(configuration.affine_active, msg=mode)
            self.assertEqual(configuration.adaptive_state, ADAPTIVE_NOT_APPLICABLE, msg=mode)
            # but BOTH still use the conditioned ensemble — that is the R6 decomposition
            self.assertTrue(configuration.conditioned, msg=mode)
            for inputs in captured:
                self.assertFalse(inputs.affine_rule, msg=mode)
                self.assertIsNone(inputs.scenario_disturbances, msg=mode)
        # the mean collapse really does collapse
        captured, _ = self._run_weeks(p, days, mode="deterministic_mpc", path=path)
        self.assertTrue(all(len(i.scenarios) == 1 for i in captured))

    def test_affine_off_is_reported_as_a_duplicate_arm(self):
        p = _params(affine_rule=False, use_weather_process=True)
        days = _days()
        _captured, configuration = self._run_weeks(
            p, days, mode="adaptive_mpc", path=_path(temperature_c=13.0)
        )
        self.assertFalse(configuration.affine_active)
        self.assertEqual(configuration.adaptive_state, ADAPTIVE_AFFINE_OFF)

    def test_the_lookback_restriction_is_threaded_to_the_lp(self):
        p = _params(affine_rule=True, affine_lookback_regimes=2)
        days = _days()
        captured, _ = self._run_weeks(
            p, days, mode="adaptive_mpc", path=_path(temperature_c=12.0)
        )
        for inputs in captured:
            self.assertEqual(getattr(inputs, "affine_lookback_regimes", None), 2)

    def test_the_configuration_is_hashable_and_compares_on_build_time_facts(self):
        """``frozen=True`` around a mutable ``list`` field is frozen in name only: ``hash()``
        raised ``TypeError: unhashable type: 'list'`` and ``__eq__`` compared a log the closure
        was still appending to. The append-only log is excluded from both, so the dataclass
        compares on what it was BUILT with — which is what every consumer means."""

        p = _params(affine_rule=True, use_weather_process=True)
        days = _days()
        path = _path(temperature_c=13.0)
        _a, config_a = self._run_weeks(p, days, mode="adaptive_mpc", path=path)
        _b, config_b = self._run_weeks(p, days, mode="adaptive_mpc", path=path, weeks=1)

        self.assertEqual(hash(config_a), hash(config_b))
        # different log lengths, same build-time facts -> equal
        self.assertNotEqual(len(config_a.replans), len(config_b.replans))
        self.assertEqual(config_a, config_b)
        self.assertEqual({config_a, config_b}, {config_a})
        # a genuine configuration difference still separates them
        _c, config_c = self._run_weeks(p, days, mode="stochastic_mpc", path=path)
        self.assertNotEqual(config_a, config_c)
        # the log itself is still reachable and complete
        self.assertEqual([d.week for d in config_a.replans], [0, 1])

    def test_the_configuration_is_keyword_only(self):
        with self.assertRaises(TypeError):
            PlanConfiguration(
                "adaptive_mpc", "incumbent_sampler", False, True, True, ADAPTIVE_AFFINE_INCUMBENT
            )

    def test_unknown_mode_is_refused(self):
        p = _params()
        with self.assertRaisesRegex(ValueError, "unknown replanning mode"):
            make_mode_plan_remaining(p, _coefficients(), _days(), mode="open_loop")

    @unittest.skipUnless(HAS_CVXPY, "cvxpy not installed")
    def test_same_seed_and_same_path_give_the_same_adaptive_result(self):
        """04-03's declared must-have: determinism of the adaptive arm.

        Two independently built adaptive planners, same seed and same realized path, must commit
        bit-identical plans — otherwise every adaptive-vs-stochastic comparison measures draw
        noise.

        The fixture is deliberately INTERIOR (``_interior_params``). The previous version used
        the default bag, whose levers saturate at ``max_temperature_c`` / ``max_light_w_m2`` /
        ``min_temperature_c``, so the committed setpoints were invariant to the ensemble and the
        test could not fail: injecting real nondeterminism into the per-replan ensemble seed left
        it green. The interior guard below is what keeps that from silently returning, and the
        assertions reach past ``WeekSetpoints`` to the solved margin and the full plan vectors.
        """

        p = _interior_params()
        days = _days()
        path = _path(temperature_c=13.0)

        first, plans_a, config_a = _solve_adaptive_season(p, days, path)
        second, plans_b, config_b = _solve_adaptive_season(p, days, path)

        # the fixture must actually exercise the interior of the lever box, or this test is
        # true by construction whatever the planner does
        self.assertTrue(all(status == "optimal" for status, _m, _l, _t in plans_a))
        interior_light = [
            light
            for _s, _m, lights, _t in plans_a
            for light in lights
            if 1e-6 < light < p.max_light_w_m2 - 1e-6
        ]
        self.assertTrue(interior_light, "fixture saturated: the test cannot detect a change")

        self.assertEqual(first, second)
        self.assertEqual(plans_a, plans_b)  # status, expected_margin and both plan vectors
        self.assertEqual(config_a.signature(), config_b.signature())
        # and it really was the affine branch, not a silent fallback
        self.assertTrue(config_a.affine_active)

    @unittest.skipUnless(HAS_CVXPY, "cvxpy not installed")
    def test_the_affine_arm_solves_a_real_lp_that_dominates_the_two_stage_one(self):
        """End-to-end through the real solver, on the incumbent-sampler cell.

        The affine feasible set contains the two-stage one (``B = 0`` recovers it), so the affine
        arm's expected margin must not be worse. This is a well-posedness check on the branch the
        harness actually ships; whether the COMMITTED plan diverges on the real 112-day instance
        is the parity gate's measurement, not a synthetic 20-day one's (here both arms saturate
        against the lever bounds and legitimately agree).

        The saturation is harmless for a >= comparison but fatal for an equality one — see
        :func:`_interior_params`, which the determinism test uses for exactly that reason.
        """

        p = _params(affine_rule=True, use_weather_process=False, n_scenarios=6)
        days = _days()
        path = _path(temperature_c=13.0)

        def margins(mode):
            from greenflux.studies import planning_common

            real_solve = planning_common.solve_stochastic_plan
            seen = []

            def wrapped(inputs):
                plan = real_solve(inputs)
                seen.append((inputs.affine_rule, plan.status, plan.expected_margin))
                return plan

            plan_remaining, configuration = make_mode_plan_remaining(
                p, _coefficients(), days, mode=mode, path=path
            )
            with mock.patch.object(
                planning_common, "solve_stochastic_plan", side_effect=wrapped
            ):
                plan_remaining(0, 0.0, 0.0)
            return seen[0], configuration

        (affine_on, affine_status, affine_margin), adaptive_config = margins("adaptive_mpc")
        (two_stage_on, two_status, two_margin), _ = margins("stochastic_mpc")
        self.assertTrue(affine_on)
        self.assertFalse(two_stage_on)
        self.assertEqual(affine_status, "optimal")
        self.assertEqual(two_status, "optimal")
        self.assertGreaterEqual(affine_margin, two_margin - 1e-6)
        self.assertTrue(adaptive_config.affine_active)


if __name__ == "__main__":
    unittest.main()
