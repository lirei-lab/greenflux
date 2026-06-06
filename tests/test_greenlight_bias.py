from dataclasses import replace
import tempfile
import unittest
from pathlib import Path

from greenflux.analysis.greenlight_bias import (
    diagnose_greenlight_period_bias,
    dominant_greenlight_biases,
    write_greenlight_bias_diagnostics,
)
from greenflux.analysis.greenlight_periods import (
    GreenLightPeriodValidation,
    GreenLightPeriodValidationSummary,
    greenlight_period_sufficiency,
)
from greenflux.analysis.greenlight_validation import GreenLightSimulationSample, build_greenlight_project, simulate_greenlight_open_loop
from greenflux.analysis.metrics import RegressionMetrics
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
        lighting_percent=100.0,
        energy_screen_percent=100.0,
        blackout_screen_percent=0.0,
        vent_lee_percent=0.0,
        vent_wind_percent=0.0,
        pipe_grow_temperature_c=35.0,
        pipe_low_temperature_c=45.0,
        co2_injection=1.0,
    )


def _sample(index: int) -> GreenLightSimulationSample:
    return GreenLightSimulationSample(
        time_s=300.0 * index,
        measured_air_temperature_c=22.0,
        simulated_air_temperature_c=25.0,
        measured_relative_humidity_percent=70.0,
        simulated_relative_humidity_percent=62.0,
        measured_vapour_pressure_pa=1900.0,
        simulated_vapour_pressure_pa=1700.0,
        measured_co2_ppm=650.0,
        simulated_co2_ppm=850.0,
        simulated_global_co2_ppm=850.0,
        roof_opening=0.0,
        screen_closure=1.0,
        lighting_power_w_m2=100.0,
        heating_power_w_m2=40.0,
        measured_co2_injection_signal=1.0,
        co2_injection_mg_m2_s=5.0,
        vapour_condensation_kg_m2_s=1.0e-6,
        crop_lai=1.0,
        crop_transpiration_kg_m2_s=5.0e-5,
    )


def _summary() -> GreenLightPeriodValidationSummary:
    base = simulate_greenlight_open_loop(tuple(_record(index) for index in range(4)), installation="HPS")
    samples = tuple(_sample(index) for index in range(4))
    metrics = {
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
    }
    result = replace(base, project=build_greenlight_project("HPS"), samples=samples, metrics=metrics)
    period = GreenLightPeriodValidation(
        label="period_01",
        start_time_s=samples[0].time_s,
        end_time_s=samples[-1].time_s,
        result=result,
        sufficiency=greenlight_period_sufficiency(result, min_samples=4, min_duration_days=0.005, required_regime_samples={}),
    )
    return GreenLightPeriodValidationSummary(
        installation="HPS",
        period_days=1.0,
        stride_days=1.0,
        evaluated_periods=(period,),
    )


class GreenLightBiasDiagnosticsTest(unittest.TestCase):
    def test_diagnoses_biases_by_regime(self):
        diagnostics = diagnose_greenlight_period_bias(_summary(), min_regime_samples=2)

        self.assertEqual(diagnostics.installation, "HPS")
        all_regime = next(regime for regime in diagnostics.aggregate_regimes if regime.regime == "all")
        self.assertAlmostEqual(all_regime.metrics["air_temperature_c"].bias, 3.0)
        self.assertAlmostEqual(all_regime.metrics["relative_humidity_percent"].bias, -8.0)
        self.assertTrue(any(regime.regime == "screen_closed" for regime in diagnostics.aggregate_regimes))

    def test_ranks_dominant_biases(self):
        diagnostics = diagnose_greenlight_period_bias(_summary(), min_regime_samples=2)
        dominant = dominant_greenlight_biases(diagnostics, limit=3)

        self.assertEqual(len(dominant), 3)
        self.assertGreaterEqual(abs(dominant[0].bias), 3.0)
        self.assertTrue(dominant[0].interpretation)

    def test_writes_outputs(self):
        diagnostics = diagnose_greenlight_period_bias(_summary(), min_regime_samples=2)

        with tempfile.TemporaryDirectory() as directory:
            json_path, report_path = write_greenlight_bias_diagnostics(diagnostics, Path(directory))

            self.assertTrue(json_path.exists())
            self.assertTrue(report_path.exists())
            self.assertIn("Dominant Aggregate Biases", report_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
