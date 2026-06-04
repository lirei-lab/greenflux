import unittest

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


if __name__ == "__main__":
    unittest.main()
