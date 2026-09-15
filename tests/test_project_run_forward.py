import json
import unittest
from pathlib import Path

from greenflux.projects.runs import (
    _require_forward_control,
    run_project_greenhouse_unit_forward_case,
)

HPS = Path("projects/greenlight_hps_bleiswijk/project.json")
DATA = Path("data/raw")


class ProjectRunForwardTest(unittest.TestCase):
    def test_forward_requires_forward_control(self):
        from greenflux.projects.schema import (
            GreenhouseGeometryDefinition,
            GreenhouseProject,
            SiteDefinition,
        )

        project = GreenhouseProject(
            project_id="x",
            name="x",
            site=SiteDefinition(name="s", timezone="UTC", weather_source="none"),
            geometry=GreenhouseGeometryDefinition(floor_area_m2=100.0),
        )
        with self.assertRaises(ValueError):
            _require_forward_control(project)

    @unittest.skipUnless(Path("data/raw/greenlight_led_hps").exists(), "dataset not present")
    def test_forward_run_writes_outputs(self):
        result = run_project_greenhouse_unit_forward_case(
            HPS, run_id="test_forward", data_root=DATA, solver="ivp"
        )
        self.assertTrue(result.paths.timeseries_csv.exists())
        self.assertTrue(result.paths.summary_json.exists())
        self.assertIsNotNone(result.paths.resource_statistics_json)
        summary = json.loads(result.paths.summary_json.read_text())
        self.assertIn("forward_consumption_ledger", summary)


@unittest.skipUnless(Path("data/raw/greenlight_led_hps").exists(), "dataset not present")
class ShippedForwardRegulationTest(unittest.TestCase):
    """The shipped forward configuration must REGULATE, not merely end somewhere plausible.

    Before ``control_dt_s`` the LED project's forward case limit-cycled: air temperature moved
    more than 1 K on 154 of 288 five-minute steps and reversed direction 176 times, against 1 and
    1 in the measured greenhouse that day (step-to-step stdev 2.27 K against 0.18 K). Its run
    still ended at a plausible 19.24 C, which is why a final-value assertion never caught it.
    """

    def test_the_led_forward_case_regulates(self):
        import csv
        import tempfile

        from greenflux.projects.runs import run_project_greenhouse_unit_forward_case

        with tempfile.TemporaryDirectory() as tmp:
            run_project_greenhouse_unit_forward_case(
                "projects/greenlight_led_bleiswijk/project.json",
                output_dir=tmp,
                data_root="data/raw",
                solver="ivp",
            )
            with open(Path(tmp) / "timeseries.csv", newline="") as handle:
                temps = [float(row["air_temperature_c"]) for row in csv.DictReader(handle)]

        steps = [b - a for a, b in zip(temps, temps[1:])]
        mean_step = sum(steps) / len(steps)
        spread = (sum((x - mean_step) ** 2 for x in steps) / len(steps)) ** 0.5
        reversals = sum(1 for a, b in zip(steps, steps[1:]) if a * b < 0 and abs(a) > 0.2 and abs(b) > 0.2)
        self.assertLess(spread, 0.5, msg=f"step-to-step stdev {spread:.3f} K (measured greenhouse: 0.18 K)")
        self.assertLessEqual(reversals, 10, msg=f"{reversals} direction reversals (measured greenhouse: 1)")


if __name__ == "__main__":
    unittest.main()
