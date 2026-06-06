import math
import tempfile
import unittest
from pathlib import Path

from greenflux.analysis.crop_statistics import (
    CropDriverSample,
    CropMacroThresholds,
    CropPhaseWindow,
    analyze_crop_driver_variation,
    assess_crop_macro_statistics,
    simulate_crop_drivers,
    summarize_crop_phases,
    write_crop_statistics_outputs,
)


def _driver_samples(days: int = 7, step_hours: float = 1.0) -> tuple[CropDriverSample, ...]:
    samples = []
    step_s = step_hours * 3600.0
    count = int(days * 24 / step_hours) + 1
    for index in range(count):
        time_s = index * step_s
        hour = (time_s / 3600.0) % 24.0
        daylight = max(0.0, math.sin(math.pi * (hour - 6.0) / 12.0))
        par = 850.0 * daylight
        temperature = 20.0 + 3.0 * daylight
        co2 = 700.0 + 120.0 * daylight
        samples.append(
            CropDriverSample(
                time_s=time_s,
                par_umol_m2_s=par,
                co2_umol_mol=co2,
                temperature_c=temperature,
                water_stress=0.95,
            )
        )
    return tuple(samples)


class CropStatisticsTest(unittest.TestCase):
    def test_simulates_crop_drivers_and_reports_macro_statistics(self):
        summary = simulate_crop_drivers(_driver_samples(days=10))
        stats = summary.statistics

        self.assertEqual(stats.sample_count, 241)
        self.assertEqual(stats.interval_count, 240)
        self.assertAlmostEqual(stats.duration_days, 10.0)
        self.assertGreater(stats.net_photosynthesis_kg_m2, 0.0)
        self.assertGreater(stats.crop_co2_exchange_kg_m2, 0.0)
        self.assertGreater(stats.mean_par_umol_m2_s, 0.0)
        self.assertGreaterEqual(stats.final_lai, 0.0)
        self.assertLessEqual(stats.mean_water_stress, 1.0)

    def test_assessment_flags_macro_data_generator_readiness(self):
        summary = simulate_crop_drivers(_driver_samples(days=3))
        assessment = assess_crop_macro_statistics(
            summary.statistics,
            thresholds=CropMacroThresholds(min_samples=24, min_duration_days=1.0),
        )

        self.assertTrue(assessment.accepted)
        self.assertTrue(all(check.passed for check in assessment.checks))

    def test_driver_variation_attribution_identifies_par_signal(self):
        analysis = analyze_crop_driver_variation(
            _driver_samples(days=7),
            target="net_photosynthesis_kg_m2",
        )
        ranked = analysis.ranked_variations
        shares = sum(variation.contribution_share for variation in ranked)
        par = next(variation for variation in ranked if variation.driver == "par")

        self.assertAlmostEqual(shares, 1.0)
        self.assertGreater(par.absolute_contribution, 0.0)
        self.assertEqual(ranked[0].driver, "par")

    def test_water_stress_variation_contributes_when_it_changes(self):
        samples = tuple(
            CropDriverSample(
                time_s=sample.time_s,
                par_umol_m2_s=sample.par_umol_m2_s,
                co2_umol_mol=sample.co2_umol_mol,
                temperature_c=sample.temperature_c,
                water_stress=0.55 if (sample.time_s / 86400.0) >= 3.0 else 1.0,
            )
            for sample in _driver_samples(days=7)
        )

        analysis = analyze_crop_driver_variation(
            samples,
            target="net_photosynthesis_kg_m2",
        )
        water = next(variation for variation in analysis.variations if variation.driver == "water_stress")

        self.assertGreater(water.absolute_contribution, 0.0)
        self.assertGreater(water.std_value, 0.0)

    def test_summarizes_crop_phases_from_continuous_run(self):
        summary = simulate_crop_drivers(_driver_samples(days=12))
        phases = summarize_crop_phases(
            summary,
            (
                CropPhaseWindow("vegetative", 0.0, 4.0),
                CropPhaseWindow("fruit_load", 4.0, 8.0),
                CropPhaseWindow("harvest_onset", 8.0, 12.0),
            ),
        )

        self.assertEqual(tuple(phase.name for phase in phases), ("vegetative", "fruit_load", "harvest_onset"))
        self.assertTrue(all(phase.duration_days == 4.0 for phase in phases))
        self.assertGreater(phases[0].net_photosynthesis_kg_m2, 0.0)
        self.assertGreater(phases[1].fruit_growth_kg_m2, 0.0)

    def test_writes_crop_statistics_outputs(self):
        analysis = analyze_crop_driver_variation(_driver_samples(days=2), target="net_photosynthesis_kg_m2")

        with tempfile.TemporaryDirectory() as directory:
            json_path, report_path, csv_path = write_crop_statistics_outputs(analysis, Path(directory))

            self.assertTrue(json_path.exists())
            self.assertTrue(report_path.exists())
            self.assertTrue(csv_path.exists())
            self.assertIn("Crop Macro Statistics", report_path.read_text(encoding="utf-8"))

    def test_rejects_invalid_driver_samples(self):
        with self.assertRaises(ValueError):
            simulate_crop_drivers((CropDriverSample(0.0, 0.0, 400.0, 20.0),))
        with self.assertRaises(ValueError):
            simulate_crop_drivers(
                (
                    CropDriverSample(0.0, 0.0, 400.0, 20.0),
                    CropDriverSample(60.0, 0.0, 400.0, 20.0, water_stress=1.2),
                )
            )


if __name__ == "__main__":
    unittest.main()
