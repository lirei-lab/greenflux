import unittest

from greenflux.control import HeatingActuator
from greenflux.projects.schema import EquipmentDefinition, HeatingActuatorDefinition


class HeatingActuatorDefinitionTest(unittest.TestCase):
    def test_to_actuator_builds_pi_actuator(self):
        definition = HeatingActuatorDefinition(
            rated_capacity_w_m2=150.0,
            efficiency=0.92,
            proportional_gain_w_m2_per_k=60.0,
            integral_gain_w_m2_per_k_s=0.1,
        )
        actuator = definition.to_actuator()
        self.assertIsInstance(actuator, HeatingActuator)
        self.assertEqual(actuator.rated_capacity_w_m2, 150.0)
        self.assertEqual(actuator.controller.output_max_w_m2, 150.0)
        self.assertEqual(actuator.controller.proportional_gain_w_m2_per_k, 60.0)

    def test_validate_rejects_bad_values(self):
        with self.assertRaises(ValueError):
            HeatingActuatorDefinition(rated_capacity_w_m2=-1.0).validate()
        with self.assertRaises(ValueError):
            HeatingActuatorDefinition(efficiency=1.5).validate()
        with self.assertRaises(ValueError):
            HeatingActuatorDefinition(proportional_gain_w_m2_per_k=-1.0).validate()

    def test_equipment_definition_has_heating_default(self):
        equipment = EquipmentDefinition()
        self.assertIsInstance(equipment.heating, HeatingActuatorDefinition)
        equipment.validate()  # default must be valid

    def test_equipment_definition_round_trips_heating(self):
        equipment = EquipmentDefinition.from_mapping(
            {"heating": {"rated_capacity_w_m2": 120.0, "efficiency": 0.9}}
        )
        self.assertEqual(equipment.heating.rated_capacity_w_m2, 120.0)


if __name__ == "__main__":
    unittest.main()
