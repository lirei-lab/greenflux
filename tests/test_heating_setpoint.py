import unittest

from greenflux.constants import celsius_to_kelvin
from greenflux.control.heating_setpoint import (
    ConstantSetpoint,
    DayNightSetpoint,
    MeasuredSetpoint,
)


class HeatingSetpointTest(unittest.TestCase):
    def test_constant_setpoint(self):
        sp = ConstantSetpoint(temperature_k=291.0)
        self.assertEqual(sp.setpoint_k(0.0), 291.0)
        self.assertEqual(sp.setpoint_k(50_000.0), 291.0)

    def test_day_night_setpoint_switches(self):
        sp = DayNightSetpoint(
            day_temperature_k=celsius_to_kelvin(20.0),
            night_temperature_k=celsius_to_kelvin(17.0),
            day_start_s=6 * 3600,
            day_end_s=20 * 3600,
        )
        self.assertAlmostEqual(sp.setpoint_k(12 * 3600), celsius_to_kelvin(20.0))  # noon
        self.assertAlmostEqual(sp.setpoint_k(2 * 3600), celsius_to_kelvin(17.0))  # night
        self.assertAlmostEqual(sp.setpoint_k(30 * 3600), celsius_to_kelvin(20.0))  # next day noon

    def test_measured_setpoint_zero_order_hold(self):
        class _Rec:
            def __init__(self, t, c):
                self.time_s = t
                self.indoor_temperature_c = c

        sp = MeasuredSetpoint.from_records([_Rec(0.0, 18.0), _Rec(300.0, 19.0)])
        self.assertAlmostEqual(sp.setpoint_k(0.0), celsius_to_kelvin(18.0))
        self.assertAlmostEqual(sp.setpoint_k(150.0), celsius_to_kelvin(18.0))  # holds
        self.assertAlmostEqual(sp.setpoint_k(300.0), celsius_to_kelvin(19.0))
        self.assertAlmostEqual(sp.setpoint_k(999.0), celsius_to_kelvin(19.0))  # last held

    def test_measured_setpoint_requires_records(self):
        with self.assertRaises(ValueError):
            MeasuredSetpoint.from_records([])


if __name__ == "__main__":
    unittest.main()
