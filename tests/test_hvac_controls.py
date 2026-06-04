import unittest

from greenflux.hvac.controls import (
    HVACControl1,
    HVACControl1Inputs,
    HVACControl2,
    HVACControl2Inputs,
    HVACControlParameters,
    control_1_start_condition,
    control_2_stop_condition,
)


class HVACControlsTest(unittest.TestCase):
    def test_control_1_starts_chp_and_hp_when_tank_is_low_and_flow_available(self):
        controller = HVACControl1()

        signals = controller.step(
            HVACControl1Inputs(
                time_s=100.0,
                tank_temperature_k=322.0,
                low_tes_temperature_k=320.0,
                primary_mass_flow_kg_s=10.0,
                high_tank_temperature_k=330.0,
            )
        )

        self.assertTrue(signals.chp)
        self.assertTrue(signals.heat_pump)
        self.assertFalse(signals.electrical_heater)

    def test_control_1_stops_on_full_tank_and_limits_hp_on_hot_tes(self):
        controller = HVACControl1()
        controller.step(
            HVACControl1Inputs(
                time_s=0.0,
                tank_temperature_k=322.0,
                low_tes_temperature_k=340.0,
                primary_mass_flow_kg_s=10.0,
                high_tank_temperature_k=330.0,
            )
        )

        running = controller.step(
            HVACControl1Inputs(
                time_s=10.0,
                tank_temperature_k=330.0,
                low_tes_temperature_k=340.0,
                primary_mass_flow_kg_s=10.0,
                high_tank_temperature_k=330.0,
            )
        )
        stopped = controller.step(
            HVACControl1Inputs(
                time_s=20.0,
                tank_temperature_k=334.0,
                low_tes_temperature_k=320.0,
                primary_mass_flow_kg_s=10.0,
                high_tank_temperature_k=330.0,
            )
        )

        self.assertTrue(running.chp)
        self.assertFalse(running.heat_pump)
        self.assertFalse(stopped.chp)
        self.assertFalse(stopped.heat_pump)

    def test_control_1_high_flow_branch_can_start_below_tank_max_minus_ten(self):
        params = HVACControlParameters()
        inputs = HVACControl1Inputs(
            time_s=0.0,
            tank_temperature_k=params.tank_max_temperature_k - 11.0,
            low_tes_temperature_k=320.0,
            primary_mass_flow_kg_s=params.mass_flow_max_kg_s + 1.0,
            high_tank_temperature_k=400.0,
        )

        self.assertTrue(control_1_start_condition(inputs, params))

    def test_control_2_delays_stop_transition_for_sixty_seconds(self):
        controller = HVACControl2()
        start = HVACControl2Inputs(
            time_s=0.0,
            tank_temperature_k=322.0,
            low_tes_temperature_k=320.0,
            supply_hx_temperature_k=350.0,
            primary_mass_flow_kg_s=10.0,
        )

        self.assertTrue(controller.step(start).chp)
        self.assertTrue(
            controller.step(
                HVACControl2Inputs(
                    time_s=30.0,
                    tank_temperature_k=334.0,
                    low_tes_temperature_k=320.0,
                    supply_hx_temperature_k=350.0,
                    primary_mass_flow_kg_s=10.0,
                )
            ).chp
        )
        self.assertFalse(
            controller.step(
                HVACControl2Inputs(
                    time_s=60.0,
                    tank_temperature_k=334.0,
                    low_tes_temperature_k=320.0,
                    supply_hx_temperature_k=350.0,
                    primary_mass_flow_kg_s=10.0,
                )
            ).chp
        )

    def test_control_2_stop_condition_uses_strict_low_flow_limit(self):
        params = HVACControlParameters()
        at_threshold = HVACControl2Inputs(
            time_s=0.0,
            tank_temperature_k=330.0,
            low_tes_temperature_k=320.0,
            supply_hx_temperature_k=350.0,
            primary_mass_flow_kg_s=params.low_mass_flow_threshold_kg_s,
        )
        below_threshold = HVACControl2Inputs(
            time_s=0.0,
            tank_temperature_k=330.0,
            low_tes_temperature_k=320.0,
            supply_hx_temperature_k=350.0,
            primary_mass_flow_kg_s=params.low_mass_flow_threshold_kg_s - 0.01,
        )

        self.assertFalse(control_2_stop_condition(at_threshold, params))
        self.assertTrue(control_2_stop_condition(below_threshold, params))

    def test_electrical_heater_follows_tank_hysteresis_after_delay(self):
        controller = HVACControl1()

        cold = controller.step(
            HVACControl1Inputs(
                time_s=1200.0,
                tank_temperature_k=310.0,
                low_tes_temperature_k=320.0,
                primary_mass_flow_kg_s=0.0,
                high_tank_temperature_k=330.0,
            )
        )
        hot = controller.step(
            HVACControl1Inputs(
                time_s=1210.0,
                tank_temperature_k=330.0,
                low_tes_temperature_k=320.0,
                primary_mass_flow_kg_s=0.0,
                high_tank_temperature_k=330.0,
            )
        )
        middle = controller.step(
            HVACControl1Inputs(
                time_s=1220.0,
                tank_temperature_k=320.0,
                low_tes_temperature_k=320.0,
                primary_mass_flow_kg_s=0.0,
                high_tank_temperature_k=330.0,
            )
        )

        self.assertTrue(cold.electrical_heater)
        self.assertFalse(hot.electrical_heater)
        self.assertFalse(middle.electrical_heater)

    def test_parameters_reject_invalid_limits(self):
        with self.assertRaises(ValueError):
            HVACControlParameters(tank_min_temperature_k=330.0, tank_max_temperature_k=320.0)


if __name__ == "__main__":
    unittest.main()
