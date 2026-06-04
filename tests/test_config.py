import unittest

from greenflux.config import (
    GreenhouseUnitConfig,
    GreenhouseUnitSettings,
    PYDANTIC_AVAILABLE,
    SimulationConfig,
    SimulationSettings,
)


class ConfigTest(unittest.TestCase):
    def test_simulation_config_validates_time_window(self):
        SimulationConfig(start_s=0.0, stop_s=10.0, dt_s=1.0).validate()

        with self.assertRaises(ValueError):
            SimulationConfig(start_s=10.0, stop_s=0.0, dt_s=1.0).validate()

        with self.assertRaises(ValueError):
            SimulationConfig(start_s=0.0, stop_s=10.0, dt_s=0.0).validate()

    def test_greenhouse_unit_config_converts_to_parameters(self):
        config = GreenhouseUnitConfig(floor_area_m2=250.0, height_m=5.0, envelope_u_w_m2_k=4.2)

        parameters = config.to_parameters()

        self.assertEqual(parameters.floor_area_m2, 250.0)
        self.assertEqual(parameters.height_m, 5.0)
        self.assertEqual(parameters.envelope_u_w_m2_k, 4.2)

    def test_greenhouse_unit_config_rejects_invalid_values(self):
        with self.assertRaises(ValueError):
            GreenhouseUnitConfig(floor_area_m2=0.0).to_parameters()

        with self.assertRaises(ValueError):
            GreenhouseUnitConfig(height_m=-1.0).to_parameters()

        with self.assertRaises(ValueError):
            GreenhouseUnitConfig(envelope_u_w_m2_k=-0.1).to_parameters()

    def test_pydantic_settings_are_optional(self):
        if not PYDANTIC_AVAILABLE:
            self.assertIsNone(SimulationSettings)
            self.assertIsNone(GreenhouseUnitSettings)
            return

        simulation = SimulationSettings(start_s=0.0, stop_s=600.0, dt_s=60.0)
        self.assertEqual(simulation.to_config(), SimulationConfig(start_s=0.0, stop_s=600.0, dt_s=60.0))

        unit = GreenhouseUnitSettings(floor_area_m2=120.0, height_m=4.5, envelope_u_w_m2_k=3.1)
        self.assertEqual(unit.to_config(), GreenhouseUnitConfig(120.0, 4.5, 3.1))

        with self.assertRaises(ValueError):
            SimulationSettings(start_s=600.0, stop_s=0.0, dt_s=60.0)


if __name__ == "__main__":
    unittest.main()
