from datetime import datetime, timedelta
import tempfile
import unittest
from pathlib import Path

from greenflux.analysis.greenlight_latent_equipment import (
    compare_greenlight_latent_equipment_variants,
    infer_greenlight_regime_humidity_policy,
    write_greenlight_latent_equipment_comparison_outputs,
)
from greenflux.analysis.greenlight_validation import (
    GreenLightCalibrationParameters,
    simulate_greenlight_open_loop,
)
from greenflux.io.calibration_data import CalibrationClimateRecord


def _record(index: int) -> CalibrationClimateRecord:
    lighting = 80.0 if index % 12 < 6 else 0.0
    return CalibrationClimateRecord(
        time_s=300.0 * index,
        timestamp=datetime(2009, 10, 19, 15, 15) + timedelta(minutes=5 * index),
        source="greenlight:HPS",
        outside_temperature_c=10.0 + 0.1 * (index % 4),
        outside_relative_humidity_percent=65.0,
        global_radiation_w_m2=150.0 if lighting else 20.0,
        wind_speed_m_s=2.0,
        indoor_temperature_c=22.0 + 0.2 * (index % 3),
        indoor_relative_humidity_percent=72.0 + (8.0 if index % 10 == 0 else 0.0),
        indoor_co2_ppm=650.0 + 20.0 * (index % 5),
        lighting_percent=lighting,
        energy_screen_percent=70.0 if not lighting else 10.0,
        blackout_screen_percent=0.0,
        vent_lee_percent=5.0 + (5.0 if index % 8 == 0 else 0.0),
        vent_wind_percent=5.0,
        pipe_grow_temperature_c=35.0,
        pipe_low_temperature_c=45.0,
        co2_injection=1.0 if index % 4 == 0 else 0.0,
    )


class GreenLightLatentEquipmentTest(unittest.TestCase):
    def test_infers_regime_humidity_policy(self):
        records = tuple(_record(index) for index in range(12))
        result = simulate_greenlight_open_loop(records, installation="HPS")

        policy = infer_greenlight_regime_humidity_policy((result,))

        self.assertGreater(policy.dehumidifier_capacity_kg_m2_s, 0.0)
        self.assertGreater(policy.fogging_capacity_kg_m2_s, 0.0)
        self.assertIn("all", policy.controls_by_regime)
        schedule = policy.schedule_for_records(records)
        self.assertEqual(len(schedule), len(records) - 1)

    def test_compares_latent_equipment_variants(self):
        records = tuple(_record(index) for index in range(48))
        parameters = GreenLightCalibrationParameters(
            pipe_heat_transfer_multiplier=1.0,
            effective_envelope_u_w_m2_k=4.0,
            ventilation_opening_scale=1.0,
            co2_injection_duty_factor=0.5,
            condensation_multiplier=0.5,
        )

        comparison = compare_greenlight_latent_equipment_variants(
            records,
            parameters,
            installation="HPS",
            period_days=0.02,
            stride_days=0.02,
            max_periods=4,
            train_fraction=0.5,
            required_regime_samples={},
        )

        self.assertEqual(comparison.train_period_count, 2)
        self.assertEqual(comparison.validation_period_count, 2)
        self.assertEqual(len(comparison.variants), 5)
        self.assertIsNotNone(comparison.best_validation_variant)
        with tempfile.TemporaryDirectory() as directory:
            json_path, report_path = write_greenlight_latent_equipment_comparison_outputs(comparison, Path(directory))
            self.assertTrue(json_path.exists())
            self.assertTrue(report_path.exists())
            self.assertIn("Latent Equipment", report_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
