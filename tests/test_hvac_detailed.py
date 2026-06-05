import unittest

from greenflux.equipment.heat_pumps import ConsoClimHeatPumpParameters, consoclim_heat_pump
from greenflux.fluid.storage import StratifiedTankParameters, StratifiedTankState, step_stratified_tank


class HvacDetailedTest(unittest.TestCase):
    def test_consoclim_heat_pump_turns_off_cleanly(self):
        result = consoclim_heat_pump(
            power_set_w=1000.0,
            evaporator_supply_temperature_k=280.0,
            condenser_exhaust_temperature_k=310.0,
            on=False,
        )

        self.assertEqual(result.compressor_power_w, 0.0)
        self.assertEqual(result.condenser_heat_w, 0.0)
        self.assertEqual(result.cop, 0.0)

    def test_consoclim_heat_pump_limits_to_full_load(self):
        params = ConsoClimHeatPumpParameters(
            condenser_heat_nominal_w=10_000.0,
            evaporator_supply_nominal_k=280.0,
            condenser_exhaust_nominal_k=310.0,
        )

        result = consoclim_heat_pump(
            power_set_w=1e9,
            evaporator_supply_temperature_k=280.0,
            condenser_exhaust_temperature_k=310.0,
            parameters=params,
        )

        self.assertAlmostEqual(result.condenser_heat_w, result.full_load_heat_w)
        self.assertAlmostEqual(result.compressor_power_w, result.full_load_power_w)
        self.assertGreater(result.cop, 1.0)

    def test_consoclim_heat_pump_partial_load_is_positive(self):
        params = ConsoClimHeatPumpParameters(
            condenser_heat_nominal_w=10_000.0,
            evaporator_supply_nominal_k=280.0,
            condenser_exhaust_nominal_k=310.0,
        )

        full = consoclim_heat_pump(
            power_set_w=1e9,
            evaporator_supply_temperature_k=280.0,
            condenser_exhaust_temperature_k=310.0,
            parameters=params,
        )
        partial = consoclim_heat_pump(
            power_set_w=0.5 * full.full_load_power_w,
            evaporator_supply_temperature_k=280.0,
            condenser_exhaust_temperature_k=310.0,
            parameters=params,
        )

        self.assertGreater(partial.condenser_heat_w, 0.0)
        self.assertLess(partial.condenser_heat_w, full.condenser_heat_w)

    def test_stratified_tank_linear_initializer(self):
        state = StratifiedTankState.linear(
            cell_count=3,
            bottom_temperature_k=290.0,
            top_temperature_k=310.0,
        )

        self.assertEqual(state.cell_temperatures_k, (290.0, 300.0, 310.0))

    def test_stratified_tank_loses_heat_to_ambient(self):
        params = StratifiedTankParameters(cell_count=2, volume_m3=0.2, ambient_area_m2=2.0, ambient_u_w_m2_k=10.0)
        state = StratifiedTankState((320.0, 320.0))

        next_state = step_stratified_tank(
            state,
            params,
            dt_s=60.0,
            ambient_temperature_k=290.0,
        )

        self.assertLess(next_state.cell_temperatures_k[0], 320.0)
        self.assertLess(next_state.cell_temperatures_k[1], 320.0)

    def test_stratified_tank_resistance_heats_cells(self):
        params = StratifiedTankParameters(cell_count=2, volume_m3=0.2, resistance_power_w=2000.0)
        state = StratifiedTankState((300.0, 300.0))

        next_state = step_stratified_tank(
            state,
            params,
            dt_s=60.0,
            ambient_temperature_k=300.0,
            resistance_on=True,
        )

        self.assertGreater(next_state.cell_temperatures_k[0], 300.0)
        self.assertGreater(next_state.cell_temperatures_k[1], 300.0)


if __name__ == "__main__":
    unittest.main()
