import json
import tempfile
import unittest
from pathlib import Path

from examples.export_greenlight_calibrated_projects import calibrated_project_from_replay_parameters


class GreenLightProjectExportTest(unittest.TestCase):
    def test_replay_parameters_export_to_calibrated_project(self):
        payload = {
            "installation": "HPS",
            "score": 1.23,
            "valid_record_count": 10,
            "dropped_record_count": 2,
            "parameters": {
                "co2_capacity_multiplier": 1.1,
                "co2_injection_duty_factor": 0.9,
                "co2_injection_timing_blend": 0.25,
                "co2_pulse_gain": 0.2,
                "co2_pulse_time_constant_s": 600.0,
                "co2_local_volume_fraction": 0.25,
                "co2_local_exchange_rate_s": 0.003,
                "co2_local_injection_capture_fraction": 0.7,
                "co2_sensor_global_weight": 0.2,
                "dynamic_condensation_enabled": True,
                "cover_condensation_area_fraction": 0.75,
                "cover_condensation_air_temperature_weight": 0.2,
                "cover_condensation_time_constant_s": 1200.0,
                "cover_condensation_heat_exchange_base_w_m2_k": 3.4,
                "cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s": 1.6,
                "co2_ventilation_loss_multiplier": 1.4,
                "condensation_multiplier": 0.7,
                "effective_envelope_u_w_m2_k": 1.8,
                "pipe_heat_transfer_multiplier": 0.65,
                "vent_area_multiplier": 1.2,
                "vent_discharge_coefficient": 0.72,
                "vent_flow_resistance_coefficient": 0.01,
                "ventilation_opening_scale": 0.15,
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "parameters.json"
            path.write_text(json.dumps(payload), encoding="utf-8")

            project = calibrated_project_from_replay_parameters(path)

        profile = project.calibration_profile()
        unit_parameters = project.to_greenhouse_unit_parameters()

        self.assertEqual(project.project_id, "greenlight_hps_bleiswijk")
        self.assertEqual(project.metadata["calibration_status"], "calibrated")
        self.assertAlmostEqual(profile.score, 1.23)
        self.assertAlmostEqual(profile.pipe_heat_transfer_multiplier, 0.65)
        self.assertAlmostEqual(unit_parameters.envelope_u_w_m2_k, 1.8)
        self.assertAlmostEqual(unit_parameters.roof_vent.roof_to_floor_area_ratio, 0.144)
        self.assertAlmostEqual(unit_parameters.roof_vent.discharge_coefficient, 0.72)
        self.assertAlmostEqual(unit_parameters.co2_ventilation_exchange_multiplier, 1.4)
        self.assertAlmostEqual(unit_parameters.co2_local_mixing.local_volume_fraction, 0.25)
        self.assertAlmostEqual(unit_parameters.co2_local_mixing.injection_capture_fraction, 0.7)
        self.assertAlmostEqual(profile.co2_sensor_global_weight, 0.2)
        self.assertTrue(project.envelope.cover_condensation_enabled)
        self.assertAlmostEqual(unit_parameters.cover_condensation.area_fraction, 0.75)
        self.assertAlmostEqual(unit_parameters.cover_condensation.time_constant_s, 1200.0)
        self.assertTrue(profile.dynamic_condensation_enabled)
        self.assertAlmostEqual(profile.cover_condensation_heat_exchange_base_w_m2_k, 3.4)
        self.assertAlmostEqual(project.equipment.effective_co2_injection_capacity_mg_m2_s, 5.5)


if __name__ == "__main__":
    unittest.main()
