import unittest

from greenflux.analysis.economics import CropContract
from greenflux.analysis.receding_horizon import (
    StepOutcome,
    WeekSetpoints,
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


if __name__ == "__main__":
    unittest.main()
