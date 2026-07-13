import unittest

from greenflux.control.co2_actuator import CO2Actuator
from greenflux.control.pi_controller import PIControllerParameters, PIControllerState
from greenflux.equipment.co2 import CO2Tank, FlueGasCO2Source


def _pi(gain=0.01):
    return PIControllerParameters(
        proportional_gain=gain, integral_gain=0.0, output_max=1.0, output_min=0.0
    )


class CO2ActuatorTest(unittest.TestCase):
    def _actuator(self, source=None, **over):
        base = dict(
            controller=_pi(),
            source=source or CO2Tank(capacity_mg_m2_s=1.0),
            ventilation_dose_reduction=1.0,
        )
        base.update(over)
        return CO2Actuator(**base)

    def _demand(self, actuator, **over):
        base = dict(
            co2_setpoint_ppm=800.0,
            current_co2_ppm=400.0,   # 400 ppm below setpoint -> strong demand
            roof_opening=0.0,
            state=PIControllerState(),
            dt_s=300.0,
        )
        base.update(over)
        return actuator.demand(**base)

    def test_doses_toward_setpoint(self):
        step = self._demand(self._actuator())
        self.assertGreater(step.co2_injection_mg_m2_s, 0.0)

    def test_no_dose_at_or_above_setpoint(self):
        step = self._demand(self._actuator(), current_co2_ppm=900.0)  # above setpoint
        self.assertEqual(step.co2_injection_mg_m2_s, 0.0)
        # A low clamp (no dose needed) is NOT under-supply saturation.
        self.assertFalse(step.saturated)

    def test_capacity_limited(self):
        # Huge error saturates the PI at output_max=1 -> dose = full source capacity.
        step = self._demand(self._actuator(), current_co2_ppm=0.0)
        tank = CO2Tank(capacity_mg_m2_s=1.0)
        self.assertAlmostEqual(step.co2_injection_mg_m2_s, tank.dose(1.0).co2_flow_mg_m2_s)
        self.assertTrue(step.saturated)

    def test_ventilation_reduces_dose(self):
        actuator = self._actuator()
        closed = self._demand(actuator, roof_opening=0.0)
        half = self._demand(actuator, roof_opening=0.5)
        full = self._demand(actuator, roof_opening=1.0)
        self.assertGreater(closed.co2_injection_mg_m2_s, half.co2_injection_mg_m2_s)
        self.assertEqual(full.co2_injection_mg_m2_s, 0.0)  # dose_reduction 1.0 * roof 1.0

    def test_flue_gas_reports_fuel_tank_does_not(self):
        flue = self._actuator(
            source=FlueGasCO2Source(co2_yield_mg_j=0.05, max_fuel_power_w_m2=50.0)
        )
        tank = self._actuator(source=CO2Tank(capacity_mg_m2_s=1.0))
        self.assertGreater(self._demand(flue, current_co2_ppm=0.0).fuel_power_w_m2, 0.0)
        self.assertEqual(self._demand(tank, current_co2_ppm=0.0).fuel_power_w_m2, 0.0)

    def test_dose_reduction_out_of_range_rejected(self):
        with self.assertRaises(ValueError):
            self._actuator(ventilation_dose_reduction=1.5)
        with self.assertRaises(ValueError):
            self._actuator(ventilation_dose_reduction=-0.1)


if __name__ == "__main__":
    unittest.main()
