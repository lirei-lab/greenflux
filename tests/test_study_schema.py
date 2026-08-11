import unittest

from greenflux.studies.params import PlanningStudyParams
from greenflux.studies.schema import STUDY_TYPES, StudyDefinition


def _planning_params(**over):
    base = dict(
        horizon_days=28, regime_length_days=7, calibration_window_days=7.0,
        base_temperature_c=10.0, boiler_efficiency=0.9, rated_heat_w_m2=300.0,
        calibration_dt_s=900.0, calibration_setpoints_c=[18.0], calibration_light_w_m2=[0.0],
        min_temperature_c=16.0, max_temperature_c=24.0, max_light_w_m2=120.0,
        light_w_to_mol_m2_day=0.2, max_co2_ppm=0.0, electricity_price_per_kwh=0.05,
        co2_price_per_kg=0.08, spot_price_per_kg=95.0, light_kwh_per_w=0.024,
        co2_kg_per_ppm=1e-4, cdd_required=100.0, n_scenarios=4,
        temperature_season_sigma_c=2.0, temperature_ar1_rho=0.7, solar_season_sigma=0.3,
        gas_price_mean=0.06, gas_price_sigma_log=0.3, seed=7,
        contracts=[{"quantity_kg_m2": 0.1, "due_day": 28, "price_per_kg": 80.0,
                    "shortfall_penalty_per_kg": 95.0}],
    )
    base.update(over)
    return base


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

    def test_planning_params_survive_a_study_round_trip(self):
        """A study's ``params`` block is opaque to the schema, so nothing else pins that the
        planner options declared in ``study.json`` actually reach ``PlanningStudyParams``."""

        study = _valid(
            type="stochastic_mpc",
            params=_planning_params(
                affine_rule=True, use_weather_process=True, affine_lookback_regimes=4
            ),
        )
        restored = StudyDefinition.from_mapping(study.to_mapping())
        p = PlanningStudyParams.from_mapping(restored.params)
        self.assertTrue(p.affine_rule)
        self.assertTrue(p.use_weather_process)
        self.assertEqual(p.affine_lookback_regimes, 4)

    def test_planning_option_fields_default_off(self):
        p = PlanningStudyParams.from_mapping(_planning_params())
        self.assertFalse(p.affine_rule)
        self.assertFalse(p.use_weather_process)
        self.assertIsNone(p.affine_lookback_regimes)

    def test_planning_options_are_independent_toggles(self):
        """No validation ties them: all four combinations are legal, which is what lets Phase 5
        run the 2x2 sampler x planner decomposition."""

        for affine in (False, True):
            for process in (False, True):
                p = PlanningStudyParams.from_mapping(
                    _planning_params(affine_rule=affine, use_weather_process=process)
                )
                self.assertEqual(p.affine_rule, affine)
                self.assertEqual(p.use_weather_process, process)

    def test_non_positive_lookback_rejected(self):
        for bad in (0, -3):
            with self.assertRaisesRegex(ValueError, "affine_lookback_regimes"):
                PlanningStudyParams.from_mapping(
                    _planning_params(affine_lookback_regimes=bad)
                )

    def test_unknown_top_level_field_rejected(self):
        with self.assertRaises(ValueError):
            StudyDefinition.from_mapping(
                {"study_id": "s", "name": "n", "project_id": "p",
                 "type": "anomaly_detection", "params": {}, "bogus": 1}
            )


if __name__ == "__main__":
    unittest.main()
