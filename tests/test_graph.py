import unittest

from greenflux.graph import (
    Component,
    Connection,
    EquationGraph,
    JacobianMatrix,
    PortConnection,
    Residual,
    ResidualVector,
    Variable,
    VariableVector,
    connection_residuals,
)


class EquationGraphTest(unittest.TestCase):
    def test_component_residuals_evaluate_from_variables(self):
        graph = EquationGraph(
            variables=(Variable("a.T", 300.0), Variable("b.T", 290.0), Variable("Q", 100.0)),
            components=(
                Component(
                    "conductor",
                    (
                        Residual("heat_balance", lambda values: values["Q"] - 10.0 * (values["a.T"] - values["b.T"])),
                    ),
                ),
            ),
        )

        self.assertEqual(graph.residuals(), {"conductor.heat_balance": 0.0})
        self.assertEqual(graph.variable_names("algebraic"), ("a.T", "b.T", "Q"))
        self.assertEqual(graph.variable_vector().as_dict()["a.T"], 300.0)
        self.assertEqual(graph.residual_vector().names, ("conductor.heat_balance",))
        self.assertEqual(graph.max_abs_residual(), 0.0)

    def test_graph_evaluates_residuals_for_updated_variable_vector(self):
        graph = EquationGraph(
            variables=(Variable("x", 1.0), Variable("y", 2.0)),
            components=(Component("sum", (Residual("balance", lambda values: values["x"] + 2.0 * values["y"] - 5.0),)),),
        )

        residual = graph.evaluate_residual_vector((3.0,), variable_names=("x",))

        self.assertEqual(residual.as_dict(), {"sum.balance": 2.0})
        self.assertEqual(graph.values()["x"], 1.0)

        with self.assertRaises(ValueError):
            graph.with_values((1.0, 2.0, 3.0), variable_names=("x", "y"))

    def test_finite_difference_jacobian_and_sparsity(self):
        graph = EquationGraph(
            variables=(Variable("x", 3.0), Variable("y", -2.0), Variable("unused", 10.0)),
            components=(
                Component(
                    "system",
                    (
                        Residual("linear", lambda values: values["x"] + 2.0 * values["y"] - 1.0),
                        Residual("quadratic", lambda values: values["x"] * values["x"] - 9.0),
                    ),
                ),
            ),
        )

        jacobian = graph.finite_difference_jacobian(("x", "y", "unused"), step=1.0e-7)

        self.assertEqual(jacobian.shape, (2, 3))
        self.assertAlmostEqual(jacobian.values[0][0], 1.0, places=6)
        self.assertAlmostEqual(jacobian.values[0][1], 2.0, places=6)
        self.assertAlmostEqual(jacobian.values[1][0], 6.0, places=5)
        self.assertEqual(jacobian.sparsity_pattern(tolerance=1.0e-8), ((0, 0), (0, 1), (1, 0)))

    def test_vector_and_jacobian_validate_shapes(self):
        vector = VariableVector(names=("x",), values=(1.0,), kinds=("state",))
        self.assertEqual(vector.index("x"), 0)

        with self.assertRaises(ValueError):
            VariableVector(names=("x",), values=(1.0, 2.0), kinds=("state",))

        with self.assertRaises(ValueError):
            JacobianMatrix(residual_names=("r",), variable_names=("x", "y"), values=((1.0,),))

        with self.assertRaises(ValueError):
            JacobianMatrix(residual_names=("r",), variable_names=("x",), values=((1.0,),)).sparsity_pattern(tolerance=-1.0)

    def test_residual_vector_validates_shape_and_norm(self):
        vector = ResidualVector(names=("mass", "energy"), values=(0.1, -2.5))

        self.assertEqual(vector.as_dict(), {"mass": 0.1, "energy": -2.5})
        self.assertEqual(vector.max_abs(), 2.5)

        with self.assertRaises(ValueError):
            ResidualVector(names=("mass",), values=(0.0, 1.0))

    def test_connection_residuals_match_modelica_connection_rules(self):
        residuals = connection_residuals(
            potentials={"a": 300.0, "b": 300.0, "c": 299.0},
            flows={"a": 2.0, "b": -1.0, "c": -1.0},
            connection=Connection("heat", ("a", "b", "c")),
        )

        self.assertEqual(residuals["heat.b.potential"], 0.0)
        self.assertEqual(residuals["heat.c.potential"], -1.0)
        self.assertEqual(residuals["heat.flow_balance"], 0.0)

    def test_port_connection_builds_component_residuals(self):
        connection = PortConnection("connect.air.cover", ("air.T", "cover_component.air.T"), ("air.Q", "cover_component.air.Q"))
        graph = EquationGraph(
            variables=(
                Variable("air.T", 300.0),
                Variable("cover_component.air.T", 300.0),
                Variable("air.Q", 15.0),
                Variable("cover_component.air.Q", -15.0),
            ),
            components=(connection.as_component(),),
        )

        self.assertEqual(graph.residuals(), {"connect.air.cover.p1.potential": 0.0, "connect.air.cover.flow_balance": 0.0})

        with self.assertRaises(ValueError):
            PortConnection("bad", (), ())

        with self.assertRaises(ValueError):
            PortConnection("bad", ("a.T",), ("a.Q", "b.Q"))


if __name__ == "__main__":
    unittest.main()
