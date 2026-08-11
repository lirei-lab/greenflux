import unittest
from dataclasses import replace

from greenflux.analysis.economics import CropContract, offtake_schedule
from greenflux.analysis.receding_horizon import (
    MonteCarloResult,
    StepOutcome,
    WeekSetpoints,
    monte_carlo_modes,
    raising_plan_remaining,
    run_closed_loop,
    summarize_mode_economics,
    summarize_mode_reliability,
)


class _StubConfiguration:
    """Minimal stand-in for ``studies.planning_common.PlanConfiguration``.

    ``monte_carlo_modes`` duck-types the configuration record (``signature`` /
    ``static_mapping``) so that ``analysis`` keeps no dependency on ``studies``.
    """

    def __init__(self, mode, **facts):
        self.mode = mode
        self.facts = facts
        self.replans = []

    def signature(self):
        return (self.mode,) + tuple(sorted(self.facts.items()))

    def static_mapping(self):
        return {"mode": self.mode, **self.facts}


class _StubDiagnostics:
    """A per-replan record: only ``to_mapping()`` is part of the duck-typed contract."""

    def __init__(self, week):
        self.week = week

    def to_mapping(self):
        return {"week": self.week}


def _economics():
    return dict(
        contracts=(CropContract(quantity_kg_m2=1.0, due_period=2, price_per_kg=10.0,
                                shortfall_penalty_per_kg=20.0),),
        spot_price_per_kg=1.0, gas_price_per_kwh=0.05,
        electricity_price_per_kwh=0.05, light_kwh_per_w=0.024, co2_price_per_kg=0.0,
        co2_kg_per_ppm=0.0, week_days=7.0,
    )


class RecedingHorizonTest(unittest.TestCase):
    def _fakes(self, plant_gain):
        def step_week(state, setpoints, week):
            return StepOutcome(new_state=state + 1, biomass_gain_kg_m2=plant_gain,
                               gas_kwh_m2=1.0, degree_days=6.0)

        calls = {"open": 0, "remaining": []}

        def plan_open_loop():
            calls["open"] += 1
            return (WeekSetpoints(16.0, 40.0, 0.0), WeekSetpoints(16.0, 40.0, 0.0))

        def plan_remaining(week, initial_biomass, initial_degree_days):
            calls["remaining"].append((week, round(initial_biomass, 3)))
            deficit = max(0.0, 0.9 - initial_biomass)
            return WeekSetpoints(16.0, 40.0 + 200.0 * deficit, 0.0)

        return step_week, plan_open_loop, plan_remaining, calls

    def test_open_loop_applies_fixed_schedule_without_replanning(self):
        step_week, plan_open_loop, plan_remaining, calls = self._fakes(plant_gain=0.4)
        res = run_closed_loop(mode="open_loop", n_weeks=2, initial_state=0,
                              plan_open_loop=plan_open_loop, plan_remaining=plan_remaining,
                              step_week=step_week, **_economics())
        self.assertEqual(calls["open"], 1)
        self.assertEqual(calls["remaining"], [])
        self.assertEqual([s.light_w_m2 for s in res.weekly_setpoints], [40.0, 40.0])
        self.assertAlmostEqual(res.realized_biomass_kg_m2, 0.8)

    def test_mpc_replans_every_week_and_reacts_to_state(self):
        step_week, plan_open_loop, plan_remaining, calls = self._fakes(plant_gain=0.4)
        res = run_closed_loop(mode="stochastic_mpc", n_weeks=2, initial_state=0,
                              plan_open_loop=plan_open_loop, plan_remaining=plan_remaining,
                              step_week=step_week, **_economics())
        self.assertEqual(len(calls["remaining"]), 2)
        self.assertEqual(calls["remaining"][0], (0, 0.0))
        self.assertEqual(calls["remaining"][1], (1, 0.4))
        self.assertGreater(res.weekly_setpoints[0].light_w_m2, 40.0)

    def test_realized_margin_accounting(self):
        step_week, plan_open_loop, plan_remaining, calls = self._fakes(plant_gain=0.4)
        res = run_closed_loop(mode="open_loop", n_weeks=2, initial_state=0,
                              plan_open_loop=plan_open_loop, plan_remaining=plan_remaining,
                              step_week=step_week, **_economics())
        revenue = 10.0 * 0.8
        penalty = 20.0 * 0.2
        gas = 0.05 * 2.0
        light = 0.05 * 0.024 * (40.0 * 7.0 * 2)
        self.assertAlmostEqual(res.realized_margin, revenue - penalty - gas - light, places=6)
        self.assertAlmostEqual(res.shortfall_kg_m2, 0.2)

    def test_unknown_mode_rejected(self):
        step_week, plan_open_loop, plan_remaining, _ = self._fakes(plant_gain=0.4)
        with self.assertRaises(ValueError):
            run_closed_loop(mode="banana", n_weeks=2, initial_state=0,
                            plan_open_loop=plan_open_loop, plan_remaining=plan_remaining,
                            step_week=step_week, **_economics())


class MonteCarloModesTest(unittest.TestCase):
    def _run(self, path_gains):
        def make_step_week(path):
            def step_week(state, setpoints, week):
                return StepOutcome(new_state=None, biomass_gain_kg_m2=path[week],
                                   gas_kwh_m2=0.0, degree_days=6.0)
            return step_week

        def make_plan_remaining(mode, path=None):
            light = 50.0 if mode != "deterministic_mpc" else 30.0
            return (
                lambda week, b, dd: WeekSetpoints(16.0, light, 0.0),
                _StubConfiguration(mode, affine_active=mode == "adaptive_mpc"),
            )

        def plan_open_loop():
            return (WeekSetpoints(16.0, 40.0, 0.0), WeekSetpoints(16.0, 40.0, 0.0))

        econ = dict(contracts=(CropContract(quantity_kg_m2=1.0, due_period=2, price_per_kg=10.0,
                                            shortfall_penalty_per_kg=20.0),),
                    spot_price_per_kg=1.0, gas_price_per_kwh=0.0, electricity_price_per_kwh=0.0,
                    light_kwh_per_w=0.0, co2_price_per_kg=0.0, co2_kg_per_ppm=0.0, week_days=7.0)
        return monte_carlo_modes(
            realized_paths=path_gains, make_step_week=make_step_week,
            make_plan_remaining=make_plan_remaining, plan_open_loop=plan_open_loop,
            economics_for_path=lambda path: econ, n_weeks=2, initial_state=None)

    def test_aggregates_and_win_rate(self):
        res = self._run([[0.6, 0.6], [0.4, 0.4]])
        self.assertIsInstance(res, MonteCarloResult)
        self.assertEqual(res.n_paths, 2)
        self.assertIn("stochastic_mpc", res.per_mode_mean)
        self.assertGreaterEqual(res.stochastic_win_rate, 0.0)
        self.assertLessEqual(res.stochastic_win_rate, 1.0)
        self.assertAlmostEqual(
            res.value_of_stochastic_in_loop_mean,
            res.per_mode_mean["stochastic_mpc"] - res.per_mode_mean["deterministic_mpc"], places=6)

    def test_empty_paths_rejected(self):
        with self.assertRaises(ValueError):
            self._run([])

    def test_paired_standard_errors_are_reported(self):
        res = self._run([[0.6, 0.6], [0.4, 0.4]])
        self.assertGreaterEqual(res.value_of_stochastic_in_loop_se, 0.0)
        self.assertGreaterEqual(res.value_of_feedback_se, 0.0)

    def test_a_single_path_has_no_standard_error(self):
        res = self._run([[0.6, 0.6]])
        self.assertEqual(res.value_of_stochastic_in_loop_se, 0.0)

    def test_pairing_beats_the_per_mode_spread(self):
        """The whole point of common random numbers: the paired SE must be far smaller.

        Both modes see the same weather, so path-to-path variance cancels in the difference.
        Reporting the per-mode spread would overstate the uncertainty on the comparison.
        """

        # four paths with wildly different productivity, but a constant gap between modes
        res = self._run([[0.1, 0.1], [0.9, 0.9], [0.3, 0.3], [0.7, 0.7]])
        spread = max(res.per_mode_std["stochastic_mpc"],
                     res.per_mode_std["deterministic_mpc"])
        self.assertGreater(spread, 0.0)
        self.assertLess(res.value_of_stochastic_in_loop_se, spread)

    def test_monte_carlo_runs_four_modes(self):
        """R5: the adaptive_mpc mode is scored by the same harness on the same realized paths."""

        res = self._run([[0.6, 0.6], [0.4, 0.4]])
        for mode in ("open_loop", "stochastic_mpc", "deterministic_mpc", "adaptive_mpc"):
            self.assertIn(mode, res.per_mode_mean)
            self.assertIn(mode, res.per_mode_std)

    def test_per_mode_configuration_is_reported(self):
        """Without this a reader of the aggregate cannot tell whether the adaptive arm was
        conditioned, or was a duplicate of stochastic_mpc under another name."""

        res = self._run([[0.6, 0.6], [0.4, 0.4]])
        self.assertIsNotNone(res.per_mode_configuration)
        self.assertTrue(res.per_mode_configuration["adaptive_mpc"]["affine_active"])
        self.assertFalse(res.per_mode_configuration["stochastic_mpc"]["affine_active"])
        # open_loop never invokes a planner, so it has no planner configuration
        self.assertNotIn("open_loop", res.per_mode_configuration)

    def test_the_first_paths_replan_diagnostics_are_carried(self):
        """The macro arm is the one most studies report (`n_physics_paths` is 0 in half the
        shipped configs), and it was the ONLY arm where the per-replan diagnostics — the day-0
        disturbance-spread collapse among them — were dropped on the floor. The physics sweep
        keeps ``replans_first_path`` and the parity gate keeps the channel spread; this makes
        the three agree."""

        seen = []

        def make_plan_remaining(mode, path=None):
            configuration = _StubConfiguration(mode, affine_active=mode == "adaptive_mpc")
            seen.append(configuration)

            def plan_remaining(week, b, dd):
                # the planner appends as the season runs, so the log is only complete AFTER
                # run_closed_loop returns — recording the mapping before it captured nothing
                configuration.replans.append(_StubDiagnostics(week))
                return WeekSetpoints(16.0, 40.0, 0.0)

            return plan_remaining, configuration

        res = monte_carlo_modes(
            realized_paths=[[0.6, 0.6], [0.4, 0.4]],
            make_step_week=lambda path: (lambda s, sp, w: StepOutcome(None, path[w], 0.0, 6.0)),
            make_plan_remaining=make_plan_remaining,
            plan_open_loop=lambda: (WeekSetpoints(16.0, 40.0, 0.0),) * 2,
            economics_for_path=lambda path: _economics(),
            n_weeks=2, initial_state=None)
        adaptive = res.per_mode_configuration["adaptive_mpc"]
        self.assertEqual(adaptive["replans_first_path"], [{"week": 0}, {"week": 1}])
        # FIRST path only: the diagnostics are path-specific, so they must not accumulate
        self.assertEqual(len(adaptive["replans_first_path"]), 2)

    def test_a_configuration_without_a_replan_log_is_still_reported(self):
        """``replans`` is optional in the duck-typed contract — ``analysis`` must not require
        a ``studies`` type."""

        res = self._run([[0.6, 0.6]])
        self.assertNotIn("replans_first_path", res.per_mode_configuration["adaptive_mpc"])
        self.assertTrue(res.per_mode_configuration["adaptive_mpc"]["affine_active"])

    def test_a_mode_configured_differently_across_paths_is_refused(self):
        """Paired paths must compare like with like, or the difference measures configuration."""

        counter = {"n": 0}

        def make_plan_remaining(mode, path=None):
            counter["n"] += 1
            return (
                lambda week, b, dd: WeekSetpoints(16.0, 40.0, 0.0),
                _StubConfiguration(mode, affine_active=counter["n"] > 4),
            )

        with self.assertRaisesRegex(ValueError, "configured differently across realized paths"):
            monte_carlo_modes(
                realized_paths=[[0.6, 0.6], [0.4, 0.4]],
                make_step_week=lambda path: (
                    lambda s, sp, w: StepOutcome(None, path[w], 0.0, 6.0)
                ),
                make_plan_remaining=make_plan_remaining,
                plan_open_loop=lambda: (WeekSetpoints(16.0, 40.0, 0.0),) * 2,
                economics_for_path=lambda path: _economics(),
                n_weeks=2, initial_state=None)

    def test_open_loop_is_given_a_planner_that_refuses_to_run(self):
        """SD-6: handing open_loop a working stochastic planner is correct only while
        run_closed_loop's dispatch holds. A stub that raises turns a future dispatch regression
        into an error instead of a silent value_of_feedback ~ 0."""

        def make_plan_remaining(mode, path=None):
            if mode == "open_loop":
                raise AssertionError("open_loop must not build a planner")
            return (
                lambda week, b, dd: WeekSetpoints(16.0, 40.0, 0.0),
                None,
            )

        res = monte_carlo_modes(
            realized_paths=[[0.6, 0.6]],
            make_step_week=lambda path: (lambda s, sp, w: StepOutcome(None, path[w], 0.0, 6.0)),
            make_plan_remaining=make_plan_remaining,
            plan_open_loop=lambda: (WeekSetpoints(16.0, 40.0, 0.0),) * 2,
            economics_for_path=lambda path: _economics(),
            n_weeks=2, initial_state=None)
        self.assertIn("open_loop", res.per_mode_mean)
        self.assertIsNone(res.per_mode_configuration)
        with self.assertRaisesRegex(AssertionError, "must run from the open-loop schedule"):
            raising_plan_remaining("open_loop")(0, 0.0, 0.0)


class AdaptiveModeReportingTest(unittest.TestCase):
    """The adaptive_mpc mode: scored by the same harness, and its divergence reported."""

    def test_adaptive_mpc_is_scored_by_the_same_harness(self):
        plan_open_loop, plan_remaining = _flat_planner()
        res = run_closed_loop(
            mode="adaptive_mpc", n_weeks=3, initial_state=None,
            plan_open_loop=plan_open_loop, plan_remaining=plan_remaining,
            step_week=_constant_plant([0.5, 0.5, 0.5]), **_offtake_economics())
        self.assertEqual(res.mode, "adaptive_mpc")
        self.assertEqual(res.status, "ok")
        self.assertEqual(len(res.weekly_setpoints), 3)
        # economics scoring shape matches the other modes
        self.assertIsNotNone(res.economics)
        self.assertEqual(len(res.per_delivery), 3)

    @staticmethod
    def _result(mode, lights):
        from greenflux.analysis.receding_horizon import RecedingHorizonResult

        return RecedingHorizonResult(
            mode=mode,
            realized_margin=0.0,
            weekly_setpoints=tuple(WeekSetpoints(16.0, l, 0.0) for l in lights),
            realized_biomass_kg_m2=0.0,
            realized_gas_kwh_m2=0.0,
            delivered_kg_m2=0.0,
            shortfall_kg_m2=0.0,
            status="ok",
        )

    def _raw(self, adaptive_lights):
        return {
            "open_loop": self._result("open_loop", [0.0, 0.0, 0.0]),
            "stochastic_mpc": self._result("stochastic_mpc", [40.0, 40.0, 40.0]),
            "deterministic_mpc": self._result("deterministic_mpc", [30.0, 30.0, 30.0]),
            "adaptive_mpc": self._result("adaptive_mpc", adaptive_lights),
        }

    def test_adaptive_mpc_commits_different_plans(self):
        """R5 precondition: when the modes commit different plans, _mode_divergence says so."""

        from greenflux.studies.runners import _mode_divergence

        divergence = _mode_divergence(
            self._raw([50.0, 20.0, 10.0]),
            adaptive_configuration={"affine_active": True, "adaptive_state": "x"},
        )
        self.assertTrue(divergence["adaptive_vs_stochastic_mpc_differ"])
        self.assertIn("affine rule active", divergence["adaptive_vs_stochastic_mpc_reason"])

    def test_adaptive_identical_to_stochastic_is_reported_not_hidden(self):
        """A measured 'not yet distinct' outcome is surfaced, not silently passed."""

        from greenflux.studies.runners import _mode_divergence

        divergence = _mode_divergence(
            self._raw([40.0, 40.0, 40.0]),
            adaptive_configuration={"affine_active": True, "adaptive_state": "x"},
        )
        self.assertFalse(divergence["adaptive_vs_stochastic_mpc_differ"])
        # the pair is still reported in plans_differ, so a reader can see it was compared
        self.assertIn("adaptive_mpc__vs__stochastic_mpc", divergence["plans_differ"])

    def test_a_degenerate_adaptive_arm_reports_null_not_false(self):
        """B2: with the affine rule inactive the adaptive arm's LP inputs are byte-identical to
        stochastic_mpc's, so ``differ`` can never be True. Publishing ``false`` under the key the
        Phase 4 gate publishes ``true`` for is a reporting trap; null plus a reason is not."""

        from greenflux.studies.runners import _mode_divergence

        divergence = _mode_divergence(
            self._raw([40.0, 40.0, 40.0]),
            adaptive_configuration={
                "affine_active": False,
                "adaptive_state": "affine_off_identical_to_stochastic_mpc",
            },
        )
        self.assertIsNone(divergence["adaptive_vs_stochastic_mpc_differ"])
        self.assertIn("by construction", divergence["adaptive_vs_stochastic_mpc_reason"])

    def test_a_degenerate_adaptive_pair_is_absent_from_plans_differ_too(self):
        """The same trap, one key over.

        ``adaptive_vs_stochastic_mpc_differ`` was fixed to ``null`` while the unconditional
        pairwise sweep next to it still published ``adaptive_mpc__vs__stochastic_mpc: false``
        for the identical comparison — and ``all_modes_identical`` reduced over it. A reader or
        a downstream aggregator would take the ``false`` at face value.
        """

        from greenflux.studies.runners import _mode_divergence

        divergence = _mode_divergence(
            self._raw([40.0, 40.0, 40.0]),
            adaptive_configuration={
                "affine_active": False,
                "adaptive_state": "affine_off_identical_to_stochastic_mpc",
            },
        )
        self.assertNotIn("adaptive_mpc__vs__stochastic_mpc", divergence["plans_differ"])
        # every other pair is still compared, including the adaptive/deterministic one
        self.assertIn("adaptive_mpc__vs__deterministic_mpc", divergence["plans_differ"])
        self.assertIn("stochastic_mpc__vs__open_loop", divergence["plans_differ"])

    def test_all_modes_identical_does_not_reduce_over_the_degenerate_pair(self):
        """With the structural pair excluded, ``all_modes_identical`` must be decided by the
        comparisons that could have gone either way."""

        from greenflux.studies.runners import _mode_divergence

        off = {"affine_active": False, "adaptive_state": "affine_off_identical_to_stochastic_mpc"}
        # every arm commits the same plan -> genuinely identical, and the excluded pair cannot
        # be what made it so
        same = self._result("x", [40.0, 40.0, 40.0])
        divergence = _mode_divergence(
            {m: same for m in
             ("open_loop", "stochastic_mpc", "deterministic_mpc", "adaptive_mpc")},
            adaptive_configuration=off,
        )
        self.assertTrue(divergence["all_modes_identical"])
        self.assertNotIn("adaptive_mpc__vs__stochastic_mpc", divergence["plans_differ"])
        # and a real disagreement elsewhere still flips it
        divergence = _mode_divergence(self._raw([40.0, 40.0, 40.0]), adaptive_configuration=off)
        self.assertFalse(divergence["all_modes_identical"])

    def test_the_pair_is_still_compared_when_the_affine_rule_is_active(self):
        from greenflux.studies.runners import _mode_divergence

        divergence = _mode_divergence(
            self._raw([50.0, 20.0, 10.0]),
            adaptive_configuration={"affine_active": True, "adaptive_state": "x"},
        )
        self.assertTrue(divergence["plans_differ"]["adaptive_mpc__vs__stochastic_mpc"])

    def test_a_missing_adaptive_arm_reports_null_not_false(self):
        from greenflux.studies.runners import _mode_divergence

        raw = self._raw([40.0, 40.0, 40.0])
        del raw["adaptive_mpc"]
        divergence = _mode_divergence(raw)
        self.assertIsNone(divergence["adaptive_vs_stochastic_mpc_differ"])
        self.assertIn("nothing to compare", divergence["adaptive_vs_stochastic_mpc_reason"])


def _offtake_economics(n_deliveries=3, quantity=0.5, tolerance=0.05):
    return dict(
        contracts=offtake_schedule(
            due_periods=[7 * (i + 1) for i in range(n_deliveries)],
            quantity_kg_m2=quantity,
            price_per_kg=10.0,
            shortfall_penalty_per_kg=10.0,
            surplus_penalty_per_kg=2.0,
            tolerance_fraction=tolerance,
        ),
        settlement="cumulative_offtake",
        spot_price_per_kg=0.0,
        gas_price_per_kwh=0.0,
        electricity_price_per_kwh=0.0,
        light_kwh_per_w=0.0,
        co2_price_per_kg=0.0,
        co2_kg_per_ppm=0.0,
        week_days=7.0,
    )


def _constant_plant(gain_per_week):
    def step_week(state, setpoints, week):
        gain = gain_per_week[week] if isinstance(gain_per_week, (list, tuple)) else gain_per_week
        return StepOutcome(new_state=None, biomass_gain_kg_m2=gain, gas_kwh_m2=0.0,
                           degree_days=6.0)

    return step_week


def _flat_planner(n_weeks=3):
    def plan_open_loop():
        return tuple(WeekSetpoints(16.0, 0.0, 0.0) for _ in range(n_weeks))

    def plan_remaining(week, biomass, dd):
        return WeekSetpoints(16.0, 0.0, 0.0)

    return plan_open_loop, plan_remaining


class CumulativeOfftakeClosedLoopTest(unittest.TestCase):
    """The closed loop must score the CUMULATIVE position at every scheduled date."""

    def _run(self, gains, **overrides):
        plan_open_loop, plan_remaining = _flat_planner()
        econ = _offtake_economics()
        econ.update(overrides)
        return run_closed_loop(
            mode="open_loop", n_weeks=3, initial_state=None,
            plan_open_loop=plan_open_loop, plan_remaining=plan_remaining,
            step_week=_constant_plant(gains), **econ)

    def test_on_target_season_is_unpenalized_and_paid_in_full(self):
        res = self._run([0.5, 0.5, 0.5])
        self.assertAlmostEqual(res.economics.penalty, 0.0)
        self.assertAlmostEqual(res.economics.revenue, 15.0)
        self.assertAlmostEqual(res.realized_margin, 15.0)
        self.assertEqual(res.delivery_shortfall_count(), 0)

    def test_a_deficit_carried_across_dates_is_charged_at_each_of_them(self):
        # 0.1 behind after week 1, recovered only in week 3
        res = self._run([0.4, 0.5, 0.6])
        self.assertEqual(res.delivery_shortfall_count(), 2)
        # bands 0.475 / 0.95 / 1.425 against positions 0.4 / 0.9 / 1.5
        self.assertAlmostEqual(res.economics.penalty, 10.0 * (0.075 + 0.05))
        self.assertAlmostEqual(res.shortfall_kg_m2, 0.125)

    def test_overshooting_is_discounted_through_the_surplus_penalty(self):
        res = self._run([0.7, 0.7, 0.7])
        # positions 0.7 / 1.4 / 2.1 against upper bands 0.525 / 1.05 / 1.575
        self.assertAlmostEqual(res.economics.penalty, 2.0 * (0.175 + 0.35 + 0.525))
        self.assertAlmostEqual(res.economics.revenue, 21.0)

    def test_deliveries_are_reported_per_date(self):
        res = self._run([0.5, 0.5, 0.5])
        self.assertEqual([d.due_period for d in res.per_delivery], [7, 14, 21])
        self.assertEqual(
            [d.cumulative_target_kg_m2 for d in res.per_delivery], [0.5, 1.0, 1.5]
        )
        self.assertEqual(res.cumulative_biomass_by_week, (0.5, 1.0, 1.5))

    def test_the_cumulative_position_carries_forward_between_dates(self):
        """Being ahead at date 1 must still count at date 2 — that is what cumulative means."""

        ahead_then_idle = self._run([1.0, 0.0, 0.5])  # positions 1.0 / 1.0 / 1.5
        self.assertEqual(ahead_then_idle.delivery_shortfall_count(), 0)

    def test_a_delivery_off_the_regime_grid_is_rejected(self):
        econ = _offtake_economics()
        econ["contracts"] = (replace(econ["contracts"][0], due_period=10),)
        plan_open_loop, plan_remaining = _flat_planner()
        with self.assertRaises(ValueError):
            run_closed_loop(
                mode="open_loop", n_weeks=3, initial_state=None,
                plan_open_loop=plan_open_loop, plan_remaining=plan_remaining,
                step_week=_constant_plant(0.5), **econ)

    def test_incremental_settlement_rejects_a_schedule(self):
        econ = _offtake_economics()
        econ["settlement"] = "incremental"
        plan_open_loop, plan_remaining = _flat_planner()
        with self.assertRaises(ValueError):
            run_closed_loop(
                mode="open_loop", n_weeks=3, initial_state=None,
                plan_open_loop=plan_open_loop, plan_remaining=plan_remaining,
                step_week=_constant_plant(0.5), **econ)

    def test_unknown_settlement_rejected(self):
        econ = _offtake_economics()
        econ["settlement"] = "handshake"
        plan_open_loop, plan_remaining = _flat_planner()
        with self.assertRaises(ValueError):
            run_closed_loop(
                mode="open_loop", n_weeks=3, initial_state=None,
                plan_open_loop=plan_open_loop, plan_remaining=plan_remaining,
                step_week=_constant_plant(0.5), **econ)


class ReliabilitySummaryTest(unittest.TestCase):
    """The constraint-satisfaction view reported alongside the margin."""

    def _results(self, per_season_gains):
        plan_open_loop, plan_remaining = _flat_planner()
        econ = _offtake_economics()
        return [
            run_closed_loop(
                mode="open_loop", n_weeks=3, initial_state=None,
                plan_open_loop=plan_open_loop, plan_remaining=plan_remaining,
                step_week=_constant_plant(gains), **econ)
            for gains in per_season_gains
        ]

    def test_event_and_season_probabilities_differ_when_misses_cluster(self):
        # season A misses every date; seasons B and C miss none
        summary = summarize_mode_reliability(
            self._results([[0.0, 0.0, 0.0], [0.5, 0.5, 0.5], [0.5, 0.5, 0.5]])
        )
        self.assertEqual(summary["n_delivery_events"], 9)
        self.assertAlmostEqual(summary["delivery_shortfall_probability"], 3 / 9)
        self.assertAlmostEqual(summary["season_shortfall_probability"], 1 / 3)

    def test_mean_absolute_deviation_tracks_the_distance_from_target(self):
        summary = summarize_mode_reliability(self._results([[0.6, 0.6, 0.6]]))
        # positions 0.6/1.2/1.8 vs targets 0.5/1.0/1.5 -> deviations 0.1/0.2/0.3
        self.assertAlmostEqual(
            summary["mean_absolute_delivery_deviation_kg_m2"], 0.2, places=9
        )

    def test_economics_summary_averages_each_stream(self):
        summary = summarize_mode_economics(self._results([[0.5, 0.5, 0.5], [0.0, 0.0, 0.0]]))
        self.assertAlmostEqual(summary["revenue"], (15.0 + 0.0) / 2)
        self.assertAlmostEqual(summary["penalty"], (0.0 + 10.0 * 0.95 * 3.0) / 2)

    def test_summaries_are_empty_without_a_schedule(self):
        plan_open_loop, plan_remaining = _flat_planner()
        legacy = run_closed_loop(
            mode="open_loop", n_weeks=2, initial_state=0,
            plan_open_loop=lambda: (WeekSetpoints(16.0, 40.0, 0.0),) * 2,
            plan_remaining=plan_remaining,
            step_week=_constant_plant(0.4), **_economics())
        self.assertEqual(summarize_mode_reliability([legacy]), {})
        self.assertEqual(legacy.per_delivery, ())


class ModeDivergenceDiagnosticTest(unittest.TestCase):
    """A study whose modes commit the same plan has measured its configuration, not its question."""

    def _result(self, lights):
        return run_closed_loop(
            mode="open_loop", n_weeks=len(lights), initial_state=None,
            plan_open_loop=lambda: tuple(WeekSetpoints(18.0, x, 0.0) for x in lights),
            plan_remaining=lambda w, b, d: WeekSetpoints(18.0, lights[w], 0.0),
            step_week=lambda s, sp, w: StepOutcome(None, 0.05, 1.0, 6.0),
            **_economics())

    def test_identical_plans_are_flagged(self):
        from greenflux.studies.runners import _mode_divergence

        same = self._result([40.0, 40.0])
        out = _mode_divergence({m: same for m in
                                ("open_loop", "stochastic_mpc", "deterministic_mpc")})
        self.assertTrue(out["all_modes_identical"])
        self.assertFalse(any(out["plans_differ"].values()))

    def test_differing_plans_are_not_flagged(self):
        from greenflux.studies.runners import _mode_divergence

        out = _mode_divergence({
            "open_loop": self._result([40.0, 40.0]),
            "stochastic_mpc": self._result([10.0, 90.0]),
            "deterministic_mpc": self._result([20.0, 80.0]),
        })
        self.assertFalse(out["all_modes_identical"])
        self.assertTrue(all(out["plans_differ"].values()))

    def test_it_separates_the_pair_that_matters(self):
        """stochastic vs deterministic can agree while both differ from open loop."""

        from greenflux.studies.runners import _mode_divergence

        shared = self._result([30.0, 30.0])
        out = _mode_divergence({
            "open_loop": self._result([40.0, 40.0]),
            "stochastic_mpc": shared,
            "deterministic_mpc": shared,
        })
        self.assertFalse(out["all_modes_identical"])
        self.assertFalse(out["plans_differ"]["stochastic_mpc__vs__deterministic_mpc"])
        self.assertTrue(out["plans_differ"]["stochastic_mpc__vs__open_loop"])


if __name__ == "__main__":
    unittest.main()


class SharedStepWeekStateTest(unittest.TestCase):
    """monte_carlo_modes reuses ONE step_week across the four modes.

    Any cumulative state a plant keeps must therefore reset at week 0, or every mode after the
    first inherits the previous mode's season.
    """

    def test_a_stateful_plant_sees_week_zero_at_each_mode(self):
        starts = []

        def make_step_week(path):
            def step_week(state, setpoints, week):
                starts.append(week)
                return StepOutcome(new_state=None, biomass_gain_kg_m2=0.5,
                                   gas_kwh_m2=0.0, degree_days=6.0)
            return step_week

        monte_carlo_modes(
            realized_paths=[object()],
            make_step_week=make_step_week,
            make_plan_remaining=lambda mode, p=None: (
                lambda w, b, d: WeekSetpoints(16.0, 0.0, 0.0),
                None,
            ),
            plan_open_loop=lambda: (WeekSetpoints(16.0, 0.0, 0.0),) * 2,
            economics_for_path=lambda path: _economics(),
            n_weeks=2, initial_state=None)

        # four modes x two weeks, and each mode must begin at week 0
        self.assertEqual(starts, [0, 1, 0, 1, 0, 1, 0, 1])
