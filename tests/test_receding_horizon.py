import unittest

from greenflux.analysis.economics import CropContract
from greenflux.analysis.receding_horizon import (
    MonteCarloResult,
    StepOutcome,
    WeekSetpoints,
    monte_carlo_modes,
    run_closed_loop,
)


def _economics():
    return dict(
        contract=CropContract(quantity_kg_m2=1.0, due_period=2, price_per_kg=10.0,
                              shortfall_penalty_per_kg=20.0),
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

        econ = dict(contract=CropContract(quantity_kg_m2=1.0, due_period=2, price_per_kg=10.0,
                                          shortfall_penalty_per_kg=20.0),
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


if __name__ == "__main__":
    unittest.main()
