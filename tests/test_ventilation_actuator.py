import unittest

from greenflux.constants import celsius_to_kelvin
from greenflux.control.pi_controller import PIControllerParameters, PIControllerState
from greenflux.control.ventilation_actuator import VentilationActuator


def _pi(gain):
    return PIControllerParameters(
        proportional_gain=gain, integral_gain=0.0, output_max=2.0, output_min=0.0
    )


class VentilationActuatorTest(unittest.TestCase):
    def _actuator(self, **over):
        base = dict(
            temperature_controller=_pi(1.0),   # command per K
            humidity_controller=_pi(0.1),       # command per %RH
            forced_ventilation_flow_m3_s=5.0,
            fan_specific_power_w_per_m3_s=600.0,
        )
        base.update(over)
        return VentilationActuator(**base)

    def _demand(self, actuator, **over):
        base = dict(
            ventilation_setpoint_k=celsius_to_kelvin(24.0),
            humidity_setpoint_percent=85.0,
            air_temperature_k=celsius_to_kelvin(24.5),   # 0.5 K over -> command 0.5
            vapour_pressure_pa=1500.0,
            outside_temperature_k=celsius_to_kelvin(15.0),
            outside_vapour_pressure_pa=800.0,
            temperature_state=PIControllerState(),
            humidity_state=PIControllerState(),
            floor_area_m2=144.0,
            dt_s=300.0,
        )
        base.update(over)
        return actuator.demand(**base)

    def test_cooling_opens_roof_only_below_stage_two(self):
        step = self._demand(self._actuator())
        self.assertAlmostEqual(step.roof_opening, 0.5)   # temp command 0.5 -> roof 0.5
        self.assertEqual(step.forced_ventilation_control, 0.0)
        self.assertFalse(step.saturated)

    def test_cooling_gated_when_outside_warmer(self):
        step = self._demand(
            self._actuator(),
            outside_temperature_k=celsius_to_kelvin(30.0),  # warmer than inside 24.5
            vapour_pressure_pa=100.0,  # also very dry inside so humidity demand is 0
        )
        self.assertEqual(step.roof_opening, 0.0)
        self.assertEqual(step.forced_ventilation_control, 0.0)

    def test_split_range_engages_fan(self):
        # 1.5 K over with gain 1.0 -> command 1.5 -> roof 1.0, fan 0.5
        step = self._demand(self._actuator(), air_temperature_k=celsius_to_kelvin(25.5))
        self.assertEqual(step.roof_opening, 1.0)
        self.assertAlmostEqual(step.forced_ventilation_control, 0.5)
        self.assertGreater(step.fan_electric_power_w_m2, 0.0)

    def test_saturates_at_full_command(self):
        # 3 K over -> command 3 -> clamped: roof 1, fan 1, saturated
        step = self._demand(self._actuator(), air_temperature_k=celsius_to_kelvin(27.0))
        self.assertEqual(step.roof_opening, 1.0)
        self.assertEqual(step.forced_ventilation_control, 1.0)
        self.assertTrue(step.saturated)

    def test_humidity_demand_gated_when_outside_wetter(self):
        step = self._demand(
            self._actuator(),
            air_temperature_k=celsius_to_kelvin(20.0),  # below vent sp -> temp command 0
            vapour_pressure_pa=2500.0,                  # humid inside
            outside_vapour_pressure_pa=3000.0,          # outside wetter -> gated
        )
        self.assertEqual(step.roof_opening, 0.0)

    def test_humidity_opens_roof_when_outside_drier(self):
        step = self._demand(
            self._actuator(temperature_controller=_pi(1.0), humidity_controller=_pi(0.5)),
            air_temperature_k=celsius_to_kelvin(20.0),  # temp command 0
            vapour_pressure_pa=2337.0,   # ~100% RH at 20C -> well above 85%
            outside_vapour_pressure_pa=500.0,  # dry outside -> not gated
        )
        self.assertGreater(step.roof_opening, 0.0)

    def test_negative_specs_rejected(self):
        with self.assertRaises(ValueError):
            self._actuator(forced_ventilation_flow_m3_s=-1.0)
        with self.assertRaises(ValueError):
            self._actuator(fan_specific_power_w_per_m3_s=-1.0)

    def test_low_output_max_rejected(self):
        # The split-range command range is [0, 2]; output_max below 2 makes the fan
        # stage unreachable and saturation undetectable.
        low = PIControllerParameters(
            proportional_gain=1.0, integral_gain=0.0, output_max=1.0
        )
        with self.assertRaises(ValueError):
            self._actuator(temperature_controller=low)


if __name__ == "__main__":
    unittest.main()
