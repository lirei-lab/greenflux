"""The R6 paired instrument (``studies.multistage_value``) and the macro plant it executes.

Every invariant here is mutation-verified: the test both asserts the property AND drives the
same code into the other answer, per the convention ``04-REVIEW.md`` asks to carry forward
("every verdict-deciding diagnostic must also be shown capable of returning the other answer").
The six traps that review catalogued were all guards, metrics or assertions that could not fire.

The second half of the file closes a gap the harness extraction opened up: ``_mpc_monte_carlo``
and its ``step_week`` plant had ZERO coverage in the 1020-test suite, and the
``if week == 0: banked.reset()`` guard whose own comment says omitting it "starves every mode
after the first" was protected by nothing at all.
"""

import hashlib
import json
import math
import statistics
import unittest
from dataclasses import fields, replace
from unittest import mock

import numpy as np

from greenflux.analysis.planning_surrogate import MacroCoefficients
from greenflux.analysis.receding_horizon import WeekSetpoints
from greenflux.analysis.scenarios import PeriodWeather, PlanningScenario
from greenflux.studies import planning_common
from greenflux.studies.multistage_value import (
    ADAPTIVE_ARM,
    BASELINE_ARM,
    PHYSICS_DIVERGENCE_NOTE,
    PlantContext,
    ReplanTiming,
    _build_row,
    arm_parameters,
    assert_arms_share_sampler,
    cell_params_mapping,
    ci95_half_width,
    closed_loop_margin_unit,
    draw_realized_paths,
    fit_replan_cost_curve,
    measure_paired_difference,
    measure_physics_paths,
    minimum_detectable_effect,
    paired_statistics,
    physics_row_from_payload,
    project_arm_path_wall_s,
    relative_precision,
    replan_sizes,
    require_weather_process,
    required_sample_size,
    required_sample_size_for_precision,
    row_schema,
    sample_standard_error,
    sd_confidence_interval,
    stratified_probe_weeks,
)
from greenflux.studies.params import PlanningStudyParams
from greenflux.studies.runners import make_macro_step_week

try:  # cvxpy is an optional extra; the solve-backed tests skip without it
    import cvxpy  # noqa: F401

    HAS_CVXPY = True
except ImportError:  # pragma: no cover - environment dependent
    HAS_CVXPY = False


COEFFS = MacroCoefficients(
    gas_kwh_per_degreeday_m2=0.35,
    biomass_kg_per_light_mol=0.0032,
    biomass_kg_per_co2_ppm=1e-5,
    heating_offset_c_per_light_w=0.01,
)


def _mapping(**overrides):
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
        max_light_w_m2=200.0,
        light_w_to_mol_m2_day=0.2,
        max_co2_ppm=0.0,
        electricity_price_per_kwh=0.1,
        co2_price_per_kg=0.1,
        spot_price_per_kg=10.0,
        light_kwh_per_w=0.024,
        co2_kg_per_ppm=1e-4,
        cdd_required=40.0,
        n_scenarios=6,
        temperature_season_sigma_c=2.0,
        temperature_ar1_rho=0.7,
        solar_season_sigma=0.3,
        gas_price_mean=0.06,
        gas_price_sigma_log=0.3,
        spot_price_sigma_log=0.3,
        forecast_skill_days=10.0,
        forecast_day1_sigma_c=1.0,
        objective="cost_and_penalty",
        seed=7,
        use_weather_process=True,
        n_realized_paths=4,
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
    return mapping


def _days(n=20, temperature_c=10.0, solar=8.0):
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


def _context(**overrides):
    return PlantContext(
        project_id="fixture",
        projects_root="projects",
        data_root="data/raw",
        params_mapping=_mapping(**overrides),
        days=_days(),
        coefficients=COEFFS,
        yield_response=None,
    )


class _InfeasiblePlan:
    """What ``solve_stochastic_plan`` returns when the LP does not solve: empty lever vectors."""

    status = "infeasible"
    temperature_c = ()
    light_w_m2 = ()
    co2_ppm = ()
    expected_margin = float("nan")


def _row(
    *,
    path_index=0,
    plant="surrogate",
    margin_unit="margin_closed_loop_20d_cumulative_offtake",
    adaptive=1.0,
    baseline=0.0,
    status_adaptive="optimal",
    status_baseline="optimal",
):
    return _build_row(
        plant=plant,
        path_index=path_index,
        lookback_regimes=2,
        sigma=2.0,
        margin_unit=margin_unit,
        margin_adaptive=adaptive,
        margin_baseline=baseline,
        replans_adaptive=[{"week": 0, "solve_status": status_adaptive}],
        replans_baseline=[{"week": 0, "solve_status": status_baseline}],
        mode_divergence=True,
        mode_divergence_note=None,
        same_ensemble_verified=True,
        wall_adaptive=1.0,
        wall_baseline=0.5,
    )


# --- property 1: a single shared draw; the sampler cannot be forked --------------------------


class SharedDrawTest(unittest.TestCase):
    def test_arms_differ_only_in_the_affine_fields(self):
        base = PlanningStudyParams.from_mapping(_mapping())
        adaptive, baseline = arm_parameters(base, lookback_regimes=2)
        differing = {
            f.name
            for f in fields(PlanningStudyParams)
            if getattr(adaptive, f.name) != getattr(baseline, f.name)
        }
        self.assertEqual({"affine_rule", "affine_lookback_regimes"}, differing)
        # the sampler identity in particular: seed, ensemble size, sampler selection, sigmas
        for name in (
            "seed",
            "n_scenarios",
            "use_weather_process",
            "temperature_season_sigma_c",
            "temperature_ar1_rho",
            "solar_season_sigma",
            "gas_price_mean",
            "gas_price_sigma_log",
            "forecast_skill_days",
            "forecast_day1_sigma_c",
            "contracts",
            "cdd_required",
            "horizon_days",
        ):
            self.assertEqual(getattr(adaptive, name), getattr(baseline, name), name)

    def test_a_forked_sampler_is_refused_mutation(self):
        """MUTATION: the guard must be able to return the other answer."""

        base = PlanningStudyParams.from_mapping(_mapping())
        adaptive, baseline = arm_parameters(base, lookback_regimes=2)
        assert_arms_share_sampler(adaptive, baseline)  # the clean pair passes
        for forked in (
            replace(baseline, seed=baseline.seed + 1),
            replace(baseline, n_scenarios=baseline.n_scenarios + 1),
            replace(baseline, use_weather_process=False),
            replace(baseline, temperature_season_sigma_c=1.0),
        ):
            with self.assertRaises(ValueError) as caught:
                assert_arms_share_sampler(adaptive, forked)
            self.assertIn("forked", str(caught.exception))

    @unittest.skipUnless(HAS_CVXPY, "cvxpy not installed")
    def test_both_arms_same_sampler_every_replan(self):
        """``both_arms_same_sampler`` in the Phase 4 handoff, checked at run time.

        :func:`assert_arms_share_sampler` compares the CONFIGURATION; this compares what the two
        arms actually drew, replan by replan, via the pre-collapse ensemble size and channel
        spread ``ReplanDiagnostics`` records for every arm.
        """

        measurement = measure_paired_difference(
            _context(),
            plant="surrogate",
            lookback_regimes=2,
            n_paths=1,
            full_draw_size=4,
        )
        row = measurement.rows[0]
        self.assertTrue(row.same_ensemble_verified)
        self.assertEqual(4, row.n_replans_adaptive_mpc)
        self.assertEqual(row.n_replans_adaptive_mpc, row.n_replans_stochastic_mpc)
        # and the reported arm difference names ONLY the affine fields
        self.assertEqual(
            {"affine_rule", "affine_lookback_regimes"},
            set(measurement.arm_configuration_difference),
        )

    def test_the_pilot_paths_are_a_prefix_of_the_full_draw(self):
        p = PlanningStudyParams.from_mapping(_mapping())
        days = _days()
        small = draw_realized_paths(days, p, full_draw_size=3)
        full = draw_realized_paths(days, p, full_draw_size=12)
        self.assertEqual(3, len(small))
        for index, path in enumerate(small):
            self.assertEqual(
                path.period_outdoor_temperature_c,
                full[index].period_outdoor_temperature_c,
            )
            self.assertEqual(
                path.period_solar_light_sum_mol_m2_day,
                full[index].period_solar_light_sum_mol_m2_day,
            )
            self.assertEqual(path.gas_price_per_kwh, full[index].gas_price_per_kwh)
        # MUTATION: a different truth seed is NOT a prefix, so the check above can fail
        shifted = draw_realized_paths(days, replace(p, seed=p.seed + 1), full_draw_size=12)
        self.assertNotEqual(
            small[0].period_outdoor_temperature_c, shifted[0].period_outdoor_temperature_c
        )


# --- property 2: use_weather_process enforced --------------------------------------------------


class WeatherProcessRequiredTest(unittest.TestCase):
    def test_the_runner_refuses_the_default_off_configuration(self):
        off = PlanningStudyParams.from_mapping(_mapping(use_weather_process=False))
        self.assertFalse(off.use_weather_process)  # it really does default/parse to False
        with self.assertRaises(ValueError) as caught:
            require_weather_process(off)
        self.assertIn("use_weather_process must be True", str(caught.exception))
        with self.assertRaises(ValueError):
            arm_parameters(off, lookback_regimes=2)

    def test_the_cell_mapping_turns_it_on_and_keeps_the_instance(self):
        """MUTATION: the same helper accepts an off bag and returns an on one."""

        mapping = cell_params_mapping(
            _mapping(use_weather_process=False), lookback_regimes=2
        )
        p = PlanningStudyParams.from_mapping(mapping)
        self.assertTrue(p.use_weather_process)
        require_weather_process(p)
        # nothing about the OBLIGATION may be reduced by the cell mapping
        study = PlanningStudyParams.from_mapping(_mapping())
        self.assertEqual(study.contracts, p.contracts)
        self.assertEqual(study.cdd_required, p.cdd_required)
        self.assertEqual(study.horizon_days, p.horizon_days)
        self.assertEqual(study.n_scenarios, p.n_scenarios)


# --- property 3: both plants, one row schema ---------------------------------------------------


def _physics_payload(*, adaptive_margin, baseline_margin, statuses=("optimal", "optimal")):
    def arm(mode, margin, status):
        return {
            "realized_margin": margin,
            "realized_biomass_kg_m2": 0.5,
            "revenue": 10.0,
            "penalty": 1.0,
            "gas_cost": 2.0,
            "electricity_cost": 1.0,
            "co2_cost": 0.1,
            "deliveries": [],
            "plan_configuration": {
                "mode": mode,
                "ensemble": "conditioned_process",
                "conditioned": True,
                "affine_requested": True,
                "affine_active": mode == ADAPTIVE_ARM,
                "adaptive_state": "affine_on_conditioned_ensemble",
                "ensemble_fallback_reason": None,
                "replans": [{"week": 0, "solve_status": status}],
            },
        }

    return {
        ADAPTIVE_ARM: arm(ADAPTIVE_ARM, adaptive_margin, statuses[0]),
        BASELINE_ARM: arm(BASELINE_ARM, baseline_margin, statuses[1]),
    }


class RowSchemaTest(unittest.TestCase):
    @unittest.skipUnless(HAS_CVXPY, "cvxpy not installed")
    def test_both_plants_emit_the_same_row_schema(self):
        surrogate = measure_paired_difference(
            _context(), plant="surrogate", lookback_regimes=2, n_paths=1, full_draw_size=4
        )
        aggregate = {"n_paths": 1}
        per_path = {0: _physics_payload(adaptive_margin=3.0, baseline_margin=2.5)}
        with mock.patch(
            "greenflux.studies.mpc_physics_sweep.run_physics_sweep",
            return_value=(aggregate, per_path),
        ):
            physics = measure_paired_difference(
                _context(), plant="physics", lookback_regimes=2, n_paths=1, full_draw_size=4
            )
        self.assertEqual(
            sorted(surrogate.rows[0].to_mapping()), sorted(physics.rows[0].to_mapping())
        )
        self.assertEqual(sorted(row_schema()), sorted(surrogate.rows[0].to_mapping()))
        self.assertEqual("surrogate", surrogate.rows[0].plant)
        self.assertEqual("physics", physics.rows[0].plant)

    def test_physics_rows_document_the_missing_divergence_rather_than_omit_it(self):
        p = PlanningStudyParams.from_mapping(_mapping())
        row = physics_row_from_payload(
            _physics_payload(adaptive_margin=3.0, baseline_margin=2.5),
            path_index=0,
            lookback_regimes=2,
            p=p,
        )
        mapping = row.to_mapping()
        self.assertIn("mode_divergence_available", mapping)
        self.assertFalse(mapping["mode_divergence_available"])
        self.assertIsNone(mapping["mode_divergence"])
        self.assertEqual(PHYSICS_DIVERGENCE_NOTE, mapping["mode_divergence_note"])
        self.assertAlmostEqual(0.5, row.difference)

    def test_a_physics_payload_without_plan_configuration_is_refused(self):
        """MUTATION: without solve_status the row cannot be built, rather than defaulting."""

        payload = _physics_payload(adaptive_margin=3.0, baseline_margin=2.5)
        del payload[ADAPTIVE_ARM]["plan_configuration"]
        with self.assertRaises(ValueError) as caught:
            physics_row_from_payload(
                payload,
                path_index=0,
                lookback_regimes=2,
                p=PlanningStudyParams.from_mapping(_mapping()),
            )
        self.assertIn("plan_configuration", str(caught.exception))

    def test_the_physics_driver_reuses_the_shipped_sweep(self):
        aggregate = {"n_paths": 2}
        per_path = {
            0: _physics_payload(adaptive_margin=3.0, baseline_margin=2.5),
            1: _physics_payload(adaptive_margin=4.0, baseline_margin=4.25),
        }
        with mock.patch(
            "greenflux.studies.mpc_physics_sweep.run_physics_sweep",
            return_value=(aggregate, per_path),
        ) as sweep:
            rows, wall = measure_physics_paths(
                _context(), lookback_regimes=2, n_paths=2, full_draw_size=4
            )
        kwargs = sweep.call_args.kwargs
        self.assertTrue(kwargs["return_per_path"])
        self.assertEqual(2, kwargs["n_physics_paths"])
        self.assertEqual(4, kwargs["n_realized_paths"])
        # the same "truth" seed offset the macro sweep uses, so the paths are paired
        self.assertEqual(7 + 10_000, kwargs["seed"])
        self.assertTrue(kwargs["params_mapping"]["use_weather_process"])
        self.assertEqual(2, kwargs["params_mapping"]["affine_lookback_regimes"])
        self.assertEqual(2, len(rows))
        self.assertGreaterEqual(wall, 0.0)

    def test_explicit_indices_drive_the_worker_directly_and_agree_with_the_prefix(self):
        """Resumability: an interrupted 65-path arm must not have to restart at index 0."""

        payloads = {
            0: _physics_payload(adaptive_margin=3.0, baseline_margin=2.5),
            1: _physics_payload(adaptive_margin=4.0, baseline_margin=4.25),
            2: _physics_payload(adaptive_margin=5.0, baseline_margin=4.5),
        }

        def fake_worker(payload):
            index = payload[6]
            return index, payloads[index]

        landed = []
        with mock.patch(
            "greenflux.studies.mpc_physics_sweep._run_one_path", fake_worker
        ):
            rows, _wall = measure_physics_paths(
                _context(),
                lookback_regimes=2,
                n_paths=3,
                full_draw_size=4,
                path_indices=[2, 0],
                max_workers=1,
                on_row=landed.append,
            )
        self.assertEqual([0, 2], [row.path_index for row in rows])
        self.assertEqual({0, 2}, {row.path_index for row in landed})
        # the SAME index produces the SAME row whichever route built it
        with mock.patch(
            "greenflux.studies.mpc_physics_sweep.run_physics_sweep",
            return_value=({}, {0: payloads[0], 1: payloads[1], 2: payloads[2]}),
        ):
            prefix, _wall = measure_physics_paths(
                _context(), lookback_regimes=2, n_paths=3, full_draw_size=4
            )
        by_index = {row.path_index: row.to_mapping() for row in prefix}
        for row in rows:
            self.assertEqual(by_index[row.path_index], row.to_mapping())

    def test_a_path_index_outside_the_draw_is_refused(self):
        with self.assertRaises(ValueError):
            measure_physics_paths(
                _context(),
                lookback_regimes=2,
                n_paths=1,
                full_draw_size=4,
                path_indices=[9],
                max_workers=1,
            )


# --- property 4: typed margins; cross-unit aggregation is refused ------------------------------


class MarginUnitTest(unittest.TestCase):
    def test_the_unit_is_derived_from_the_instance_not_a_literal(self):
        p = PlanningStudyParams.from_mapping(_mapping())
        self.assertEqual("margin_closed_loop_20d_cumulative_offtake", closed_loop_margin_unit(p))
        # a substituted horizon or obligation produces a DIFFERENT unit, which is what makes the
        # aggregation guard reachable in practice rather than only under a hand-built row
        self.assertNotEqual(
            closed_loop_margin_unit(p),
            closed_loop_margin_unit(replace(p, horizon_days=112)),
        )

    def test_cross_unit_aggregation_is_refused_mutation(self):
        same = [_row(path_index=0), _row(path_index=1, adaptive=2.0)]
        stats = paired_statistics(same)  # the same-unit sample aggregates fine
        self.assertEqual(2, stats.n)
        foreign = _row(path_index=2, margin_unit="margin_open_loop_112d")
        with self.assertRaises(ValueError) as caught:
            paired_statistics([*same, foreign])
        self.assertIn("margin_closed_loop_20d_cumulative_offtake", str(caught.exception))
        self.assertIn("margin_open_loop_112d", str(caught.exception))


# --- property 5: sample-sd standard error ------------------------------------------------------


class StandardErrorTest(unittest.TestCase):
    def test_the_sample_convention_is_used_not_the_population_one(self):
        values = [0.1, -0.2, 0.35, 0.05, -0.5]
        sd, se = sample_standard_error(values)
        self.assertAlmostEqual(statistics.stdev(values), sd, places=15)
        self.assertAlmostEqual(sd / math.sqrt(len(values)), se, places=15)
        # MUTATION: the population convention the repo's two existing helpers use is DIFFERENT,
        # so delegating to them would silently shift every interval this phase publishes
        population = statistics.pstdev(values) / math.sqrt(len(values))
        self.assertNotAlmostEqual(population, se, places=6)
        self.assertLess(population, se)

    def test_the_self_check_travels_with_the_statistic(self):
        rows = [
            _row(path_index=0, adaptive=1.0),
            _row(path_index=1, adaptive=1.4),
            _row(path_index=2, adaptive=0.7),
        ]
        stats = paired_statistics(rows)
        self.assertTrue(stats.se_self_check_ok)
        self.assertLess(abs(stats.se - stats.sd / math.sqrt(stats.n)), 1e-12)
        self.assertAlmostEqual(statistics.stdev([1.0, 1.4, 0.7]), stats.sd, places=15)

    def test_the_sd_interval_and_the_mde_are_intervals_not_points(self):
        low, high = sd_confidence_interval(sd=1.0, n=20)
        self.assertAlmostEqual(0.76, low, places=2)
        self.assertAlmostEqual(1.46, high, places=2)
        self.assertLess(low, 1.0)
        self.assertGreater(high, 1.0)
        # the MDE must be monotone in the sd and decreasing in n, or the sizing rule is nonsense
        mde_low = minimum_detectable_effect(sd=low, n=24)
        mde_high = minimum_detectable_effect(sd=high, n=24)
        self.assertLess(mde_low, mde_high)
        self.assertLess(
            minimum_detectable_effect(sd=1.0, n=65),
            minimum_detectable_effect(sd=1.0, n=24),
        )
        self.assertIsNone(minimum_detectable_effect(sd=0.0, n=24))
        self.assertIsNone(minimum_detectable_effect(sd=1.0, n=1))


# --- property 6: solve status excludes a season that was never planned -------------------------


class SolveStatusTest(unittest.TestCase):
    def test_a_non_optimal_replan_marks_and_excludes_the_row_mutation(self):
        clean = [_row(path_index=0), _row(path_index=1, adaptive=2.0)]
        self.assertEqual(2, paired_statistics(clean).n)
        dirty = _row(path_index=2, adaptive=9.0, status_adaptive="infeasible")
        self.assertTrue(dirty.excluded)
        self.assertEqual(1, dirty.n_non_optimal_adaptive_mpc)
        self.assertIn("infeasible", dirty.exclusion_reason)
        stats = paired_statistics([*clean, dirty])
        self.assertEqual(2, stats.n)
        self.assertEqual(1, stats.n_excluded)
        self.assertEqual((2,), stats.excluded_path_indices)
        self.assertNotIn(9.0, stats.values)
        # MUTATION: the SAME row with an optimal status is retained, so exclusion is a
        # measurement and not a constant
        retained = _row(path_index=2, adaptive=9.0, status_adaptive="optimal")
        self.assertFalse(retained.excluded)
        self.assertEqual(3, paired_statistics([*clean, retained]).n)
        # and the unexcluded view is still reachable, so the exclusion can be audited
        self.assertEqual(3, paired_statistics([*clean, dirty], exclude_non_optimal=False).n)

    def test_the_baseline_arm_can_also_fail_the_row(self):
        dirty = _row(path_index=0, status_baseline="infeasible")
        self.assertTrue(dirty.excluded)
        self.assertEqual(0, dirty.n_non_optimal_adaptive_mpc)
        self.assertEqual(1, dirty.n_non_optimal_stochastic_mpc)

    @unittest.skipUnless(HAS_CVXPY, "cvxpy not installed")
    def test_an_infeasible_solve_reaches_the_row_end_to_end(self):
        """The 16 degC fallback is silent everywhere else; only solve_status attributes it."""

        with mock.patch.object(
            planning_common, "solve_stochastic_plan", return_value=_InfeasiblePlan()
        ):
            measurement = measure_paired_difference(
                _context(), plant="surrogate", lookback_regimes=2, n_paths=1, full_draw_size=4
            )
        row = measurement.rows[0]
        self.assertEqual("infeasible", row.solve_status_adaptive_mpc)
        self.assertEqual("infeasible", row.solve_status_stochastic_mpc)
        self.assertTrue(row.excluded)
        self.assertEqual(0, measurement.statistics.n)
        self.assertTrue(measurement.statistics.degenerate_sample)


# --- property 7: degenerate samples are labelled -----------------------------------------------


class DegenerateSampleTest(unittest.TestCase):
    def test_n_below_two_is_labelled_not_zero(self):
        stats = paired_statistics([_row(path_index=0)])
        self.assertTrue(stats.degenerate_sample)
        self.assertIn("n=1", stats.degenerate_reason)
        self.assertIsNone(stats.sd)
        self.assertIsNone(stats.se)
        self.assertIsNone(stats.t)
        self.assertIsNone(stats.ci95_low)
        self.assertIsNone(stats.sd_ci95_high)
        self.assertEqual(1.0, stats.mean)

    def test_zero_variance_is_labelled_not_infinite(self):
        rows = [_row(path_index=i) for i in range(3)]
        stats = paired_statistics(rows)
        self.assertTrue(stats.degenerate_sample)
        self.assertIn("zero variance", stats.degenerate_reason)
        self.assertEqual(0.0, stats.sd)
        self.assertEqual(0.0, stats.se)
        self.assertIsNone(stats.t)
        self.assertIsNone(stats.p_two_sided)
        # MUTATION: one path with a different difference makes it a real sample again
        rows[2] = _row(path_index=2, adaptive=1.5)
        live = paired_statistics(rows)
        self.assertFalse(live.degenerate_sample)
        self.assertIsNotNone(live.t)
        self.assertIsNotNone(live.sd_ci95_low)

    def test_an_empty_row_set_is_refused(self):
        with self.assertRaises(ValueError):
            paired_statistics([])


# --- the within-cell cost projection -----------------------------------------------------------


class CostProjectionTest(unittest.TestCase):
    """The projection must never assume a constant per-replan rate — that was the ~30x error."""

    def _timings(self, pairs):
        return tuple(
            ReplanTiming(week=w, n_regimes=r, wall_s=t, solve_status="optimal")
            for w, r, t in pairs
        )

    def test_probe_weeks_span_the_shrinking_horizon(self):
        weeks = stratified_probe_weeks(112, n_points=5)
        self.assertEqual((0, 28, 56, 83, 111), weeks)
        # MUTATION: consecutive front-loaded weeks would all carry nearly the same n_regimes and
        # could not identify the scaling at all
        study_like = PlanningStudyParams.from_mapping(
            _mapping(horizon_days=112, regime_length_days=1)
        )
        sizes = replan_sizes(study_like, 112)
        spread = {sizes[w] for w in weeks}
        self.assertEqual({112, 84, 56, 29, 1}, spread)
        self.assertEqual({112, 111, 110}, {sizes[w] for w in (0, 1, 2)})

    def test_replan_sizes_shrink_one_regime_per_replan(self):
        p = PlanningStudyParams.from_mapping(_mapping())
        sizes = replan_sizes(p, 20)
        self.assertEqual((4, 3, 2, 1), sizes)

    def test_the_fitted_exponent_recovers_a_known_power_law(self):
        fit = fit_replan_cost_curve(
            self._timings([(0, 100, 2.0 * 100**1.5), (1, 10, 2.0 * 10**1.5)])
        )
        self.assertAlmostEqual(1.5, fit["b"], places=9)
        self.assertAlmostEqual(2.0, fit["a"], places=9)

    def test_the_projection_uses_interpolation_not_the_global_fit(self):
        """The global fit under-reads a convex curve at its expensive end; interpolation cannot."""

        timings = self._timings(
            [(0, 112, 167.75), (28, 84, 37.54), (56, 56, 13.19), (83, 29, 2.62), (111, 1, 0.21)]
        )
        sizes = tuple(range(112, 0, -1))
        projection = project_arm_path_wall_s(timings=timings, all_n_regimes=sizes)
        self.assertEqual(5, projection["n_replans_measured"])
        self.assertEqual(112, projection["n_replans"])
        # the fit reproduces only ~53 s at 112 regimes against a measured 167.75, so the
        # fit-only total is far below the interpolated one — the reason interpolation is used
        fitted_at_112 = projection["fit"]["a"] * 112 ** projection["fit"]["b"]
        self.assertLess(fitted_at_112, 0.5 * 167.75)
        self.assertGreater(
            projection["projected_wall_s"], 1.2 * projection["projected_wall_s_global_power_fit"]
        )
        # and it is anchored: the projection cannot be below the measurements it contains
        self.assertGreater(projection["projected_wall_s"], projection["measured_wall_s"])

    def test_required_sample_size_is_the_inverse_of_the_mde(self):
        n = required_sample_size(sd=0.15, target_effect=0.05)
        self.assertIsNotNone(n)
        self.assertLessEqual(minimum_detectable_effect(sd=0.15, n=n), 0.05)
        self.assertGreater(minimum_detectable_effect(sd=0.15, n=n - 1), 0.05)
        # monotone in the sd: a wider sd needs more paths, and quadratically so
        self.assertGreater(
            required_sample_size(sd=0.30, target_effect=0.05),
            required_sample_size(sd=0.15, target_effect=0.05),
        )
        self.assertIsNone(required_sample_size(sd=0.0, target_effect=0.05))
        self.assertIsNone(required_sample_size(sd=0.15, target_effect=0.0))


# --- precision: the estimation basis the re-anchored verdict is sized on ------------------------


class RelativePrecisionTest(unittest.TestCase):
    """``ci95_half_width`` / ``relative_precision`` / ``required_sample_size_for_precision``."""

    def test_the_half_width_is_the_t_interval_the_paired_statistic_already_reports(self):
        # the primitive must reproduce the CI paired_statistics computes, or the verdict would be
        # sized on a different interval from the one the artifact publishes
        rows = [
            _row(path_index=0, adaptive=1.0),
            _row(path_index=1, adaptive=1.4),
            _row(path_index=2, adaptive=0.7),
        ]
        stats = paired_statistics(rows)
        half = ci95_half_width(sd=stats.sd, n=stats.n)
        self.assertAlmostEqual(stats.ci95_high - stats.mean, half, places=12)
        self.assertAlmostEqual(stats.mean - stats.ci95_low, half, places=12)

    def test_the_half_width_shrinks_with_n_and_grows_with_the_sd(self):
        self.assertLess(ci95_half_width(sd=1.0, n=65), ci95_half_width(sd=1.0, n=24))
        self.assertLess(ci95_half_width(sd=0.5, n=24), ci95_half_width(sd=1.0, n=24))
        self.assertIsNone(ci95_half_width(sd=1.0, n=1))

    def test_relative_precision_is_the_half_width_over_the_effect(self):
        half = ci95_half_width(sd=0.19188156754995442, n=65)
        self.assertAlmostEqual(
            half / 0.5284840048964294,
            relative_precision(sd=0.19188156754995442, n=65, effect=0.5284840048964294),
            places=15,
        )
        # sign of the effect must not matter: the pilot's mean could have come out negative and
        # the design's precision would be identical
        self.assertAlmostEqual(
            relative_precision(sd=0.2, n=24, effect=0.5),
            relative_precision(sd=0.2, n=24, effect=-0.5),
            places=15,
        )

    def test_a_zero_effect_is_undefined_rather_than_infinite(self):
        # returning inf would serialise as a bare Infinity literal and the artifact re-reads
        # itself with parse_constant raising, so this None is load-bearing, not defensive
        self.assertIsNone(relative_precision(sd=0.2, n=24, effect=0.0))
        self.assertIsNone(relative_precision(sd=0.2, n=24, effect=float("nan")))
        self.assertIsNone(
            required_sample_size_for_precision(
                sd=0.2, effect=0.0, target_relative_precision=0.2
            )
        )

    def test_required_n_for_precision_is_the_exact_inverse(self):
        n = required_sample_size_for_precision(
            sd=0.2802567750575574, effect=0.5284840048964294, target_relative_precision=0.20
        )
        self.assertIsNotNone(n)
        self.assertLessEqual(
            relative_precision(sd=0.2802567750575574, n=n, effect=0.5284840048964294), 0.20
        )
        # exact: n-1 must FAIL, which is what makes the reported "required n" a boundary and not
        # merely a sufficient number
        self.assertGreater(
            relative_precision(sd=0.2802567750575574, n=n - 1, effect=0.5284840048964294), 0.20
        )

    def test_required_n_is_monotone_in_the_sd_and_in_the_target(self):
        wider = required_sample_size_for_precision(
            sd=0.4, effect=0.5, target_relative_precision=0.20
        )
        narrower = required_sample_size_for_precision(
            sd=0.2, effect=0.5, target_relative_precision=0.20
        )
        self.assertGreater(wider, narrower)
        tighter = required_sample_size_for_precision(
            sd=0.2, effect=0.5, target_relative_precision=0.10
        )
        self.assertGreater(tighter, narrower)
        self.assertIsNone(
            required_sample_size_for_precision(
                sd=0.0, effect=0.5, target_relative_precision=0.20
            )
        )

    def test_precision_and_detection_are_different_questions(self):
        """A design can be well-powered against a small target yet estimate the effect loosely.

        This is the whole reason the anchor moved. The MDE needs a declared target effect; the
        half-width needs none, and the two orderings do not track each other.
        """

        sd, n = 0.19188156754995442, 65
        mde = minimum_detectable_effect(sd=sd, n=n)
        half = ci95_half_width(sd=sd, n=n)
        # the 80%-power MDE is materially WIDER than the 95% interval's half-width: a design that
        # can just barely reject zero against an effect of MDE size still reports that effect with
        # an interval of roughly +/- 70% of it
        self.assertGreater(mde, half)
        self.assertGreater(relative_precision(sd=sd, n=n, effect=mde), 0.5)


# --- the macro plant: bit-for-bit, and the week==0 reset guard ---------------------------------


class _Curve:
    """A concave cumulative-yield curve; deterministic and dependency-free."""

    def __init__(self, day):
        self.day = day

    def evaluate(self, cumulative_light_mol):
        saturating = 200.0 * (1.0 - math.exp(-float(cumulative_light_mol) / 200.0))
        return 0.004 * saturating * (1.0 + 0.01 * self.day)


class _YieldResponse:
    def curve_for_day(self, day):
        return _Curve(day)


def _macro_path(n=20):
    rng = np.random.default_rng(5)
    return PlanningScenario(
        period_outdoor_temperature_c=tuple(float(8.0 + rng.normal(0.0, 1.0)) for _ in range(n)),
        period_solar_light_sum_mol_m2_day=tuple(
            float(max(0.0, 7.0 + rng.normal(0.0, 0.8))) for _ in range(n)
        ),
        gas_price_per_kwh=0.061,
        probability=1.0,
    )


def _drive(step_week, *, n_weeks, first_week=0):
    """Replay ``n_weeks`` weeks through one plant instance, starting at ``first_week``."""

    return [
        [
            round(out.biomass_gain_kg_m2, 12),
            round(out.gas_kwh_m2, 12),
            round(out.degree_days, 12),
        ]
        for out in (
            step_week(
                None,
                WeekSetpoints(temperature_c=18.0 + week, light_w_m2=40.0, co2_ppm=0.0),
                week,
            )
            for week in range(first_week, first_week + n_weeks)
        )
    ]


def _digest(payload) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, allow_nan=False).encode("utf-8")
    ).hexdigest()


#: Pinned digests of the extracted macro plant. Regenerating either of these means the plant
#: changed; every closed-loop margin in Phases 4 and 5 is measured on it.
MACRO_PLANT_DIGEST_LINEAR = "af80fc44024620580b7407717e02924072c54e42dd2204185572360df12d0ff0"
MACRO_PLANT_DIGEST_RESPONSE = "20dd35d220e1e5562639d9bd17f431f77d31e86852fa52ddd5e245a1ba6afc05"


class MacroPlantTest(unittest.TestCase):
    """``make_macro_step_week`` — extracted from ``_mpc_monte_carlo``, previously untested."""

    def setUp(self):
        self.p = PlanningStudyParams.from_mapping(_mapping())
        self.path = _macro_path(self.p.horizon_days)
        self.n_weeks = self.p.horizon_days // self.p.regime_length_days

    def _plant(self, *, yield_response):
        return make_macro_step_week(
            path=self.path,
            p=self.p,
            coefficients=COEFFS,
            yield_response=yield_response,
        )

    def test_the_linear_plant_is_bit_for_bit(self):
        outcomes = _drive(self._plant(yield_response=None), n_weeks=self.n_weeks)
        self.assertEqual(MACRO_PLANT_DIGEST_LINEAR, _digest(outcomes))

    def test_the_response_plant_is_bit_for_bit(self):
        outcomes = _drive(self._plant(yield_response=_YieldResponse()), n_weeks=self.n_weeks)
        self.assertEqual(MACRO_PLANT_DIGEST_RESPONSE, _digest(outcomes))

    def test_the_week_zero_reset_makes_one_instance_reusable_across_modes(self):
        """The guard whose comment says omitting it "starves every mode after the first".

        ``monte_carlo_modes`` builds ONE ``step_week`` per path and replays it for every mode, so
        the contract is that a second season through the same instance reproduces the first
        exactly. Nothing in the 1020-test suite pinned that before this test.
        """

        plant = self._plant(yield_response=_YieldResponse())
        first = _drive(plant, n_weeks=self.n_weeks)
        second = _drive(plant, n_weeks=self.n_weeks)
        self.assertEqual(first, second)
        self.assertEqual(MACRO_PLANT_DIGEST_RESPONSE, _digest(second))

    def test_that_equality_is_a_measurement_and_not_a_tautology_mutation(self):
        """MUTATION: without a week-0 restart the SAME instance produces different outcomes.

        This is what a deleted reset guard does to every mode after the first. If this test ever
        starts passing with `assertEqual`, the banked state is gone and the reset guard has
        stopped protecting anything.
        """

        plant = self._plant(yield_response=_YieldResponse())
        first = _drive(plant, n_weeks=self.n_weeks)
        # a second pass that never touches week 0 keeps the banked light and yield
        starved = _drive(plant, n_weeks=self.n_weeks - 1, first_week=1)
        self.assertNotEqual(first[1:], starved)
        # and specifically, it is STARVED: the concave curve gives back less on the same weeks
        for banked, fresh in zip(starved, first[1:]):
            self.assertLess(banked[0], fresh[0])

    def test_the_linear_plant_carries_no_banked_state(self):
        """The reset only matters on the measured-response path; the linear one is memoryless."""

        plant = self._plant(yield_response=None)
        first = _drive(plant, n_weeks=self.n_weeks)
        starved = _drive(plant, n_weeks=self.n_weeks - 1, first_week=1)
        self.assertEqual(first[1:], starved)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
