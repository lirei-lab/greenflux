"""End-to-end execution of the anomaly study runner.

The only other test that names ``run_anomaly_study`` mocks it out and checks dispatch. That is how a
``NameError`` on its second statement shipped in 07f0b51 (2026-08-03) and stayed unnoticed: the
suite never executed the function. This runs it for real, on the shipped study's own
configuration, so a regression of that kind fails here.

It asserts the runner's contract, not the study's science. The published verdict belongs to the
study README and to the plant it was measured on; the plant has changed since, and pinning that
verdict here would fail this test for reasons unrelated to whether the runner executes.
"""

import json
import unittest
from pathlib import Path

DATA = Path("data/raw/greenlight_led_hps")
STUDY = Path("studies/anomaly_led_demo/study.json")

SCENARIO_FIELDS = {
    "injected",
    "classified",
    "subject",
    "correct",
    "detected",
    "latency_hours",
    "dominant_channel",
    "observed_saturation",
    "expected_saturation",
}


@unittest.skipUnless(DATA.exists(), "GreenLight dataset not present (see docs/data_access.md)")
class AnomalyStudyRunnerEndToEndTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from greenflux.studies.planning_common import _resolve_project
        from greenflux.studies.runners import run_anomaly_study

        cls.study = json.loads(STUDY.read_text())
        project = _resolve_project(cls.study["project_id"], projects_root="projects")
        cls.result = run_anomaly_study(project, cls.study["params"], data_root="data/raw")

    def test_the_clean_baseline_and_every_declared_fault_are_scored_in_order(self):
        injected = [scenario["injected"] for scenario in self.result["scenarios"]]
        declared = [fault["type"] for fault in self.study["params"]["faults"]]
        self.assertEqual(injected, ["none", *declared])
        self.assertEqual(self.result["total"], len(injected))

    def test_each_scenario_carries_exactly_the_documented_fields(self):
        for scenario in self.result["scenarios"]:
            self.assertEqual(set(scenario), SCENARIO_FIELDS, msg=scenario["injected"])

    def test_the_tally_agrees_with_the_scenarios(self):
        self.assertEqual(
            self.result["correct"],
            sum(1 for scenario in self.result["scenarios"] if scenario["correct"]),
        )


if __name__ == "__main__":
    unittest.main()
