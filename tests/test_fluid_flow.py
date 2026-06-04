import unittest

from greenflux.equations.fluid_flow import (
    Flow1DParameters,
    Flow1DState,
    FluidCellParameters,
    FluidCellState,
    HeatingPipeParameters,
    sink_p,
    source_mdot,
    heating_pipe_geometry,
    pressure_drop,
    pump_mdot,
    step_flow_1d,
    step_fluid_cell,
)
from greenflux.equations.functions import PressureDrop


class FluidFlowTest(unittest.TestCase):
    def test_user_defined_pressure_drop_is_linear_both_ways(self):
        by_flow = pressure_drop(mass_flow_kg_s=0.05, mass_flow_max_kg_s=0.1, pressure_drop_max_pa=200_000)
        by_drop = pressure_drop(pressure_drop_pa=100_000, mass_flow_max_kg_s=0.1, pressure_drop_max_pa=200_000)

        self.assertAlmostEqual(by_flow.pressure_drop_pa, 100_000.0)
        self.assertAlmostEqual(by_drop.mass_flow_kg_s, 0.05)

    def test_pressure_drop_correlations_are_positive(self):
        hp = pressure_drop(mass_flow_kg_s=0.2, pressure_drop_type=PressureDrop.ORC_NEXT_HP)
        lp = pressure_drop(mass_flow_kg_s=0.2, pressure_drop_type=PressureDrop.ORC_NEXT_LP)

        self.assertGreater(hp.pressure_drop_pa, 0.0)
        self.assertGreater(lp.pressure_drop_pa, 0.0)
        self.assertNotEqual(hp.pressure_drop_pa, lp.pressure_drop_pa)

    def test_pump_power_and_optional_enthalpy_rise(self):
        no_rise = pump_mdot(
            inlet_pressure_pa=100_000.0,
            outlet_pressure_pa=200_000.0,
            inlet_specific_enthalpy_j_kg=1000.0,
            mass_flow_kg_s=2.0,
            efficiency=0.5,
            neglect_delta_h=True,
        )
        rise = pump_mdot(
            inlet_pressure_pa=100_000.0,
            outlet_pressure_pa=200_000.0,
            inlet_specific_enthalpy_j_kg=1000.0,
            mass_flow_kg_s=2.0,
            efficiency=0.5,
            neglect_delta_h=False,
        )

        self.assertAlmostEqual(no_rise.power_w, 400.0)
        self.assertAlmostEqual(no_rise.outlet_specific_enthalpy_j_kg, 1000.0)
        self.assertAlmostEqual(rise.outlet_specific_enthalpy_j_kg, 1200.0)

    def test_fluid_cell_heats_towards_wall(self):
        params = FluidCellParameters(volume_m3=0.1, area_m2=2.0, heat_transfer_w_m2_k=100.0)
        result = step_fluid_cell(
            FluidCellState(temperature_k=300.0),
            params,
            dt_s=60.0,
            inlet_temperature_k=300.0,
            wall_temperature_k=320.0,
            mass_flow_kg_s=0.0,
        )

        self.assertGreater(result.state.temperature_k, 300.0)
        self.assertGreater(result.heat_flow_w, 0.0)

    def test_flow_1d_advects_heat_downstream(self):
        params = Flow1DParameters(cell_count=3, total_volume_m3=0.3, total_area_m2=3.0, heat_transfer_w_m2_k=0.0)
        state = Flow1DState((300.0, 300.0, 300.0))

        result = step_flow_1d(
            state,
            params,
            dt_s=60.0,
            inlet_temperature_k=330.0,
            wall_temperatures_k=(300.0, 300.0, 300.0),
            mass_flow_kg_s=0.2,
        )

        self.assertGreater(result.state.cell_temperatures_k[0], state.cell_temperatures_k[0])
        self.assertGreaterEqual(result.state.cell_temperatures_k[0], result.state.cell_temperatures_k[-1])

    def test_heating_pipe_geometry_matches_modelica_formula(self):
        params = HeatingPipeParameters(
            pipe_diameter_m=0.05,
            pipe_length_m=100.0,
            floor_area_m2=1000.0,
            parallel_loops=2,
            free_pipe=True,
        )

        area_floor, view_factor = heating_pipe_geometry(params)

        self.assertAlmostEqual(area_floor, 2 * 3.141592653589793 * 0.05 * 100.0 / 1000.0)
        self.assertAlmostEqual(view_factor, 0.5 * area_floor)

    def test_source_mdot_and_sink_p_match_modelica_boundary_signs(self):
        source = source_mdot(mass_flow_kg_s=0.528, temperature_k=363.15)
        sink = sink_p(pressure_pa=1_000_000.0, specific_enthalpy_j_kg=50_000.0)

        self.assertAlmostEqual(source.port_mass_flow_kg_s, -0.528)
        self.assertGreater(source.outflow_specific_enthalpy_j_kg, 0.0)
        self.assertEqual(sink.port_pressure_pa, 1_000_000.0)
        self.assertEqual(sink.outflow_specific_enthalpy_j_kg, 50_000.0)


if __name__ == "__main__":
    unittest.main()
