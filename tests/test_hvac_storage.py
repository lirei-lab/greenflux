import unittest

from greenflux.fluid.finite_volume import (
    Cell1DimInc2PortsParameters,
    Cell1DimInc2PortsState,
    Flow1DimIncParameters,
    Flow1DimIncState,
    step_cell_1dim_inc_2ports,
    step_flow_1dim_inc,
)
from greenflux.fluid.walls import (
    MetalWallParameters,
    MetalWallState,
    step_metal_wall,
)


class HVACStorageTest(unittest.TestCase):
    def test_metal_wall_energy_balance_uses_both_ports(self):
        params = MetalWallParameters(
            cell_count=2,
            external_area_m2=4.0,
            internal_area_m2=2.0,
            wall_mass_kg=10.0,
            specific_heat_j_kg_k=1000.0,
        )
        state = MetalWallState((300.0, 310.0))

        result = step_metal_wall(
            state,
            params,
            dt_s=10.0,
            internal_heat_flux_w_m2=(200.0, 200.0),
            external_heat_flux_w_m2=(-50.0, -50.0),
        )

        self.assertAlmostEqual(result.internal_heat_flow_w, 400.0)
        self.assertAlmostEqual(result.external_heat_flow_w, -200.0)
        self.assertAlmostEqual(result.net_heat_flow_w, 200.0)
        self.assertEqual(result.state.temperatures_k, (300.2, 310.2))
        stored_rate = params.heat_capacity_per_cell_j_k * sum(result.temperature_rates_k_s)
        self.assertAlmostEqual(stored_rate, result.net_heat_flow_w)

    def test_cell_1dim_inc_2ports_energy_balance_includes_hx_and_direct_heat(self):
        params = Cell1DimInc2PortsParameters(
            volume_m3=0.01,
            lateral_area_m2=2.0,
            nominal_mass_flow_kg_s=1.0,
            heat_transfer_w_m2_k=10.0,
            hx_heat_transfer_w_m2_k=5.0,
            hx_area_m2=1.0,
            density_kg_m3=1000.0,
            specific_heat_j_kg_k=100.0,
        )

        result = step_cell_1dim_inc_2ports(
            Cell1DimInc2PortsState(300.0),
            params,
            dt_s=2.0,
            inlet_temperature_k=300.0,
            wall_temperature_k=310.0,
            mass_flow_kg_s=0.0,
            hx_temperature_k=290.0,
            direct_heat_flow_w=25.0,
        )

        self.assertAlmostEqual(result.wall_heat_flow_w, 200.0)
        self.assertAlmostEqual(result.hx_heat_flow_w, -50.0)
        self.assertAlmostEqual(result.direct_heat_flow_w, 25.0)
        self.assertAlmostEqual(result.energy_rate_w, 175.0)
        self.assertAlmostEqual(result.state.temperature_k, 300.35)

    def test_flow_1dim_inc_series_nodes_and_total_energy_balance(self):
        params = Flow1DimIncParameters(
            cell_count=2,
            total_volume_m3=2.0,
            total_area_m2=2.0,
            nominal_mass_flow_kg_s=1.0,
            heat_transfer_w_m2_k=5.0,
            density_kg_m3=1.0,
            specific_heat_j_kg_k=10.0,
        )
        state = Flow1DimIncState((300.0, 310.0))

        result = step_flow_1dim_inc(
            state,
            params,
            dt_s=0.1,
            inlet_temperature_k=290.0,
            wall_temperatures_k=(300.0, 330.0),
            mass_flow_kg_s=1.0,
        )

        self.assertEqual(result.node_temperatures_k, (290.0, 300.0, 310.0))
        self.assertAlmostEqual(result.outlet_temperature_k, 310.0)
        self.assertAlmostEqual(result.advective_heat_flow_w, -200.0)
        self.assertAlmostEqual(result.wall_heat_flow_w, 100.0)
        self.assertAlmostEqual(result.energy_rate_w, -100.0)
        stored_rate = sum(
            params.heat_capacity_per_cell_j_k * (new - old) / 0.1
            for old, new in zip(state.cell_temperatures_k, result.state.cell_temperatures_k)
        )
        self.assertAlmostEqual(stored_rate, result.energy_rate_w)

    def test_storage_helpers_reject_invalid_lengths_and_reverse_flow_without_flag(self):
        with self.assertRaises(ValueError):
            step_metal_wall(
                MetalWallState((300.0, 301.0)),
                MetalWallParameters(cell_count=2),
                dt_s=1.0,
                internal_heat_flux_w_m2=(0.0,),
                external_heat_flux_w_m2=(0.0, 0.0),
            )

        params = Cell1DimInc2PortsParameters(
            volume_m3=1.0,
            lateral_area_m2=1.0,
            nominal_mass_flow_kg_s=1.0,
            heat_transfer_w_m2_k=1.0,
        )
        with self.assertRaises(ValueError):
            step_cell_1dim_inc_2ports(
                Cell1DimInc2PortsState(300.0),
                params,
                dt_s=1.0,
                inlet_temperature_k=300.0,
                wall_temperature_k=300.0,
                mass_flow_kg_s=-1.0,
            )


if __name__ == "__main__":
    unittest.main()
