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


if __name__ == "__main__":
    unittest.main()
