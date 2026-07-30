import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from greenflux.constants import KELVIN_OFFSET_C
from greenflux.systems.greenhouse_1 import (
    GREENHOUSE_1_COMPONENTS,
    MODELICA_VARIABLES,
    Greenhouse1Parameters,
    build_greenhouse_1_residual_graph,
    envelope_heat_loss_w_m2,
    simulate_greenhouse_1_full,
    ventilation_air_exchange_per_hour,
    ventilation_heat_loss_w_m2,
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
        # Re-pinned from (80, 180) when air.T became a real integrated state.
        # The old band described a model whose heating was back-solved from
        # "whatever storage reaches the setpoint" with ventilation and
        # infiltration contributing no loss at all, so it under-counted demand.
        # With a signed envelope term and a real air-exchange loss the annual
        # heat use is ~370 kWh/m2, which is the right order for a Dutch tomato
        # greenhouse (~35-45 m3 gas/m2/yr). The band is wide because this
        # module has never been validated against measured data.
        self.assertGreater(final.e_th_tot_kwh_m2, 250.0)
        self.assertLess(final.e_th_tot_kwh_m2, 500.0)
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

    def test_air_temperature_is_an_integrated_state_not_the_setpoint(self):
        # Regression guard for the algebraic tautology this module used to carry:
        # the heat demand was back-solved from "storage needed to reach the
        # setpoint", so ``air.T`` was the identity map onto the setpoint and
        # max|T_air - T_setpoint| was exactly 0.0 over the whole year.
        deviations = [
            abs(record.air_temperature_k - (record.air_setpoint_c + KELVIN_OFFSET_C))
            for record in self.result.records
        ]

        self.assertGreater(max(deviations), 0.5)
        self.assertGreater(sum(deviations) / len(deviations), 0.0)

    def test_capacity_limited_heating_lets_the_air_fall_below_the_setpoint(self):
        starved = simulate_greenhouse_1_full(
            parameters=replace(Greenhouse1Parameters(), heating_capacity_w_m2=5.0)
        )

        shortfalls = [
            (record.air_setpoint_c + KELVIN_OFFSET_C) - record.air_temperature_k
            for record in starved.records
        ]
        self.assertGreater(max(shortfalls), 5.0)
        for record in starved.records:
            self.assertLessEqual(record.q_tot_w_m2, 5.0 + 1.0e-9)
        self.assertGreater(sum(record.q_heating_clipping_w_m2 for record in starved.records), 0.0)

    def test_heating_capacity_raises_delivered_heat_and_indoor_temperature(self):
        starved = simulate_greenhouse_1_full(
            parameters=replace(Greenhouse1Parameters(), heating_capacity_w_m2=5.0)
        )

        def _mean_winter_temperature(result):
            winter = [r.air_temperature_k for r in result.records if r.t_out_c < 5.0]
            return sum(winter) / len(winter)

        self.assertGreater(_mean_winter_temperature(self.result), _mean_winter_temperature(starved))
        self.assertGreater(self.result.final_record.e_th_tot_kwh_m2, starved.final_record.e_th_tot_kwh_m2)

    def test_envelope_exchange_is_signed_so_warm_outside_air_heats_the_greenhouse(self):
        common = {
            "cover_u_w_m2_k": 5.5,
            "screen_closure": 0.0,
            "screen_heat_loss_reduction": 0.35,
        }
        loss = envelope_heat_loss_w_m2(air_temperature_k=293.15, outside_temperature_k=283.15, **common)
        gain = envelope_heat_loss_w_m2(air_temperature_k=293.15, outside_temperature_k=303.15, **common)

        self.assertAlmostEqual(loss, 55.0)
        self.assertAlmostEqual(gain, -55.0)
        # A closed screen must reduce the magnitude of the exchange, not its sign.
        screened = envelope_heat_loss_w_m2(
            air_temperature_k=293.15,
            outside_temperature_k=303.15,
            cover_u_w_m2_k=5.5,
            screen_closure=1.0,
            screen_heat_loss_reduction=0.35,
        )
        self.assertAlmostEqual(screened, -55.0 * 0.65)

    def test_ventilation_exchange_is_signed_and_scales_with_vent_opening(self):
        closed = ventilation_air_exchange_per_hour(
            vent_opening=0.0, leakage_air_exchange_per_hour=0.75, vent_air_exchange_per_hour=40.0
        )
        open_ = ventilation_air_exchange_per_hour(
            vent_opening=1.0, leakage_air_exchange_per_hour=0.75, vent_air_exchange_per_hour=40.0
        )
        self.assertAlmostEqual(closed, 0.75)
        self.assertAlmostEqual(open_, 40.0)

        warm_outside = ventilation_heat_loss_w_m2(
            air_exchange_per_hour=10.0,
            height_m=4.0,
            density_kg_m3=1.2,
            specific_heat_j_kg_k=1000.0,
            air_temperature_k=293.15,
            outside_temperature_k=303.15,
        )
        self.assertLess(warm_outside, 0.0)

    def test_thermal_integral_matches_the_recorded_delivered_heat(self):
        integrated = sum(record.q_tot_w_m2 * record.dt_s for record in self.result.records) / 3.6e6

        self.assertAlmostEqual(integrated, self.result.final_record.e_th_tot_kwh_m2, places=6)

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
