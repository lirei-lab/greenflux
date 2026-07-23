import unittest
from unittest import mock

from greenflux.studies.runners import run_study
from greenflux.studies.schema import StudyDefinition


class DispatchTest(unittest.TestCase):
    def _study(self, study_type):
        return StudyDefinition(
            study_id="s", name="n", project_id="greenlight_led_bleiswijk",
            type=study_type, params={},
        )

    def test_dispatches_planning(self):
        with mock.patch("greenflux.studies.runners._resolve_project", return_value="PROJ"), \
             mock.patch("greenflux.studies.runners.run_planning_study", return_value={"ok": "plan"}) as plan, \
             mock.patch("greenflux.studies.runners.run_anomaly_study") as anom:
            record = run_study(self._study("stochastic_planning"),
                               projects_root="projects", data_root="data/raw")
        plan.assert_called_once()
        anom.assert_not_called()
        self.assertEqual(record["result"]["ok"], "plan")
        self.assertEqual(record["provenance"]["kind"], "study")
        self.assertEqual(record["provenance"]["run_id"], "s")

    def test_dispatches_anomaly(self):
        with mock.patch("greenflux.studies.runners._resolve_project", return_value="PROJ"), \
             mock.patch("greenflux.studies.runners.run_anomaly_study", return_value={"ok": "anom"}) as anom, \
             mock.patch("greenflux.studies.runners.run_planning_study") as plan:
            record = run_study(self._study("anomaly_detection"),
                               projects_root="projects", data_root="data/raw")
        anom.assert_called_once()
        plan.assert_not_called()
        self.assertEqual(record["result"]["ok"], "anom")
        self.assertEqual(record["provenance"]["kind"], "study")

    def test_dispatches_stochastic_mpc(self):
        with mock.patch("greenflux.studies.runners._resolve_project", return_value="PROJ"), \
             mock.patch("greenflux.studies.runners.run_stochastic_mpc_study", return_value={"ok": "mpc"}) as mpc:
            record = run_study(self._study("stochastic_mpc"),
                               projects_root="projects", data_root="data/raw")
        mpc.assert_called_once()
        self.assertEqual(record["result"]["ok"], "mpc")
        self.assertEqual(record["provenance"]["kind"], "study")

    def test_unknown_type_raises(self):
        study = StudyDefinition(study_id="s", name="n", project_id="p", type="x", params={})
        with self.assertRaises(ValueError):
            run_study(study, projects_root="projects", data_root="data/raw")


if __name__ == "__main__":
    unittest.main()
