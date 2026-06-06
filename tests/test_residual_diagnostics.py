from dataclasses import replace
import tempfile
import unittest
from pathlib import Path

from greenflux.analysis.greenlight_periods import (
    GreenLightPeriodValidation,
    GreenLightPeriodValidationSummary,
    greenlight_period_sufficiency,
)
from greenflux.analysis.greenlight_validation import GreenLightSimulationSample, build_greenlight_project, simulate_greenlight_open_loop
from greenflux.analysis.metrics import RegressionMetrics
from greenflux.analysis.residual_diagnostics import (
    diagnose_residual_input_correlations,
    write_residual_correlation_report,
)
from greenflux.io.calibration_data import CalibrationClimateRecord


def _record(index: int, lighting: float) -> CalibrationClimateRecord:
    return CalibrationClimateRecord(
        time_s=300.0 * index,
        timestamp=None,
        source="greenlight:HPS",
        outside_temperature_c=8.0 + 0.1 * index,
        outside_relative_humidity_percent=70.0,
        global_radiation_w_m2=lighting * 2.0,
        wind_speed_m_s=3.0,
        indoor_temperature_c=22.0,
        indoor_relative_humidity_percent=70.0,
        indoor_co2_ppm=650.0,
        lighting_percent=lighting,
        energy_screen_percent=100.0,
        blackout_screen_percent=0.0,
        vent_lee_percent=0.0,
        vent_wind_percent=0.0,
        pipe_grow_temperature_c=35.0,
        pipe_low_temperature_c=45.0,
        co2_injection=1.0 if lighting > 0.0 else 0.0,
    )


def _summary() -> tuple[GreenLightPeriodValidationSummary, tuple[CalibrationClimateRecord, ...]]:
    light_pattern = (0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0)
    records = tuple(_record(index, lighting) for index, lighting in enumerate(light_pattern))
    base = simulate_greenlight_open_loop(records, installation="HPS")
    samples = []
    simulated_temperature = 20.0
    measured_temperature = 20.0
    for index, lighting in enumerate(light_pattern):
        if index > 0:
            simulated_temperature += 0.05
            measured_temperature += 0.05 + lighting * 0.01
        samples.append(
            GreenLightSimulationSample(
                time_s=300.0 * index,
                measured_air_temperature_c=measured_temperature,
                simulated_air_temperature_c=simulated_temperature,
                measured_relative_humidity_percent=70.0,
                simulated_relative_humidity_percent=69.0,
                measured_vapour_pressure_pa=1900.0 + index,
                simulated_vapour_pressure_pa=1898.0,
                measured_co2_ppm=650.0 + index,
                simulated_co2_ppm=645.0,
                simulated_global_co2_ppm=645.0,
                roof_opening=0.0,
                screen_closure=1.0,
                lighting_power_w_m2=lighting,
                heating_power_w_m2=20.0,
                measured_co2_injection_signal=1.0 if lighting > 0.0 else 0.0,
                co2_injection_mg_m2_s=lighting * 0.1,
                vapour_condensation_kg_m2_s=1.0e-6,
                crop_lai=1.0 + index * 0.01,
                crop_transpiration_kg_m2_s=lighting * 1.0e-7,
                crop_co2_exchange_mg_m2_s=-lighting * 0.01,
            )
        )
    samples = tuple(samples)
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
        sufficiency=greenlight_period_sufficiency(result, min_samples=4, min_duration_days=0.01, required_regime_samples={}),
    )
    return (
        GreenLightPeriodValidationSummary(
            installation="HPS",
            period_days=1.0,
            stride_days=1.0,
            evaluated_periods=(period,),
        ),
        records,
    )


class ResidualDiagnosticsTest(unittest.TestCase):
    def test_ranks_known_heat_lighting_correlation(self):
        summary, records = _summary()
        diagnostic = diagnose_residual_input_correlations(
            summary,
            records=records,
            lags_minutes=(0.0,),
            min_samples=4,
        )

        strongest = diagnostic.strongest_correlations(limit=12)
        heat_lighting = [
            item
            for item in strongest
            if item.residual == "heat_correction_w_m2"
            and item.input_signal in {"global_radiation_w_m2", "lighting_percent", "lighting_power_w_m2"}
        ]
        self.assertTrue(heat_lighting)
        self.assertGreater(heat_lighting[0].correlation, 0.99)
        self.assertTrue(diagnostic.regime_summaries)

    def test_writes_outputs(self):
        summary, records = _summary()
        diagnostic = diagnose_residual_input_correlations(summary, records=records, lags_minutes=(0.0,), min_samples=4)

        with tempfile.TemporaryDirectory() as directory:
            json_path, report_path = write_residual_correlation_report(diagnostic, Path(directory))

            self.assertTrue(json_path.exists())
            self.assertTrue(report_path.exists())
            self.assertIn("Strongest Correlations", report_path.read_text(encoding="utf-8"))

    def test_validates_min_samples_and_lags(self):
        summary, records = _summary()

        with self.assertRaises(ValueError):
            diagnose_residual_input_correlations(summary, records=records, min_samples=2)
        with self.assertRaises(ValueError):
            diagnose_residual_input_correlations(summary, records=records, lags_minutes=(-5.0,))


if __name__ == "__main__":
    unittest.main()
