import tempfile
import unittest
from pathlib import Path

from greenflux.systems.greenhouse_1 import (
    GREENHOUSE_1_COMPONENTS,
    MODELICA_VARIABLES,
    build_greenhouse_1_residual_graph,
    simulate_greenhouse_1_full,
    write_greenhouse_1_full_csv,
    write_greenhouse_1_full_report,
)


class Greenhouse1FullTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = simulate_greenhouse_1_full()

    def test_component_inventory_covers_main_modelica_subsystems(self):
        names = {component.name for component in GREENHOUSE_1_COMPONENTS}

        for expected in {"cover", "air", "canopy", "floor", "thScreen", "solar_model", "illu", "pipe_low", "pipe_up", "TYM", "CO2_air", "U_vents"}:
            self.assertIn(expected, names)

    def test_modelica_variable_map_contains_headline_outputs(self):
        for field in ("q_low_w_m2", "q_up_w_m2", "q_tot_w_m2", "e_th_tot_kwh_m2", "dm_harvest_mg_m2", "e_el_tot_kwh_m2"):
            self.assertIn(field, MODELICA_VARIABLES)

    def test_full_scenario_is_coherent(self):
        result = self.result
        final = result.final_record

        self.assertEqual(result.validation_issues, ())
        self.assertGreater(len(result.records), 8000)
        self.assertEqual(len(result.components), len(GREENHOUSE_1_COMPONENTS))
        self.assertAlmostEqual(final.q_tot_w_m2, final.q_low_w_m2 + final.q_up_w_m2)
        self.assertGreater(final.e_th_tot_kwh_m2, 80.0)
        self.assertLess(final.e_th_tot_kwh_m2, 180.0)
        self.assertGreater(final.e_el_tot_kwh_m2, 200.0)
        self.assertLess(final.e_el_tot_kwh_m2, 300.0)
        self.assertGreaterEqual(final.dm_harvest_mg_m2, 0.0)
        self.assertLessEqual(final.lai, 2.700001)

    def test_residual_graph_matches_full_scenario_trace(self):
        previous = self.result.records[100]
        record = self.result.records[101]
        graph = build_greenhouse_1_residual_graph(record, previous=previous, parameters=self.result.parameters)
        residuals = graph.residuals()

        self.assertIn("heating_energy.thermal_integral", residuals)
        self.assertIn("illu.electric_integral", residuals)
        self.assertIn("air_Top.co2", residuals)
        self.assertIn("state_derivatives.air_temperature_k", residuals)
        self.assertIn("connect.air.Q_cnv_AirCov.flow_balance", residuals)
        self.assertIn("connect.canopy.MV_CanAir.flow_balance", residuals)
        self.assertIn("connect.air.MC_AirCan.flow_balance", residuals)
        self.assertLess(graph.max_abs_residual(), 1.0e-8)
        self.assertEqual(graph.variable_names("state")[0], "air_temperature_k")
        self.assertIn("der.air_temperature_k", graph.variable_names("derivative"))

    def test_residual_graph_exposes_solver_metadata(self):
        previous = self.result.records[100]
        record = self.result.records[101]
        graph = build_greenhouse_1_residual_graph(record, previous=previous, parameters=self.result.parameters)
        jacobian = graph.finite_difference_jacobian(
            variable_names=("q_tot_w_m2", "q_low_w_m2", "q_up_w_m2", "e_th_tot_kwh_m2", "lighting_on"),
            step=1.0e-7,
        )

        self.assertEqual(jacobian.shape[1], 5)
        self.assertGreater(jacobian.shape[0], 100)
        self.assertIn((6, 0), jacobian.sparsity_pattern(tolerance=1.0e-9))
        self.assertIn((7, 3), jacobian.sparsity_pattern(tolerance=1.0e-9))
        self.assertEqual(graph.variable_vector("parameter").index("surface_m2"), 0)

    def test_output_writers(self):
        with tempfile.TemporaryDirectory() as directory:
            csv_path = write_greenhouse_1_full_csv(self.result, Path(directory) / "timeseries.csv")
            report_path = write_greenhouse_1_full_report(self.result, Path(directory) / "report.md")

            self.assertTrue(csv_path.exists())
            self.assertTrue(report_path.exists())
            self.assertIn("q_tot_w_m2", csv_path.read_text(encoding="utf-8").splitlines()[0])
            self.assertIn("Greenhouse_1 full Python scenario", report_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
