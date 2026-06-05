import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from greenflux.analysis.crop_calibration import (
    CropCalibrationParameters,
    calibrate_agc_tomato_crop,
    simulate_agc_tomato_crop,
    write_crop_calibration_outputs,
)
from greenflux.io.calibration_data import AGCCropObservationRecord, AGCProductionRecord, AGCTomQualityRecord, CalibrationClimateRecord


def _climate_record(index: int) -> CalibrationClimateRecord:
    return CalibrationClimateRecord(
        time_s=86400.0 * index,
        timestamp=datetime(2020, 1, 1) + timedelta(days=index),
        source="agc_2019:Reference",
        indoor_temperature_c=21.0,
        indoor_co2_ppm=700.0,
        indoor_par_umol_m2_s=450.0,
    )


def _production_record(index: int, fresh_yield_kg_m2: float) -> AGCProductionRecord:
    return AGCProductionRecord(
        time_s=86400.0 * index,
        timestamp=datetime(2020, 1, 1) + timedelta(days=index),
        source="agc_2019:Reference",
        fresh_yield_kg_m2=fresh_yield_kg_m2,
    )


def _crop_observation(index: int, plant_density_m2: float) -> AGCCropObservationRecord:
    return AGCCropObservationRecord(
        time_s=86400.0 * index,
        timestamp=datetime(2020, 1, 1) + timedelta(days=index),
        source="agc_2019:Reference",
        plant_density_m2=plant_density_m2,
    )


class CropCalibrationTest(unittest.TestCase):
    def test_simulates_agc_crop_against_production_samples(self):
        climate = tuple(_climate_record(index) for index in range(5))
        production = (_production_record(2, 0.2), _production_record(4, 0.3))
        crop_observations = (_crop_observation(0, 1.4), _crop_observation(3, 2.0))
        parameters = CropCalibrationParameters(
            lai_max=2.7,
            photosynthesis_multiplier=1.0,
            fruit_growth_multiplier=1.0,
            harvest_time_constant_days=28.0,
        )

        result = simulate_agc_tomato_crop(climate, production, parameters=parameters, crop_observation_records=crop_observations)

        self.assertEqual(result.valid_climate_record_count, 5)
        self.assertEqual(result.production_record_count, 2)
        self.assertEqual(result.crop_observation_record_count, 2)
        self.assertEqual(len(result.samples), 2)
        self.assertAlmostEqual(result.samples[-1].measured_cumulative_fresh_yield_kg_m2, 0.5)
        self.assertIn("fresh_yield_kg_m2", result.metrics)

    def test_simulation_can_resample_climate_for_crop_calibration(self):
        climate = tuple(_climate_record(index) for index in range(5))
        production = (_production_record(4, 0.3),)
        parameters = CropCalibrationParameters(
            lai_max=2.7,
            photosynthesis_multiplier=1.0,
            fruit_growth_multiplier=1.0,
            harvest_time_constant_days=28.0,
        )

        result = simulate_agc_tomato_crop(climate, production, parameters=parameters, climate_step_s=2.0 * 86400.0)

        self.assertLess(result.valid_climate_record_count, len(climate))
        self.assertEqual(result.production_record_count, 1)
        self.assertEqual(result.climate_step_s, 2.0 * 86400.0)

    def test_calibrates_agc_crop_and_writes_artifacts(self):
        climate = tuple(_climate_record(index) for index in range(6))
        production = (_production_record(3, 0.1), _production_record(5, 0.2))
        quality = (
            AGCTomQualityRecord(
                time_s=86400.0,
                timestamp=datetime(2020, 1, 2),
                source="agc_2019:Reference",
                dry_matter_content_percent=9.0,
            ),
        )

        result = calibrate_agc_tomato_crop(
            climate,
            production,
            quality_records=quality,
            candidate_lai_max=(2.7,),
            candidate_photosynthesis_multipliers=(0.75, 1.0),
            candidate_fruit_growth_multipliers=(1.0, 1.25),
            candidate_harvest_time_constant_days=(21.0,),
        )

        self.assertGreaterEqual(result.score, 0.0)
        self.assertAlmostEqual(result.parameters.dry_matter_fraction, 0.09)
        with tempfile.TemporaryDirectory() as directory:
            parameters_path, report_path, csv_path = write_crop_calibration_outputs(result, Path(directory))

            self.assertTrue(parameters_path.exists())
            self.assertTrue(report_path.exists())
            self.assertTrue(csv_path.exists())
            self.assertIn("fruit_growth_multiplier", parameters_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
