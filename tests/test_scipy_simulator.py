import importlib.util
import math
import unittest

import numpy as np

from greenflux.graph import Component, EquationGraph, Residual, Variable
from greenflux.simulators import ScipyIVPOptions, simulate_ivp
from greenflux.simulators.scipy import ScipyResidualOptions, solve_residual_graph


class ScipySimulatorTest(unittest.TestCase):
    def setUp(self):
        if importlib.util.find_spec("scipy") is None:
            self.skipTest("SciPy is not installed")

    def test_simulate_ivp_integrates_exponential_decay(self):
        result = simulate_ivp(
            lambda _time_s, state: [-state[0]],
            initial_state=[1.0],
            start_s=0.0,
            stop_s=1.0,
            t_eval_s=[0.0, 0.5, 1.0],
            options=ScipyIVPOptions(relative_tolerance=1e-8, absolute_tolerance=1e-10),
        )

        self.assertTrue(result.success, result.message)
        self.assertEqual(result.time_s, (0.0, 0.5, 1.0))
        self.assertAlmostEqual(float(result.final_state[0]), math.exp(-1.0), places=7)
        self.assertGreater(result.evaluation_count, 0)
        self.assertEqual(result.status, 0)

    def test_simulate_ivp_rejects_invalid_time_vectors(self):
        with self.assertRaises(ValueError):
            simulate_ivp(
                lambda _time_s, state: state,
                initial_state=[1.0],
                start_s=1.0,
                stop_s=0.0,
            )

        with self.assertRaises(ValueError):
            simulate_ivp(
                lambda _time_s, state: state,
                initial_state=[1.0],
                start_s=0.0,
                stop_s=1.0,
                t_eval_s=[0.0, 1.1],
            )

        with self.assertRaises(ValueError):
            simulate_ivp(
                lambda _time_s, state: state,
                initial_state=[1.0],
                start_s=0.0,
                stop_s=1.0,
                t_eval_s=[1.0, 0.0],
            )

        with self.assertRaises(ValueError):
            simulate_ivp(
                lambda _time_s, state: state,
                initial_state=[1.0],
                start_s=0.0,
                stop_s=1.0,
                t_eval_s=[0.5, 0.5],
            )

    def test_simulate_ivp_rejects_invalid_solver_options(self):
        with self.assertRaises(ValueError):
            ScipyIVPOptions(method="Euler")
        with self.assertRaises(ValueError):
            ScipyIVPOptions(relative_tolerance=0.0)
        with self.assertRaises(ValueError):
            ScipyIVPOptions(max_step_s=0.0)

    def test_scipy_ivp_options_accepts_scalar_atol(self):
        options = ScipyIVPOptions(absolute_tolerance=1e-9)
        self.assertEqual(options.absolute_tolerance, 1e-9)

    def test_scipy_ivp_options_rejects_nonpositive_atol_element(self):
        with self.assertRaises(ValueError):
            ScipyIVPOptions(absolute_tolerance=np.array([1e-3, 0.0]))
        with self.assertRaises(ValueError):
            ScipyIVPOptions(absolute_tolerance=np.array([1e-3, np.inf]))
        with self.assertRaises(ValueError):
            ScipyIVPOptions(absolute_tolerance=np.array([1e-3, np.nan]))

    def test_simulate_ivp_accepts_per_state_atol_vector(self):
        atol = np.array([1e-9, 1e-10])
        result = simulate_ivp(
            lambda _time_s, state: [-state[0], -state[1]],
            initial_state=[1.0, 2.0],
            start_s=0.0,
            stop_s=1.0,
            t_eval_s=[0.0, 1.0],
            options=ScipyIVPOptions(relative_tolerance=1e-8, absolute_tolerance=atol),
        )

        self.assertTrue(result.success, result.message)
        # The array atol is forwarded to solve_ivp unchanged (same object).
        self.assertEqual(result.time_s, (0.0, 1.0))
        self.assertAlmostEqual(float(result.final_state[0]), math.exp(-1.0), places=6)
        self.assertAlmostEqual(float(result.final_state[1]), 2.0 * math.exp(-1.0), places=6)

    def test_simulate_ivp_rejects_atol_length_mismatch(self):
        with self.assertRaises(ValueError):
            simulate_ivp(
                lambda _time_s, state: [-state[0], -state[1]],
                initial_state=[1.0, 2.0],
                start_s=0.0,
                stop_s=1.0,
                options=ScipyIVPOptions(absolute_tolerance=np.array([1e-9, 1e-9, 1e-9])),
            )

    def test_simulate_ivp_scalar_atol_back_compat(self):
        result = simulate_ivp(
            lambda _time_s, state: [-state[0]],
            initial_state=[1.0],
            start_s=0.0,
            stop_s=1.0,
            t_eval_s=[0.0, 1.0],
            options=ScipyIVPOptions(absolute_tolerance=1e-9),
        )

        self.assertTrue(result.success, result.message)
        self.assertAlmostEqual(float(result.final_state[0]), math.exp(-1.0), places=6)

    def test_simulate_ivp_checks_initial_state_and_derivative_shape(self):
        with self.assertRaises(ValueError):
            simulate_ivp(
                lambda _time_s, state: state,
                initial_state=[float("nan")],
                start_s=0.0,
                stop_s=1.0,
            )

        with self.assertRaises(ValueError):
            simulate_ivp(
                lambda _time_s, _state: [0.0, 1.0],
                initial_state=[1.0],
                start_s=0.0,
                stop_s=1.0,
            )

        with self.assertRaises(ValueError):
            simulate_ivp(
                lambda _time_s, _state: [float("inf")],
                initial_state=[1.0],
                start_s=0.0,
                stop_s=1.0,
            )

    def test_solve_residual_graph_closes_nonlinear_equation(self):
        graph = EquationGraph(
            variables=(Variable("x", 1.0),),
            components=(Component("equation", (Residual("root", lambda values: values["x"] * values["x"] - 4.0),)),),
        )

        result = solve_residual_graph(
            graph,
            variable_names=("x",),
            options=ScipyResidualOptions(tolerance=1.0e-12),
        )

        self.assertTrue(result.success, result.message)
        self.assertAlmostEqual(result.values_dict()["x"], 2.0, places=7)
        self.assertLess(result.max_abs_residual, 1.0e-8)
        self.assertEqual(result.residual_names, ("equation.root",))

    def test_solve_residual_graph_rejects_invalid_inputs(self):
        graph = EquationGraph(
            variables=(Variable("x", 1.0),),
            components=(Component("equation", (Residual("root", lambda values: values["x"] - 1.0),)),),
        )

        with self.assertRaises(ValueError):
            solve_residual_graph(graph, variable_names=())

        with self.assertRaises(KeyError):
            solve_residual_graph(graph, variable_names=("missing",))

        with self.assertRaises(ValueError):
            solve_residual_graph(graph, variable_names=("x",), initial_values=(1.0, 2.0))


if __name__ == "__main__":
    unittest.main()
