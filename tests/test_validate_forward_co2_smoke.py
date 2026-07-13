import importlib
import unittest
from pathlib import Path


class ValidateForwardCO2SmokeTest(unittest.TestCase):
    def test_module_imports(self):
        module = importlib.import_module("examples.validate_forward_co2")
        self.assertTrue(hasattr(module, "main"))

    @unittest.skipUnless(
        Path("data/raw/greenlight_led_hps").exists(), "dataset not present"
    )
    def test_runs_on_dataset(self):
        module = importlib.import_module("examples.validate_forward_co2")
        self.assertEqual(module.main(), 0)


if __name__ == "__main__":
    unittest.main()
