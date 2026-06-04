import importlib.util
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from greenflux.cli import main
from greenflux.config import GreenhouseScenarioConfig
from greenflux.scenarios import run_tomato_scenario, validate_tomato_scenario, write_tomato_scenario_outputs


class ScenarioRunnerTest(unittest.TestCase):
    def test_run_tomato_scenario_compact_short_window(self):
        config = GreenhouseScenarioConfig.from_mapping(
            {
                "simulation": {"start_s": 0.0, "stop_s": 86400.0, "dt_s": 300.0},
                "crop": {"lai_max": 2.7},
            }
        )

        result = run_tomato_scenario(config)
        checks = validate_tomato_scenario(result)

        self.assertFalse(result.staged)
        self.assertGreater(len(result.records), 0)
        self.assertEqual(len([check for check in checks if not check.passed]), 0)

    def test_run_tomato_scenario_staged_short_window(self):
        config = GreenhouseScenarioConfig.from_mapping(
            {
                "simulation": {"start_s": 0.0, "stop_s": 3600.0, "dt_s": 300.0},
                "crop": {"fruit_development": {"n_dev": 8}},
            }
        )

        result = run_tomato_scenario(config, staged=True)

        self.assertTrue(result.staged)
        self.assertGreater(len(result.records), 0)
        self.assertEqual(len(result.final_state.fruit.fruit_biomass_mg_m2), 8)

    def test_write_tomato_scenario_outputs(self):
        config = GreenhouseScenarioConfig.from_mapping({"simulation": {"stop_s": 3600.0}})
        result = run_tomato_scenario(config)

        with tempfile.TemporaryDirectory() as directory:
            paths = write_tomato_scenario_outputs(result, directory)
            names = {path.name for path in paths}

            self.assertEqual(names, {"tomato_timeseries.csv", "validation.md"})
            self.assertTrue((Path(directory) / "tomato_timeseries.csv").exists())
            self.assertTrue((Path(directory) / "validation.md").exists())

    def test_cli_run_writes_outputs(self):
        if importlib.util.find_spec("tomllib") is None and importlib.util.find_spec("tomli") is None:
            self.skipTest("TOML parser is not installed")

        with tempfile.TemporaryDirectory() as directory:
            scenario = Path(directory) / "scenario.toml"
            output = Path(directory) / "out"
            scenario.write_text(
                """
[simulation]
start_s = 0.0
stop_s = 86400.0
dt_s = 300.0

[crop]
lai_max = 2.7
""",
                encoding="utf-8",
            )

            with redirect_stdout(io.StringIO()):
                exit_code = main(["run", str(scenario), "--output-dir", str(output)])

            self.assertEqual(exit_code, 0)
            self.assertTrue((output / "tomato_timeseries.csv").exists())
            self.assertTrue((output / "validation.md").exists())


if __name__ == "__main__":
    unittest.main()
