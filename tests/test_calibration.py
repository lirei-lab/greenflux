import unittest

from greenflux.calibration import (
    HARDCODED_COEFFICIENT_AUDIT,
    KNOWN_CALIBRATION_DATA_SOURCES,
    data_sources_by_type,
    data_sources_for_crop,
)
from greenflux.systems.greenhouse_1 import (
    Greenhouse1EmpiricalCoefficients,
    Greenhouse1Parameters,
    build_greenhouse_1_residual_graph,
    simulate_greenhouse_1_full,
)


class CalibrationMetadataTest(unittest.TestCase):
    def test_registry_contains_greenhouse_and_weather_sources(self):
        names = {source.name for source in KNOWN_CALIBRATION_DATA_SOURCES}

        self.assertIn("Autonomous Greenhouse Challenge, Second Edition (2019)", names)
        self.assertIn("GreenLight LED/HPS evaluation data", names)
        self.assertIn("NASA POWER", names)

    def test_registry_can_filter_by_crop_and_type(self):
        tomato_sources = data_sources_for_crop("tomato")
        weather_sources = data_sources_by_type("weather forcing")

        self.assertGreaterEqual(len(tomato_sources), 5)
        self.assertGreaterEqual(len(weather_sources), 2)
        self.assertTrue(any(source.doi for source in tomato_sources))

    def test_hardcoded_audit_marks_remaining_open_items(self):
        open_items = [finding for finding in HARDCODED_COEFFICIENT_AUDIT if finding.status == "open"]

        self.assertTrue(open_items)
        self.assertTrue(any("tomato.py" in finding.path for finding in open_items))

    def test_greenhouse_1_empirical_coefficients_are_exposed_to_residual_graph(self):
        result = simulate_greenhouse_1_full()
        graph = build_greenhouse_1_residual_graph(result.records[101], previous=result.records[100], parameters=result.parameters)

        parameter_names = set(graph.variable_names("parameter"))
        self.assertIn("empirical.vent_temperature_gain", parameter_names)
        self.assertIn("empirical.co2_top_previous_weight", parameter_names)
        self.assertLess(graph.max_abs_residual(), 1.0e-8)

    def test_greenhouse_1_accepts_custom_empirical_coefficients(self):
        baseline = simulate_greenhouse_1_full()
        tuned = simulate_greenhouse_1_full(
            parameters=Greenhouse1Parameters(
                empirical=Greenhouse1EmpiricalCoefficients(
                    solar_par_umol_per_w=1.0,
                    lighting_par_umol_per_w=0.8,
                )
            )
        )

        self.assertNotEqual(baseline.final_record.crop_fruit_mg_m2, tuned.final_record.crop_fruit_mg_m2)


if __name__ == "__main__":
    unittest.main()
