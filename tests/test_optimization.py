import importlib.util
import math
import unittest

from greenflux.analysis.optimization import (
    BoundedOptimizationOptions,
    BoundedParameter,
    OptunaOptimizationOptions,
    minimize_bounded_parameters,
    optimize_bounded_parameters_optuna,
)


class OptimizationTest(unittest.TestCase):
    def setUp(self):
        if importlib.util.find_spec("scipy") is None:
            self.skipTest("SciPy is not installed")

    def test_minimize_bounded_parameters_fits_quadratic(self):
        result = minimize_bounded_parameters(
            lambda values: (values["x"] - 2.0) ** 2 + 0.5 * (values["y"] + 1.0) ** 2,
            (
                BoundedParameter("x", initial_value=0.0, lower_bound=-5.0, upper_bound=5.0),
                BoundedParameter("y", initial_value=0.0, lower_bound=-5.0, upper_bound=5.0),
            ),
            options=BoundedOptimizationOptions(max_evaluations=80, tolerance=1.0e-6),
        )

        self.assertLess(result.score, 1.0e-8)
        self.assertAlmostEqual(result.parameters["x"], 2.0, places=3)
        self.assertAlmostEqual(result.parameters["y"], -1.0, places=3)
        self.assertGreater(result.evaluations, 0)
        self.assertEqual(result.backend, "scipy.optimize.minimize:Powell")

    def test_minimize_bounded_parameters_rejects_invalid_inputs(self):
        with self.assertRaises(ValueError):
            BoundedParameter("x", initial_value=3.0, lower_bound=0.0, upper_bound=2.0)

        with self.assertRaises(ValueError):
            minimize_bounded_parameters(lambda _values: 0.0, ())

        with self.assertRaises(ValueError):
            minimize_bounded_parameters(
                lambda _values: 0.0,
                (
                    BoundedParameter("x", initial_value=0.0, lower_bound=-1.0, upper_bound=1.0),
                    BoundedParameter("x", initial_value=0.0, lower_bound=-1.0, upper_bound=1.0),
                ),
            )


class OptunaOptimizationTest(unittest.TestCase):
    def setUp(self):
        if importlib.util.find_spec("optuna") is None:
            self.skipTest("Optuna is not installed")
        import optuna

        optuna.logging.set_verbosity(optuna.logging.WARNING)

    def test_optimize_bounded_parameters_optuna_runs_bounded_trials(self):
        result = optimize_bounded_parameters_optuna(
            lambda values: (values["x"] - 1.25) ** 2,
            (BoundedParameter("x", initial_value=0.0, lower_bound=-5.0, upper_bound=5.0),),
            options=OptunaOptimizationOptions(trials=12, sampler_seed=7),
        )

        self.assertEqual(result.evaluations, 12)
        self.assertGreaterEqual(result.parameters["x"], -5.0)
        self.assertLessEqual(result.parameters["x"], 5.0)
        self.assertTrue(math.isfinite(result.score))
        self.assertEqual(result.backend, "optuna:TPESampler")


if __name__ == "__main__":
    unittest.main()
