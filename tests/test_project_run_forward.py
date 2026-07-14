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


if __name__ == "__main__":
    unittest.main()
