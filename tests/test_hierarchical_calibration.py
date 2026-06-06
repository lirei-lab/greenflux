import tempfile
import unittest
from pathlib import Path

from greenflux.analysis.hierarchical_calibration import (
    HierarchicalCalibrationAssessment,
    HierarchicalCalibrationCheck,
    HierarchicalCalibrationLayer,
    crop_phase_holdout_layer,
    resource_fit_layer,
    resource_window_layer,
    write_hierarchical_calibration_outputs,
)
from greenflux.analysis.crop_statistics import CropPhaseStatistics
from greenflux.analysis.resource_statistics import ResourceMacroStatistics, compare_resource_macro_statistics


def _resource_stats(*, heat: float, electricity: float, co2: float, irrigation: float, drain: float) -> ResourceMacroStatistics:
    return ResourceMacroStatistics(
        record_count=2,
        duration_days=2.0,
        heat_kwh_m2=heat,
        electricity_high_kwh_m2=electricity,
        electricity_low_kwh_m2=0.0,
        electricity_total_kwh_m2=electricity,
        co2_kg_m2=co2,
        irrigation_l_m2=irrigation,
        drain_l_m2=drain,
        drain_fraction=drain / irrigation,
        heat_daily_kwh_m2=heat / 2.0,
        electricity_daily_kwh_m2=electricity / 2.0,
        co2_daily_kg_m2=co2 / 2.0,
        irrigation_daily_l_m2=irrigation / 2.0,
        drain_daily_l_m2=drain / 2.0,
    )


def _check(name: str, value: float, limit: float, *, comparator: str = "<=") -> HierarchicalCalibrationCheck:
    passed = value <= limit if comparator == "<=" else value >= limit
    return HierarchicalCalibrationCheck(
        name=name,
        value=value,
        limit=limit,
        comparator=comparator,
        passed=passed,
    )


class HierarchicalCalibrationTest(unittest.TestCase):
    def test_accepts_when_all_blocking_layers_pass(self):
        assessment = HierarchicalCalibrationAssessment(
            model_id="greenflux_test",
            layers=(
                HierarchicalCalibrationLayer(
                    name="climate_short_replay",
                    role="24 h climate dynamics",
                    horizon_days=1.0,
                    checks=(_check("temperature_rmse", 2.0, 3.0),),
                ),
                resource_window_layer(
                    horizon_days=7.0,
                    checks=(_check("energy_bias_fraction", 0.08, 0.15),),
                ),
                HierarchicalCalibrationLayer(
                    name="crop_cycle_macro",
                    role="full crop cycle",
                    horizon_days=100.0,
                    checks=(_check("net_photosynthesis", 2.0, 0.0, comparator=">="),),
                ),
            ),
        )

        self.assertTrue(assessment.accepted)
        self.assertEqual(assessment.decision, "accepted_for_declared_hierarchy")
        self.assertEqual(assessment.failed_layers, ())

    def test_rejects_when_blocking_crop_cycle_layer_fails(self):
        crop_layer = HierarchicalCalibrationLayer(
            name="crop_cycle_macro",
            role="full crop cycle",
            horizon_days=100.0,
            checks=(_check("mean_water_stress", 0.25, 0.5, comparator=">="),),
        )

        assessment = HierarchicalCalibrationAssessment(
            model_id="greenflux_test",
            layers=(
                HierarchicalCalibrationLayer(
                    name="climate_short_replay",
                    role="24 h climate dynamics",
                    horizon_days=1.0,
                    checks=(_check("temperature_rmse", 2.0, 3.0),),
                ),
                crop_layer,
            ),
        )

        self.assertFalse(assessment.accepted)
        self.assertEqual(assessment.failed_layers, (crop_layer,))
        self.assertGreater(assessment.score, 0.0)

    def test_non_blocking_diagnostic_layer_does_not_reject(self):
        assessment = HierarchicalCalibrationAssessment(
            model_id="greenflux_test",
            layers=(
                HierarchicalCalibrationLayer(
                    name="climate_short_replay",
                    role="24 h climate dynamics",
                    horizon_days=1.0,
                    checks=(_check("temperature_rmse", 2.0, 3.0),),
                ),
                HierarchicalCalibrationLayer(
                    name="week_drift_diagnostic",
                    role="multi-day drift diagnosis",
                    horizon_days=7.0,
                    checks=(_check("temperature_drift", 8.0, 3.0),),
                    blocking=False,
                ),
            ),
        )

        self.assertTrue(assessment.accepted)
        self.assertGreater(assessment.score, 0.0)

    def test_crop_phase_holdout_layer_checks_each_phase(self):
        layer = crop_phase_holdout_layer(
            (
                CropPhaseStatistics(
                    name="vegetative",
                    start_day=0.0,
                    end_day=20.0,
                    interval_count=20,
                    duration_days=20.0,
                    mean_lai=1.4,
                    harvested_dry_kg_m2=0.0,
                    net_photosynthesis_kg_m2=0.5,
                    respiration_kg_m2=0.1,
                    fruit_growth_kg_m2=0.05,
                    crop_co2_exchange_kg_m2=0.6,
                    mean_par_umol_m2_s=250.0,
                    mean_co2_umol_mol=700.0,
                    mean_temperature_c=21.0,
                    mean_water_stress=0.9,
                ),
                CropPhaseStatistics(
                    name="stress_holdout",
                    start_day=20.0,
                    end_day=40.0,
                    interval_count=20,
                    duration_days=20.0,
                    mean_lai=2.0,
                    harvested_dry_kg_m2=0.1,
                    net_photosynthesis_kg_m2=0.4,
                    respiration_kg_m2=0.1,
                    fruit_growth_kg_m2=0.2,
                    crop_co2_exchange_kg_m2=0.5,
                    mean_par_umol_m2_s=260.0,
                    mean_co2_umol_mol=720.0,
                    mean_temperature_c=22.0,
                    mean_water_stress=0.2,
                ),
            ),
            min_phase_mean_water_stress=0.4,
        )

        self.assertFalse(layer.accepted)
        self.assertEqual(layer.failed_checks[0].name, "stress_holdout.mean_water_stress")

    def test_resource_fit_layer_wraps_comparison_assessment(self):
        comparison = compare_resource_macro_statistics(
            _resource_stats(heat=5.0, electricity=3.0, co2=0.05, irrigation=10.0, drain=1.5),
            _resource_stats(heat=5.2, electricity=3.1, co2=0.052, irrigation=10.2, drain=1.6),
        )

        layer = resource_fit_layer(comparison)

        self.assertTrue(layer.accepted)
        self.assertEqual(layer.name, "resource_fit")
        self.assertEqual(layer.role, "measured-vs-simulated resource fit")

    def test_writes_outputs(self):
        assessment = HierarchicalCalibrationAssessment(
            model_id="greenflux_test",
            layers=(
                HierarchicalCalibrationLayer(
                    name="climate_short_replay",
                    role="24 h climate dynamics",
                    horizon_days=1.0,
                    checks=(_check("temperature_rmse", 2.0, 3.0),),
                ),
            ),
        )

        with tempfile.TemporaryDirectory() as directory:
            json_path, report_path = write_hierarchical_calibration_outputs(assessment, Path(directory))

            self.assertTrue(json_path.exists())
            self.assertTrue(report_path.exists())
            self.assertIn("Hierarchical Calibration Assessment", report_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
