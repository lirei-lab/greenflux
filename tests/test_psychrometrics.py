import unittest

from greenflux.equations.psychrometric_backends import coolprop_available, humid_air_state
from greenflux.equations.psychrometrics import (
    derivative_saturated_vapour_pressure,
    relative_humidity_from_vapour_pressure,
    saturated_vapour_pressure,
    water_vapour_pressure,
)


class PsychrometricsTest(unittest.TestCase):
    def test_saturated_vapour_pressure_matches_modelica_formula(self):
        self.assertAlmostEqual(saturated_vapour_pressure(20.0), 2335.6249841555414)

    def test_derivative_saturated_vapour_pressure_matches_modelica_formula(self):
        self.assertAlmostEqual(derivative_saturated_vapour_pressure(20.0), 142.2297861499658)

    def test_water_vapour_pressure_uses_percent_relative_humidity(self):
        self.assertAlmostEqual(water_vapour_pressure(20.0, 50.0), saturated_vapour_pressure(20.0) * 0.5)

    def test_relative_humidity_from_vapour_pressure_returns_fraction(self):
        vp = water_vapour_pressure(20.0, 70.0)
        self.assertAlmostEqual(relative_humidity_from_vapour_pressure(20.0, vp), 0.7)

    def test_psychrometric_functions_are_physical_in_greenhouse_range(self):
        temperatures = [-10, 0, 10, 20, 30, 40]
        pressures = [saturated_vapour_pressure(temperature) for temperature in temperatures]
        self.assertTrue(all(pressure > 0 for pressure in pressures))
        self.assertEqual(pressures, sorted(pressures))
        for temperature in temperatures[1:-1]:
            finite_difference = (
                saturated_vapour_pressure(temperature + 0.01)
                - saturated_vapour_pressure(temperature - 0.01)
            ) / 0.02
            self.assertAlmostEqual(
                derivative_saturated_vapour_pressure(temperature),
                finite_difference,
                delta=0.03,
            )
        for rh in (0.0, 50.0, 100.0):
            vp = water_vapour_pressure(20.0, rh)
            self.assertGreaterEqual(vp, 0.0)
            self.assertLessEqual(vp, saturated_vapour_pressure(20.0))

    def test_humid_air_state_modelica_backend_returns_equipment_quantities(self):
        state = humid_air_state(temperature_c=20.0, relative_humidity_percent=70.0)

        self.assertEqual(state.backend, "modelica")
        self.assertAlmostEqual(state.temperature_k, 293.15)
        self.assertAlmostEqual(state.relative_humidity, 0.7)
        self.assertGreater(state.humidity_ratio_kg_kg_da, 0.0)
        self.assertGreater(state.enthalpy_j_kg_da, 0.0)
        self.assertLessEqual(state.dew_point_k, state.temperature_k)

    def test_humid_air_state_auto_falls_back_without_forcing_dependency(self):
        state = humid_air_state(temperature_c=18.0, relative_humidity_percent=60.0, backend="auto")

        self.assertIn(state.backend, {"modelica", "coolprop"})
        self.assertGreater(state.humidity_ratio_kg_kg_da, 0.0)

    def test_humid_air_state_rejects_invalid_backend_or_inputs(self):
        with self.assertRaises(ValueError):
            humid_air_state(temperature_c=20.0, relative_humidity_percent=50.0, backend="bad")
        with self.assertRaises(ValueError):
            humid_air_state(temperature_c=20.0, relative_humidity_percent=120.0)
        with self.assertRaises(ValueError):
            humid_air_state(temperature_c=20.0, relative_humidity_percent=50.0, pressure_pa=0.0)

    def test_coolprop_backend_when_available(self):
        if not coolprop_available():
            self.skipTest("CoolProp is not installed")

        reference = humid_air_state(temperature_c=20.0, relative_humidity_percent=70.0, backend="modelica")
        state = humid_air_state(temperature_c=20.0, relative_humidity_percent=70.0, backend="coolprop")

        self.assertEqual(state.backend, "coolprop")
        self.assertAlmostEqual(state.humidity_ratio_kg_kg_da, reference.humidity_ratio_kg_kg_da, delta=8.0e-4)
        self.assertLessEqual(state.dew_point_k, state.temperature_k)


if __name__ == "__main__":
    unittest.main()
