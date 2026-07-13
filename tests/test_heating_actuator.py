import unittest

from greenflux.control.heating_actuator import HeatingActuator
from greenflux.control.pi_controller import PIControllerParameters, PIControllerState


class HeatingActuatorTest(unittest.TestCase):
    def _actuator(self, **overrides):
        base = dict(
            rated_capacity_w_m2=100.0,
            efficiency=0.9,
            controller=PIControllerParameters(
                proportional_gain=10.0,
                integral_gain=0.0,
                output_max=100.0,
            ),
        )
        base.update(overrides)
        return HeatingActuator(**base)

    def test_delivers_proportional_demand_within_capacity(self):
        actuator = self._actuator()
        step = actuator.demand(
            setpoint_k=293.0,
            air_temperature_k=291.0,  # error 2 K -> demand 20 W/m²
            state=PIControllerState(),
            previous_output_w_m2=0.0,
            dt_s=60.0,
        )
        self.assertAlmostEqual(step.delivered_heat_w_m2, 20.0)
        self.assertAlmostEqual(step.fuel_gas_w_m2, 20.0 / 0.9)
        self.assertFalse(step.saturated)

    def test_no_saturation_above_setpoint(self):
        # Air above setpoint -> heating demand clamps LOW (no heat). That is not
        # under-capacity, so saturated must be False.
        actuator = self._actuator()
        step = actuator.demand(
            setpoint_k=291.0,
            air_temperature_k=295.0,  # 4 K above setpoint -> negative error
            state=PIControllerState(),
            previous_output_w_m2=0.0,
            dt_s=60.0,
        )
        self.assertEqual(step.delivered_heat_w_m2, 0.0)
        self.assertFalse(step.saturated)

    def test_saturates_at_capacity(self):
        actuator = self._actuator(
            rated_capacity_w_m2=10.0,
            controller=PIControllerParameters(
                proportional_gain=10.0,
                integral_gain=0.0,
                output_max=10.0,
            ),
        )
        step = actuator.demand(
            setpoint_k=300.0,
            air_temperature_k=290.0,  # error 10 K -> PI wants 100, clamps to 10
            state=PIControllerState(),
            previous_output_w_m2=10.0,
            dt_s=60.0,
        )
        self.assertEqual(step.delivered_heat_w_m2, 10.0)
        self.assertTrue(step.saturated)

    def test_ramp_limit_bounds_rate_of_change(self):
        actuator = self._actuator(ramp_limit_w_m2_s=0.1)  # max +6 W/m² over 60 s
        step = actuator.demand(
            setpoint_k=300.0,
            air_temperature_k=290.0,  # PI wants 100 W/m²
            state=PIControllerState(),
            previous_output_w_m2=0.0,
            dt_s=60.0,
        )
        self.assertAlmostEqual(step.delivered_heat_w_m2, 6.0)

    def test_negative_capacity_rejected(self):
        with self.assertRaises(ValueError):
            self._actuator(rated_capacity_w_m2=-1.0)

    def test_controller_max_above_capacity_rejected(self):
        with self.assertRaises(ValueError):
            self._actuator(
                controller=PIControllerParameters(
                    proportional_gain=10.0,
                    integral_gain=0.0,
                    output_max=200.0,  # exceeds rated_capacity 100
                )
            )


if __name__ == "__main__":
    unittest.main()
