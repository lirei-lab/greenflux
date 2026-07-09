import unittest

from greenflux.control.pi_controller import (
    PIControllerParameters,
    PIControllerState,
    pi_control_step,
)


class PIControllerTest(unittest.TestCase):
    def _params(self, **overrides):
        base = dict(
            proportional_gain_w_m2_per_k=10.0,
            integral_gain_w_m2_per_k_s=0.1,
            output_max_w_m2=100.0,
        )
        base.update(overrides)
        return PIControllerParameters(**base)

    def test_proportional_plus_integral_below_saturation(self):
        params = self._params()
        step = pi_control_step(
            parameters=params, state=PIControllerState(), error_k=2.0, dt_s=60.0
        )
        # proportional = 10 * 2 = 20 ; integral increment = 0.1 * 2 * 60 = 12
        self.assertAlmostEqual(step.output_w_m2, 32.0)
        self.assertAlmostEqual(step.state.integral_w_m2, 12.0)
        self.assertFalse(step.saturated)

    def test_integral_accumulates_over_steps(self):
        params = self._params()
        first = pi_control_step(
            parameters=params, state=PIControllerState(), error_k=1.0, dt_s=60.0
        )
        second = pi_control_step(
            parameters=params, state=first.state, error_k=1.0, dt_s=60.0
        )
        self.assertAlmostEqual(first.state.integral_w_m2, 6.0)
        self.assertAlmostEqual(second.state.integral_w_m2, 12.0)

    def test_conditional_antiwindup_freezes_integral_when_saturated(self):
        params = self._params()
        state = PIControllerState()
        # Huge sustained positive error keeps the controller pinned at output_max;
        # the integral must NOT accumulate (conditional-integration anti-windup).
        for _ in range(5):
            step = pi_control_step(
                parameters=params, state=state, error_k=50.0, dt_s=60.0
            )
            state = step.state
        self.assertTrue(step.saturated)
        self.assertEqual(step.output_w_m2, 100.0)
        self.assertEqual(step.state.integral_w_m2, 0.0)

    def test_integral_resumes_after_saturation_when_back_in_range(self):
        params = self._params()
        state = PIControllerState()
        # Pin at the upper bound; integral stays frozen at 0 (no windup).
        for _ in range(5):
            state = pi_control_step(
                parameters=params, state=state, error_k=50.0, dt_s=60.0
            ).state
        self.assertEqual(state.integral_w_m2, 0.0)
        # A small in-range error: output leaves saturation and integration resumes
        # immediately (no wound-up integral to bleed off first).
        step = pi_control_step(
            parameters=params, state=state, error_k=1.0, dt_s=60.0
        )
        self.assertFalse(step.saturated)
        self.assertAlmostEqual(step.output_w_m2, 16.0)  # kp*1 + ki*1*60 = 10 + 6
        self.assertAlmostEqual(step.state.integral_w_m2, 6.0)

    def test_low_side_saturation_freezes_integral_over_steps(self):
        params = self._params()
        state = PIControllerState()
        for _ in range(5):
            step = pi_control_step(
                parameters=params, state=state, error_k=-50.0, dt_s=60.0
            )
            state = step.state
        self.assertTrue(step.saturated)
        self.assertEqual(step.output_w_m2, 0.0)
        self.assertEqual(step.state.integral_w_m2, 0.0)

    def test_output_floored_at_min_for_negative_error(self):
        params = self._params()
        step = pi_control_step(
            parameters=params, state=PIControllerState(), error_k=-5.0, dt_s=60.0
        )
        self.assertEqual(step.output_w_m2, 0.0)
        self.assertTrue(step.saturated)

    def test_negative_gain_rejected(self):
        with self.assertRaises(ValueError):
            self._params(proportional_gain_w_m2_per_k=-1.0)
        with self.assertRaises(ValueError):
            self._params(integral_gain_w_m2_per_k_s=-1.0)

    def test_output_bounds_inconsistent_rejected(self):
        with self.assertRaises(ValueError):
            self._params(output_max_w_m2=-1.0)

    def test_nonpositive_dt_rejected(self):
        with self.assertRaises(ValueError):
            pi_control_step(
                parameters=self._params(),
                state=PIControllerState(),
                error_k=1.0,
                dt_s=0.0,
            )

    def test_public_exports_available(self):
        import greenflux.control as control

        for name in (
            "PIControllerParameters",
            "PIControllerState",
            "PIControllerStep",
            "pi_control_step",
            "HeatingActuator",
            "HeatingActuatorStep",
            "ConstantSetpoint",
            "DayNightSetpoint",
            "MeasuredSetpoint",
            "HeatingSetpoint",
        ):
            self.assertTrue(hasattr(control, name), name)


if __name__ == "__main__":
    unittest.main()
