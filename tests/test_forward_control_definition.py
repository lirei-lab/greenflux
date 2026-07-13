import unittest

from greenflux.constants import celsius_to_kelvin
from greenflux.projects.schema import SetpointDefinition


class SetpointDefinitionTest(unittest.TestCase):
    def test_constant_heating_setpoint_c_to_k(self):
        sp = SetpointDefinition(mode="constant", value=18.0).to_heating_setpoint()
        self.assertAlmostEqual(sp.setpoint_k(0.0), celsius_to_kelvin(18.0))

    def test_day_night_ventilation_setpoint(self):
        sp = SetpointDefinition(
            mode="day_night", day_value=24.0, night_value=22.0
        ).to_ventilation_setpoint()
        self.assertAlmostEqual(sp.setpoint_k(12 * 3600), celsius_to_kelvin(24.0))
        self.assertAlmostEqual(sp.setpoint_k(2 * 3600), celsius_to_kelvin(22.0))

    def test_constant_humidity_setpoint(self):
        sp = SetpointDefinition(mode="constant", value=85.0).to_humidity_setpoint()
        self.assertEqual(sp.setpoint_percent(0.0), 85.0)

    def test_day_night_co2_setpoint(self):
        sp = SetpointDefinition(
            mode="day_night", day_value=800.0, night_value=420.0
        ).to_co2_setpoint()
        self.assertEqual(sp.setpoint_ppm(12 * 3600), 800.0)
        self.assertEqual(sp.setpoint_ppm(2 * 3600), 420.0)

    def test_day_night_humidity_rejected(self):
        with self.assertRaises(ValueError):
            SetpointDefinition(
                mode="day_night", day_value=80.0, night_value=90.0
            ).to_humidity_setpoint()

    def test_unknown_mode_rejected(self):
        with self.assertRaises(ValueError):
            SetpointDefinition(mode="ramp", value=1.0).validate()

    def test_constant_requires_value(self):
        with self.assertRaises(ValueError):
            SetpointDefinition(mode="constant").validate()

    def test_day_night_requires_both(self):
        with self.assertRaises(ValueError):
            SetpointDefinition(mode="day_night", day_value=1.0).validate()


class ActuatorDefinitionTest(unittest.TestCase):
    def test_ventilation_definition_builds_actuator(self):
        from greenflux.projects.schema import VentilationActuatorDefinition

        actuator = VentilationActuatorDefinition(
            temperature_proportional_gain=1.0,
            temperature_integral_gain=0.02,
            humidity_proportional_gain=0.1,
            humidity_integral_gain=0.0,
            forced_ventilation_flow_m3_s=5.0,
            fan_specific_power_w_per_m3_s=600.0,
        ).to_actuator()
        self.assertEqual(actuator.temperature_controller.output_max, 2.0)
        self.assertEqual(actuator.humidity_controller.output_max, 2.0)
        self.assertEqual(actuator.forced_ventilation_flow_m3_s, 5.0)

    def test_co2_definition_builds_actuator(self):
        from greenflux.equipment.co2 import CO2Tank
        from greenflux.projects.schema import CO2ActuatorDefinition

        actuator = CO2ActuatorDefinition(
            proportional_gain=0.02, integral_gain=0.0, ventilation_dose_reduction=0.8
        ).to_actuator(source=CO2Tank(capacity_mg_m2_s=1.0))
        self.assertEqual(actuator.controller.output_max, 1.0)
        self.assertEqual(actuator.ventilation_dose_reduction, 0.8)

    def test_negative_gain_rejected(self):
        from greenflux.projects.schema import CO2ActuatorDefinition, VentilationActuatorDefinition

        with self.assertRaises(ValueError):
            VentilationActuatorDefinition(temperature_proportional_gain=-1.0).validate()
        with self.assertRaises(ValueError):
            CO2ActuatorDefinition(proportional_gain=-1.0).validate()


if __name__ == "__main__":
    unittest.main()
