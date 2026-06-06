from datetime import datetime, timedelta
import tempfile
import unittest
from pathlib import Path

from greenflux.analysis.resource_statistics import (
    ResourceFluxSample,
    ResourceMacroThresholds,
    assess_resource_macro_statistics,
    compare_resource_macro_statistics,
    summarize_resource_fluxes,
    summarize_agc_resources,
    write_resource_comparison_outputs,
    write_resource_statistics_outputs,
)
from greenflux.io.calibration_data import AGCResourceRecord


def _record(day: int, *, heat: float, electric: float, co2: float, irrigation: float, drain: float) -> AGCResourceRecord:
    start = datetime(2020, 1, 1)
    timestamp = start + timedelta(days=day)
    return AGCResourceRecord(
        time_s=day * 86400.0,
        timestamp=timestamp,
        source="test",
        heat_kwh_m2=heat,
        electricity_high_kwh_m2=electric,
        electricity_low_kwh_m2=0.0,
        co2_kg_m2=co2,
        irrigation_l_m2=irrigation,
        drain_l_m2=drain,
    )


class ResourceStatisticsTest(unittest.TestCase):
    def test_summarizes_resource_totals_and_efficiencies(self):
        stats = summarize_agc_resources(
            (
                _record(0, heat=2.0, electric=1.0, co2=0.02, irrigation=4.0, drain=0.5),
                _record(1, heat=3.0, electric=2.0, co2=0.03, irrigation=6.0, drain=1.0),
            ),
            fresh_yield_kg_m2=1.0,
        )

        self.assertEqual(stats.record_count, 2)
        self.assertEqual(stats.duration_days, 2.0)
        self.assertEqual(stats.heat_kwh_m2, 5.0)
        self.assertEqual(stats.electricity_total_kwh_m2, 3.0)
        self.assertAlmostEqual(stats.co2_kg_m2, 0.05)
        self.assertEqual(stats.irrigation_l_m2, 10.0)
        self.assertEqual(stats.drain_l_m2, 1.5)
        self.assertAlmostEqual(stats.drain_fraction, 0.15)
        self.assertAlmostEqual(stats.water_use_efficiency_kg_fresh_per_l or 0.0, 0.1)

    def test_assessment_fails_implausible_drain_fraction(self):
        stats = summarize_agc_resources(
            (
                _record(0, heat=2.0, electric=1.0, co2=0.02, irrigation=1.0, drain=1.0),
                _record(1, heat=3.0, electric=2.0, co2=0.03, irrigation=1.0, drain=1.0),
            )
        )

        assessment = assess_resource_macro_statistics(
            stats,
            thresholds=ResourceMacroThresholds(min_records=2, min_duration_days=2.0, max_drain_fraction=0.5),
        )

        self.assertFalse(assessment.accepted)
        self.assertEqual(assessment.failed_checks[0].name, "drain_fraction")

    def test_summarizes_simulated_resource_fluxes(self):
        stats = summarize_resource_fluxes(
            (
                ResourceFluxSample(
                    time_s=0.0,
                    dt_s=3600.0,
                    heat_power_w_m2=1000.0,
                    electric_power_w_m2=500.0,
                    co2_flow_mg_m2_s=1000.0,
                    irrigation_kg_m2_s=1.0 / 3600.0,
                    drain_kg_m2_s=0.25 / 3600.0,
                ),
                ResourceFluxSample(
                    time_s=3600.0,
                    dt_s=3600.0,
                    heat_power_w_m2=2000.0,
                    electric_power_w_m2=500.0,
                    co2_flow_mg_m2_s=0.0,
                    irrigation_kg_m2_s=1.0 / 3600.0,
                    drain_kg_m2_s=0.25 / 3600.0,
                ),
            )
        )

        self.assertAlmostEqual(stats.heat_kwh_m2, 3.0)
        self.assertAlmostEqual(stats.electricity_total_kwh_m2, 1.0)
        self.assertAlmostEqual(stats.co2_kg_m2, 3.6)
        self.assertAlmostEqual(stats.irrigation_l_m2, 2.0)
        self.assertAlmostEqual(stats.drain_l_m2, 0.5)
        self.assertAlmostEqual(stats.drain_fraction, 0.25)

    def test_compares_measured_and_simulated_resource_statistics(self):
        measured = summarize_agc_resources(
            (
                _record(0, heat=2.0, electric=1.0, co2=0.02, irrigation=4.0, drain=0.5),
                _record(1, heat=3.0, electric=2.0, co2=0.03, irrigation=6.0, drain=1.0),
            )
        )
        simulated = summarize_agc_resources(
            (
                _record(0, heat=2.1, electric=1.1, co2=0.021, irrigation=4.1, drain=0.45),
                _record(1, heat=3.1, electric=2.1, co2=0.031, irrigation=6.1, drain=1.05),
            )
        )

        assessment = compare_resource_macro_statistics(measured, simulated)

        self.assertTrue(assessment.accepted)
        self.assertEqual(assessment.failed_checks, ())

    def test_comparison_fails_large_heat_bias(self):
        measured = summarize_agc_resources(
            (
                _record(0, heat=2.0, electric=1.0, co2=0.02, irrigation=4.0, drain=0.5),
                _record(1, heat=3.0, electric=2.0, co2=0.03, irrigation=6.0, drain=1.0),
            )
        )
        simulated = summarize_agc_resources(
            (
                _record(0, heat=8.0, electric=1.0, co2=0.02, irrigation=4.0, drain=0.5),
                _record(1, heat=9.0, electric=2.0, co2=0.03, irrigation=6.0, drain=1.0),
            )
        )

        assessment = compare_resource_macro_statistics(measured, simulated)

        self.assertFalse(assessment.accepted)
        self.assertEqual(assessment.failed_checks[0].name, "heat_bias_fraction")

    def test_writes_outputs(self):
        stats = summarize_agc_resources(
            (
                _record(0, heat=2.0, electric=1.0, co2=0.02, irrigation=4.0, drain=0.5),
                _record(1, heat=3.0, electric=2.0, co2=0.03, irrigation=6.0, drain=1.0),
            )
        )
        assessment = assess_resource_macro_statistics(
            stats,
            thresholds=ResourceMacroThresholds(min_records=2, min_duration_days=2.0),
        )

        with tempfile.TemporaryDirectory() as directory:
            json_path, report_path = write_resource_statistics_outputs(stats, assessment, Path(directory))

            self.assertTrue(json_path.exists())
            self.assertTrue(report_path.exists())
            self.assertIn("Resource Macro Statistics", report_path.read_text(encoding="utf-8"))

    def test_writes_comparison_outputs(self):
        measured = summarize_agc_resources(
            (
                _record(0, heat=2.0, electric=1.0, co2=0.02, irrigation=4.0, drain=0.5),
                _record(1, heat=3.0, electric=2.0, co2=0.03, irrigation=6.0, drain=1.0),
            )
        )
        simulated = summarize_agc_resources(
            (
                _record(0, heat=2.1, electric=1.1, co2=0.021, irrigation=4.1, drain=0.45),
                _record(1, heat=3.1, electric=2.1, co2=0.031, irrigation=6.1, drain=1.05),
            )
        )
        assessment = compare_resource_macro_statistics(measured, simulated)

        with tempfile.TemporaryDirectory() as directory:
            json_path, report_path = write_resource_comparison_outputs(assessment, Path(directory))

            self.assertTrue(json_path.exists())
            self.assertTrue(report_path.exists())
            self.assertIn("Resource Comparison", report_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
