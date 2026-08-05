import unittest
from dataclasses import replace

from greenflux.analysis.economics import CropContract, offtake_schedule
from greenflux.analysis.receding_horizon import (
    MonteCarloResult,
    StepOutcome,
    WeekSetpoints,
    monte_carlo_modes,
    run_closed_loop,
    summarize_mode_economics,
    summarize_mode_reliability,
)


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

        def make_plan_remaining(stochastic, path=None):
            light = 50.0 if stochastic else 30.0
            return lambda week, b, dd: WeekSetpoints(16.0, light, 0.0)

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
    """monte_carlo_modes reuses ONE step_week across the three modes.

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
            make_plan_remaining=lambda s, p=None: (lambda w, b, d: WeekSetpoints(16.0, 0.0, 0.0)),
            plan_open_loop=lambda: (WeekSetpoints(16.0, 0.0, 0.0),) * 2,
            economics_for_path=lambda path: _economics(),
            n_weeks=2, initial_state=None)

        # three modes x two weeks, and each mode must begin at week 0
        self.assertEqual(starts, [0, 1, 0, 1, 0, 1])
