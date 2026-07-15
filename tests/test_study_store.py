import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from greenflux.studies.paths import study_results_dir
from greenflux.studies.schema import StudyDefinition
from greenflux.studies.store import load_study, save_study


class StoreTest(unittest.TestCase):
    def test_save_then_load_round_trip(self):
        study = StudyDefinition(
            study_id="s1", name="demo", project_id="p",
            type="anomaly_detection", params={"window_days": 3.0},
        )
        with TemporaryDirectory() as d:
            path = Path(d) / "study.json"
            save_study(study, path)
            loaded = load_study(path)
        self.assertEqual(loaded.study_id, "s1")
        self.assertEqual(loaded.type, "anomaly_detection")

    def test_load_validates(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "study.json"
            path.write_text(json.dumps(
                {"study_id": "s", "name": "n", "project_id": "p",
                 "type": "bad", "params": {}}
            ))
            with self.assertRaises(ValueError):
                load_study(path)


class PathsTest(unittest.TestCase):
    def test_results_dir_layout(self):
        d = study_results_dir("studies/demo/study.json", run_id="r1")
        self.assertEqual(Path(d).parts[-3:], ("demo", "results", "r1"))


if __name__ == "__main__":
    unittest.main()
