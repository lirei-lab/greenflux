import unittest

from greenflux.controls import (
    PIDController,
    dehumidifier_control,
    window_opening_rh_t_mdot,
    window_opening_t_mdot,
)


class ControlsTest(unittest.TestCase):
    def test_pid_controller_saturates_control_signal(self):
        pid = PIDController(kp=10.0, ti_s=0.0, pv_min=0.0, pv_max=10.0, cs_min=0.0, cs_max=1.0)

        self.assertAlmostEqual(pid.step(process_value=0.0, setpoint=10.0, dt_s=1.0), 1.0)

    def test_window_opening_increases_for_hot_air(self):
        cool = window_opening_t_mdot(
            temperature_air_k=293.15,
            temperature_air_setpoint_k=293.15,
            mass_flow_kg_s=0.1,
        )
        hot = window_opening_t_mdot(
            temperature_air_k=303.15,
            temperature_air_setpoint_k=293.15,
            mass_flow_kg_s=0.1,
        )

        self.assertGreater(hot, cool)

    def test_window_opening_responds_to_high_humidity(self):
        low = window_opening_rh_t_mdot(
            relative_humidity=0.5,
            temperature_air_k=293.15,
            temperature_air_setpoint_k=293.15,
            mass_flow_kg_s=0.1,
        )
        high = window_opening_rh_t_mdot(
            relative_humidity=0.95,
            temperature_air_k=293.15,
            temperature_air_setpoint_k=293.15,
            mass_flow_kg_s=0.1,
        )

        self.assertGreater(high, low)

    def test_dehumidifier_control(self):
        enabled, signal = dehumidifier_control(temperature_air_k=292.0, relative_humidity=0.95)

        self.assertTrue(enabled)
        self.assertGreaterEqual(signal, 0.0)


if __name__ == "__main__":
    unittest.main()
