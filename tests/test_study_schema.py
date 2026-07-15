import unittest

from greenflux.studies.schema import STUDY_TYPES, StudyDefinition


def _valid(**over):
    base = dict(
        study_id="s1", name="demo", project_id="greenlight_led_bleiswijk",
        type="stochastic_planning", params={"n_periods": 4},
    )
    base.update(over)
    return StudyDefinition.from_mapping(base)


class StudySchemaTest(unittest.TestCase):
    def test_round_trip(self):
        study = _valid(metadata={"owner": "grower"})
        restored = StudyDefinition.from_mapping(study.to_mapping())
        self.assertEqual(restored.study_id, "s1")
        self.assertEqual(restored.type, "stochastic_planning")
        self.assertEqual(restored.params["n_periods"], 4)
        self.assertEqual(restored.metadata["owner"], "grower")

    def test_unknown_type_rejected(self):
        with self.assertRaises(ValueError):
            _valid(type="not_a_study").validate()

    def test_empty_project_id_rejected(self):
        with self.assertRaises(ValueError):
            _valid(project_id="").validate()

    def test_known_types_constant(self):
        self.assertIn("stochastic_planning", STUDY_TYPES)
        self.assertIn("anomaly_detection", STUDY_TYPES)

    def test_unknown_top_level_field_rejected(self):
        with self.assertRaises(ValueError):
            StudyDefinition.from_mapping(
                {"study_id": "s", "name": "n", "project_id": "p",
                 "type": "anomaly_detection", "params": {}, "bogus": 1}
            )


if __name__ == "__main__":
    unittest.main()
