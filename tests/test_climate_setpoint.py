import unittest

from greenflux.constants import celsius_to_kelvin
from greenflux.control.climate_setpoint import (
    ConstantHumiditySetpoint,
    ConstantVentilationSetpoint,
    DayNightVentilationSetpoint,
)


class ClimateSetpointTest(unittest.TestCase):
    def test_constant_ventilation_setpoint(self):
        sp = ConstantVentilationSetpoint(temperature_k=celsius_to_kelvin(24.0))
        self.assertAlmostEqual(sp.setpoint_k(0.0), celsius_to_kelvin(24.0))
        self.assertAlmostEqual(sp.setpoint_k(9999.0), celsius_to_kelvin(24.0))

    def test_day_night_ventilation_setpoint(self):
        sp = DayNightVentilationSetpoint(
            day_temperature_k=celsius_to_kelvin(24.0),
            night_temperature_k=celsius_to_kelvin(20.0),
            day_start_s=6 * 3600,
            day_end_s=20 * 3600,
        )
        self.assertAlmostEqual(sp.setpoint_k(12 * 3600), celsius_to_kelvin(24.0))
        self.assertAlmostEqual(sp.setpoint_k(2 * 3600), celsius_to_kelvin(20.0))

    def test_constant_humidity_setpoint(self):
        sp = ConstantHumiditySetpoint(relative_humidity_percent=85.0)
        self.assertEqual(sp.setpoint_percent(0.0), 85.0)


if __name__ == "__main__":
    unittest.main()
