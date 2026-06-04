import unittest

from greenflux.graph import Component, EquationGraph, Variable
from greenflux.graph_builders import TwoPortFlowSpec, assemble_two_port_flow


class GraphBuildersTest(unittest.TestCase):
    def test_assemble_two_port_flow_builds_signed_port_variables(self):
        spec = TwoPortFlowSpec(
            component_name="Q_air_cover",
            flow_variable="q_air_cover_w_m2",
            source_potential_variable="air.T",
            sink_potential_variable="cover.T",
            source_node="air",
            sink_node="cover",
            potential_suffix="T",
            flow_suffix="Q_flow",
            flow_scale=10.0,
        )
        assembly = assemble_two_port_flow(
            spec,
            values={"q_air_cover_w_m2": 4.0, "air.T": 300.0, "cover.T": 295.0},
        )
        graph = EquationGraph(
            variables=(
                Variable("q_air_cover_w_m2", 4.0),
                Variable("air.T", 300.0),
                Variable("cover.T", 295.0),
                *assembly.variables,
            ),
            components=(Component("port_flow_identities", assembly.residuals), *(connection.as_component() for connection in assembly.connections)),
        )

        values = graph.values()
        residuals = graph.residuals()

        self.assertEqual(values["air.port.Q_air_cover.Q_flow"], 40.0)
        self.assertEqual(values["Q_air_cover.air.Q_flow"], -40.0)
        self.assertEqual(values["cover.port.Q_air_cover.Q_flow"], -40.0)
        self.assertEqual(values["Q_air_cover.cover.Q_flow"], 40.0)
        self.assertEqual(residuals["port_flow_identities.Q_air_cover.component_balance"], 0.0)
        self.assertEqual(residuals["connect.air.Q_air_cover.p1.potential"], 0.0)
        self.assertEqual(residuals["connect.cover.Q_air_cover.flow_balance"], 0.0)

    def test_assemble_two_port_flow_rejects_missing_values(self):
        spec = TwoPortFlowSpec(
            component_name="Q",
            flow_variable="q",
            source_potential_variable="a.T",
            sink_potential_variable="b.T",
            source_node="a",
            sink_node="b",
            potential_suffix="T",
            flow_suffix="Q_flow",
        )

        with self.assertRaises(KeyError):
            assemble_two_port_flow(spec, values={"q": 1.0, "a.T": 300.0})


if __name__ == "__main__":
    unittest.main()
