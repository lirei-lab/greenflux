import tempfile
import unittest
import importlib.util
from pathlib import Path

from greenflux.config import GreenhouseScenarioConfig, TomatoCropConfig, load_scenario_config


class ScenarioConfigTest(unittest.TestCase):
    def test_load_scenario_config_from_toml(self):
        if importlib.util.find_spec("tomllib") is None and importlib.util.find_spec("tomli") is None:
            self.skipTest("TOML parser is not installed")

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scenario.toml"
            path.write_text(
                """
[simulation]
start_s = 0.0
stop_s = 3600.0
dt_s = 300.0

[greenhouse_unit]
floor_area_m2 = 500.0
height_m = 4.5
envelope_u_w_m2_k = 4.0

[crop]
lai_max = 3.1
specific_leaf_area_m2_mg = 2.8e-5

[crop.fruit_development]
n_dev = 12
max_fruit_weight_mg = 12000.0
""",
                encoding="utf-8",
            )

            config = load_scenario_config(path)

        self.assertEqual(config.simulation.stop_s, 3600.0)
        self.assertEqual(config.greenhouse_unit.floor_area_m2, 500.0)
        self.assertEqual(config.crop.parameters.lai_max, 3.1)
        self.assertEqual(config.crop.fruit_development.n_dev, 12)

    def test_scenario_config_rejects_unknown_fields(self):
        with self.assertRaisesRegex(ValueError, "Unknown fields"):
            GreenhouseScenarioConfig.from_mapping({"simulation": {"bad": 1.0}})

        with self.assertRaisesRegex(ValueError, "Unknown fields"):
            TomatoCropConfig.from_mapping({"not_a_crop_parameter": 1.0})

    def test_scenario_config_validates_nested_values(self):
        config = GreenhouseScenarioConfig.from_mapping({"crop": {"lai_max": 0.0}})

        with self.assertRaises(ValueError):
            config.validate()

    def test_load_scenario_config_rejects_unknown_suffix(self):
        with self.assertRaises(ValueError):
            load_scenario_config("scenario.json")


if __name__ == "__main__":
    unittest.main()
