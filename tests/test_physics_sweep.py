import math
import unittest

from greenflux.studies.mpc_physics_sweep import aggregate_physics_results


class AggregatePhysicsResultsTest(unittest.TestCase):
    def _per_path(self):
        return {
            0: {"open_loop": 1.0, "stochastic_mpc": 2.0, "deterministic_mpc": 1.5},
            1: {"open_loop": 3.0, "stochastic_mpc": 3.0, "deterministic_mpc": 4.0},
        }

    def test_means_worst_and_win_rate(self):
        out = aggregate_physics_results(self._per_path())
        self.assertEqual(out["n_paths"], 2)
        self.assertAlmostEqual(out["per_mode_mean"]["open_loop"], 2.0)
        self.assertAlmostEqual(out["per_mode_worst"]["stochastic_mpc"], 2.0)
        # stochastic >= deterministic on path 0 only -> 0.5
        self.assertAlmostEqual(out["stochastic_win_rate"], 0.5)

    def test_paired_means_and_standard_errors(self):
        out = aggregate_physics_results(self._per_path())
        # feedback diffs: 1.0, 0.0 -> mean 0.5, pstdev 0.5
        self.assertAlmostEqual(out["value_of_feedback_mean"], 0.5)
        self.assertAlmostEqual(out["value_of_feedback_se"], 0.5 / math.sqrt(2))
        # stochastic-vs-deterministic diffs: 0.5, -1.0 -> mean -0.25, pstdev 0.75
        self.assertAlmostEqual(out["value_of_stochastic_in_loop_mean"], -0.25)
        self.assertAlmostEqual(out["value_of_stochastic_in_loop_se"], 0.75 / math.sqrt(2))

    def test_empty_rejected(self):
        with self.assertRaises(ValueError):
            aggregate_physics_results({})

    def test_bare_margin_payload_carries_no_economics_or_reliability(self):
        out = aggregate_physics_results(self._per_path())
        self.assertNotIn("per_mode_economics", out)
        self.assertNotIn("per_mode_reliability", out)


def _season(margin, *, penalty=0.0, shortfalls=(), revenue=10.0):
    """One worker's flattened season, in the shape :func:`_picklable_outcome` emits."""

    return {
        "realized_margin": margin,
        "realized_biomass_kg_m2": 0.27,
        "revenue": revenue,
        "penalty": penalty,
        "gas_cost": 1.0,
        "electricity_cost": 2.0,
        "co2_cost": 0.5,
        "deliveries": [
            {"due_day": 7 * (i + 1), "target": 0.03 * (i + 1),
             "realized": 0.03 * (i + 1) - s, "shortfall_kg_m2": s}
            for i, s in enumerate(shortfalls)
        ],
    }


class AggregateRichPayloadTest(unittest.TestCase):
    """The off-take payload must yield the same margins PLUS the two extra views."""

    def _per_path(self):
        return {
            0: {
                "open_loop": _season(1.0, penalty=0.4, shortfalls=(0.0, 0.01)),
                "stochastic_mpc": _season(2.0, penalty=0.0, shortfalls=(0.0, 0.0)),
                "deterministic_mpc": _season(1.5, penalty=0.2, shortfalls=(0.0, 0.02)),
            },
            1: {
                "open_loop": _season(3.0, penalty=0.0, shortfalls=(0.0, 0.0)),
                "stochastic_mpc": _season(3.0, penalty=0.2, shortfalls=(0.02, 0.0)),
                "deterministic_mpc": _season(4.0, penalty=0.4, shortfalls=(0.01, 0.01)),
            },
        }

    def test_margin_statistics_match_the_bare_payload(self):
        rich = aggregate_physics_results(self._per_path())
        bare = aggregate_physics_results(
            {
                0: {"open_loop": 1.0, "stochastic_mpc": 2.0, "deterministic_mpc": 1.5},
                1: {"open_loop": 3.0, "stochastic_mpc": 3.0, "deterministic_mpc": 4.0},
            }
        )
        for key in ("per_mode_mean", "per_mode_worst", "value_of_feedback_mean",
                    "value_of_stochastic_in_loop_mean", "stochastic_win_rate"):
            self.assertEqual(rich[key], bare[key], msg=key)

    def test_cost_streams_are_averaged_per_mode(self):
        out = aggregate_physics_results(self._per_path())
        economics = out["per_mode_economics"]["deterministic_mpc"]
        self.assertAlmostEqual(economics["penalty"], (0.2 + 0.4) / 2)
        self.assertAlmostEqual(economics["electricity_cost"], 2.0)
        self.assertAlmostEqual(economics["resource_cost"], 1.0 + 2.0 + 0.5)

    def test_shortfall_probability_is_over_delivery_events(self):
        out = aggregate_physics_results(self._per_path())
        reliability = out["per_mode_reliability"]
        # deterministic misses 3 of its 4 delivery events; stochastic misses 1 of 4
        self.assertAlmostEqual(
            reliability["deterministic_mpc"]["delivery_shortfall_probability"], 3 / 4
        )
        self.assertAlmostEqual(
            reliability["stochastic_mpc"]["delivery_shortfall_probability"], 1 / 4
        )
        self.assertAlmostEqual(out["shortfall_probability_gain"], 3 / 4 - 1 / 4)

    def test_season_probability_differs_from_event_probability(self):
        out = aggregate_physics_results(self._per_path())
        stochastic = out["per_mode_reliability"]["stochastic_mpc"]
        # one of two seasons has any miss at all, but only one of four events misses
        self.assertAlmostEqual(stochastic["season_shortfall_probability"], 1 / 2)
        self.assertAlmostEqual(stochastic["delivery_shortfall_probability"], 1 / 4)


class PicklableOutcomeContractTest(unittest.TestCase):
    """What the worker emits must be exactly what the aggregator consumes.

    These two live on opposite sides of a process boundary, so nothing but a test pins them
    together — a mismatch would only surface at the end of an hour-long parallel sweep.
    """

    def _run_one_season(self, gain):
        from greenflux.analysis.economics import offtake_schedule
        from greenflux.analysis.receding_horizon import (
            StepOutcome,
            WeekSetpoints,
            run_closed_loop,
        )

        def step_week(state, setpoints, week):
            return StepOutcome(new_state=None, biomass_gain_kg_m2=gain, gas_kwh_m2=1.0,
                               degree_days=6.0)

        return run_closed_loop(
            mode="open_loop", n_weeks=3, initial_state=None,
            plan_open_loop=lambda: (WeekSetpoints(18.0, 60.0, 0.0),) * 3,
            plan_remaining=lambda w, b, d: WeekSetpoints(18.0, 60.0, 0.0),
            step_week=step_week,
            contracts=offtake_schedule(
                due_periods=[7, 14, 21], quantity_kg_m2=0.03, price_per_kg=95.0,
                shortfall_penalty_per_kg=95.0, surplus_penalty_per_kg=19.0,
                tolerance_fraction=0.05),
            settlement="cumulative_offtake",
            spot_price_per_kg=95.0, gas_price_per_kwh=0.06,
            electricity_price_per_kwh=0.05, light_kwh_per_w=0.024,
            co2_price_per_kg=0.08, co2_kg_per_ppm=1e-4, week_days=7.0,
        )

    def test_a_real_season_round_trips_through_the_aggregator(self):
        from greenflux.studies.mpc_physics_sweep import _picklable_outcome

        per_path = {
            0: {
                "open_loop": _picklable_outcome(self._run_one_season(0.02)),
                "stochastic_mpc": _picklable_outcome(self._run_one_season(0.03)),
                "deterministic_mpc": _picklable_outcome(self._run_one_season(0.025)),
            }
        }
        out = aggregate_physics_results(per_path)
        self.assertEqual(out["n_paths"], 1)
        self.assertIn("per_mode_economics", out)
        self.assertIn("per_mode_reliability", out)
        # 0.02/week never reaches the 0.03/week target -> every date short
        self.assertAlmostEqual(
            out["per_mode_reliability"]["open_loop"]["delivery_shortfall_probability"], 1.0
        )
        # 0.03/week tracks the target exactly -> no date short
        self.assertAlmostEqual(
            out["per_mode_reliability"]["stochastic_mpc"]["delivery_shortfall_probability"], 0.0
        )

    def test_the_payload_is_plain_picklable_data(self):
        import pickle

        from greenflux.studies.mpc_physics_sweep import _picklable_outcome

        payload = _picklable_outcome(self._run_one_season(0.03))
        self.assertEqual(pickle.loads(pickle.dumps(payload)), payload)


if __name__ == "__main__":
    unittest.main()
