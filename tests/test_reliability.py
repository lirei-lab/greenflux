from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from greenflux.analysis.greenlight_periods import (
    GreenLightPeriodValidation,
    GreenLightPeriodValidationSummary,
    greenlight_period_sufficiency,
)
from greenflux.analysis.greenlight_validation import (
    GreenLightSimulationSample,
    build_greenlight_project,
    simulate_greenlight_open_loop,
)
from greenflux.analysis.metrics import RegressionMetrics
from greenflux.analysis.reliability import (
    GreenLightReliabilityThresholds,
    assess_greenlight_reliability,
    write_greenlight_reliability_outputs,
)
from greenflux.io.calibration_data import CalibrationClimateRecord


def _record(index: int) -> CalibrationClimateRecord:
    return CalibrationClimateRecord(
        time_s=300.0 * index,
        timestamp=None,
        source="greenlight:HPS",
        outside_temperature_c=10.0,
        outside_relative_humidity_percent=60.0,
        global_radiation_w_m2=100.0,
        wind_speed_m_s=3.0,
        indoor_temperature_c=22.0,
        indoor_relative_humidity_percent=70.0,
        indoor_co2_ppm=650.0,
        lighting_percent=50.0,
        energy_screen_percent=20.0,
        blackout_screen_percent=0.0,
        vent_lee_percent=5.0,
        vent_wind_percent=5.0,
        pipe_grow_temperature_c=35.0,
        pipe_low_temperature_c=45.0,
        co2_injection=1.0,
    )


def _sample(index: int, *, co2_bias_ppm: float = 0.0) -> GreenLightSimulationSample:
    return GreenLightSimulationSample(
        time_s=300.0 * index,
        measured_air_temperature_c=22.0 + 0.1 * index,
        simulated_air_temperature_c=22.1 + 0.1 * index,
        measured_relative_humidity_percent=70.0 - 0.1 * index,
        simulated_relative_humidity_percent=70.2 - 0.1 * index,
        measured_vapour_pressure_pa=1900.0 + 5.0 * index,
        simulated_vapour_pressure_pa=1910.0 + 5.0 * index,
        measured_co2_ppm=650.0 + 2.0 * index,
        simulated_co2_ppm=650.0 + 2.0 * index + co2_bias_ppm,
        simulated_global_co2_ppm=650.0 + 2.0 * index + co2_bias_ppm,
        roof_opening=0.2,
        screen_closure=0.2,
        lighting_power_w_m2=100.0,
        heating_power_w_m2=40.0,
        measured_co2_injection_signal=1.0,
        co2_injection_mg_m2_s=5.0,
        vapour_condensation_kg_m2_s=1.0e-6,
        crop_lai=1.2 + 0.01 * index,
        crop_fruit_g_m2=0.5 * index,
        crop_transpiration_kg_m2_s=5.0e-5,
        crop_co2_exchange_mg_m2_s=-0.2,
    )


def _summary(*, co2_bias_ppm: float = 0.0, period_days: float = 1.0) -> GreenLightPeriodValidationSummary:
    base = simulate_greenlight_open_loop(tuple(_record(index) for index in range(4)), installation="HPS")
    samples = tuple(_sample(index, co2_bias_ppm=co2_bias_ppm) for index in range(4))
    result = replace(
        base,
        project=build_greenlight_project("HPS"),
        samples=samples,
        metrics={
            "air_temperature_c": RegressionMetrics.from_series(
                (sample.measured_air_temperature_c for sample in samples),
                (sample.simulated_air_temperature_c for sample in samples),
            ),
            "relative_humidity_percent": RegressionMetrics.from_series(
                (sample.measured_relative_humidity_percent for sample in samples),
                (sample.simulated_relative_humidity_percent for sample in samples),
            ),
            "vapour_pressure_pa": RegressionMetrics.from_series(
                (sample.measured_vapour_pressure_pa for sample in samples),
                (sample.simulated_vapour_pressure_pa for sample in samples),
            ),
            "co2_ppm": RegressionMetrics.from_series(
                (sample.measured_co2_ppm for sample in samples),
                (sample.simulated_co2_ppm for sample in samples),
            ),
        },
    )
    period = GreenLightPeriodValidation(
        label="period_01",
        start_time_s=samples[0].time_s,
        end_time_s=samples[-1].time_s,
        result=result,
        sufficiency=greenlight_period_sufficiency(
            result,
            min_samples=4,
            min_duration_days=0.005,
            required_regime_samples={},
        ),
    )
    return GreenLightPeriodValidationSummary(
        installation="HPS",
        period_days=period_days,
        stride_days=period_days,
        evaluated_periods=(period,),
    )


class GreenLightReliabilityTest(unittest.TestCase):
    def test_accepts_clean_short_replay_with_plausible_crop(self):
        assessment = assess_greenlight_reliability(_summary())

        self.assertTrue(assessment.accepted)
        self.assertEqual(assessment.decision, "accepted_for_scope")
        self.assertEqual(assessment.failed_checks, ())

    def test_rejects_large_state_error(self):
        assessment = assess_greenlight_reliability(_summary(co2_bias_ppm=500.0))

        self.assertFalse(assessment.accepted)
        self.assertTrue(any(check.name == "mean_co2_rmse" for check in assessment.failed_checks))

    def test_rejects_horizon_beyond_declared_scope(self):
        assessment = assess_greenlight_reliability(_summary(period_days=7.0))

        self.assertFalse(assessment.accepted)
        self.assertTrue(any(check.name == "horizon_days" for check in assessment.failed_checks))

    def test_writes_reliability_artifacts(self):
        assessment = assess_greenlight_reliability(_summary())

        with tempfile.TemporaryDirectory() as directory:
            json_path, report_path = write_greenlight_reliability_outputs(assessment, Path(directory))

            self.assertTrue(json_path.exists())
            self.assertTrue(report_path.exists())
            self.assertIn("accepted_for_scope", report_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
