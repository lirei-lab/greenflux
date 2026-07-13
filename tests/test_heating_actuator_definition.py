import unittest

from greenflux.control import HeatingActuator
from greenflux.projects.schema import ForwardControlDefinition, HeatingActuatorDefinition


class HeatingActuatorDefinitionTest(unittest.TestCase):
    def test_to_actuator_builds_pi_actuator(self):
        definition = HeatingActuatorDefinition(
            rated_capacity_w_m2=150.0,
            efficiency=0.92,
            proportional_gain=60.0,
            integral_gain=0.1,
        )
        actuator = definition.to_actuator()
        self.assertIsInstance(actuator, HeatingActuator)
        self.assertEqual(actuator.rated_capacity_w_m2, 150.0)
        self.assertEqual(actuator.controller.output_max, 150.0)
        self.assertEqual(actuator.controller.proportional_gain, 60.0)

    def test_validate_rejects_bad_values(self):
        with self.assertRaises(ValueError):
            HeatingActuatorDefinition(rated_capacity_w_m2=-1.0).validate()
        with self.assertRaises(ValueError):
            HeatingActuatorDefinition(efficiency=1.5).validate()
        with self.assertRaises(ValueError):
            HeatingActuatorDefinition(proportional_gain=-1.0).validate()

    def test_forward_control_has_heating_default(self):
        forward_control = ForwardControlDefinition()
        self.assertIsInstance(forward_control.heating, HeatingActuatorDefinition)

    def test_forward_control_with_heating_setpoint_validates(self):
        from greenflux.projects.schema import SetpointDefinition

        forward_control = ForwardControlDefinition(
            heating_setpoint=SetpointDefinition(mode="constant", value=18.0)
        )
        forward_control.validate()  # heating + a real setpoint value is valid

    def test_forward_control_round_trips_heating(self):
        forward_control = ForwardControlDefinition.from_mapping(
            {"heating": {"rated_capacity_w_m2": 120.0, "efficiency": 0.9}}
        )
        self.assertEqual(forward_control.heating.rated_capacity_w_m2, 120.0)


if __name__ == "__main__":
    unittest.main()
