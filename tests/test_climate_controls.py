import unittest

from greenflux.controls.climate import (
    IlluminationControl,
    SCClosingValue,
    SCCrack,
    ThermalScreenControl,
    ThermalScreenControl2,
    is_hour_in_window,
    ramp,
    sc_opening_closing,
)


class ClimateControlUtilitiesTest(unittest.TestCase):
    def test_ramp_matches_modelica_piecewise_shape(self):
        self.assertAlmostEqual(ramp(5.0, height=10.0, duration_s=10.0, start_time_s=10.0, offset=2.0), 2.0)
        self.assertAlmostEqual(ramp(15.0, height=10.0, duration_s=10.0, start_time_s=10.0, offset=2.0), 7.0)
        self.assertAlmostEqual(ramp(25.0, height=10.0, duration_s=10.0, start_time_s=10.0, offset=2.0), 12.0)
        self.assertAlmostEqual(ramp(10.0, height=3.0, duration_s=0.0, start_time_s=10.0), 3.0)

    def test_ramp_rejects_negative_duration(self):
        with self.assertRaises(ValueError):
            ramp(0.0, duration_s=-1.0)

    def test_screen_opening_closing_profiles_are_bounded_and_reversible(self):
        self.assertAlmostEqual(sc_opening_closing(0.0, warm_day=True, opening=True), 1.0)
        self.assertAlmostEqual(sc_opening_closing(33.0 * 60.0, warm_day=True, opening=True), 0.0)
        self.assertAlmostEqual(sc_opening_closing(0.0, warm_day=False, opening=True), 1.0)
        self.assertAlmostEqual(sc_opening_closing(53.0 * 60.0, warm_day=False, opening=True), 0.0)
        self.assertAlmostEqual(sc_opening_closing(0.0, warm_day=False, opening=False), 0.0)
        self.assertAlmostEqual(sc_opening_closing(53.0 * 60.0, warm_day=False, opening=False), 1.0)

    def test_sc_closing_value_starts_timer_on_rising_edge(self):
        timer = SCClosingValue(warm_day=True, opening=True)

        self.assertAlmostEqual(timer.step(active=False, time_s=100.0), 0.0)
        self.assertAlmostEqual(timer.step(active=True, time_s=120.0), 1.0)
        self.assertLess(timer.step(active=True, time_s=120.0 + 20.0 * 60.0), 0.9)
        self.assertAlmostEqual(timer.step(active=False, time_s=1500.0), 0.0)
        self.assertAlmostEqual(timer.step(active=True, time_s=2000.0), 1.0)

    def test_sc_crack_outputs_configured_closure_when_active(self):
        crack = SCCrack(sc_value=0.96)

        self.assertAlmostEqual(crack.step(active=False), 0.0)
        self.assertAlmostEqual(crack.step(active=True), 0.96)

    def test_hour_window_supports_midnight_wrap(self):
        self.assertTrue(is_hour_in_window(23.0, 22.0, 6.0))
        self.assertTrue(is_hour_in_window(3.0, 22.0, 6.0))
        self.assertFalse(is_hour_in_window(12.0, 22.0, 6.0))


class IlluminationControlTest(unittest.TestCase):
    def test_illumination_turns_on_after_proving_time_in_light_window(self):
        controller = IlluminationControl(proving_time_s=30.0 * 60.0, minimum_on_time_s=120.0 * 60.0)

        out = controller.step(hour=8.0, par_w_m2=20.0, dt_s=29.0 * 60.0)
        self.assertEqual(out.state, "proving")
        self.assertEqual(out.control_signal, 0.0)

        out = controller.step(hour=8.5, par_w_m2=20.0, dt_s=60.0)
        self.assertEqual(out.state, "on")
        self.assertEqual(out.control_signal, 1.0)
        self.assertGreater(out.par_total_w_m2, 20.0)

    def test_illumination_does_not_start_outside_window(self):
        controller = IlluminationControl()

        out = controller.step(hour=23.0, par_w_m2=0.0, dt_s=3600.0)

        self.assertEqual(out.state, "off")
        self.assertEqual(out.control_signal, 0.0)

    def test_illumination_accumulates_light_and_resets_at_new_day(self):
        controller = IlluminationControl()

        out = controller.step(hour=21.5, par_w_m2=100.0, dt_s=3600.0)
        self.assertAlmostEqual(out.accumulated_par_ws_m2, 360000.0)

        out = controller.step(hour=0.1, par_w_m2=0.0, dt_s=60.0)
        self.assertAlmostEqual(out.accumulated_par_ws_m2, 0.0)

    def test_illumination_daily_limit_prevents_start(self):
        controller = IlluminationControl()
        controller.accumulated_par_ws_m2 = controller.daily_light_limit_ws_m2

        out = controller.step(hour=8.0, par_w_m2=0.0, dt_s=3600.0)

        self.assertEqual(out.state, "off")
        self.assertEqual(out.control_signal, 0.0)

    def test_illumination_turns_off_after_minimum_time_when_par_is_high(self):
        controller = IlluminationControl(proving_time_s=0.0, minimum_on_time_s=120.0 * 60.0)

        controller.step(hour=8.0, par_w_m2=0.0, dt_s=60.0)
        out = controller.step(hour=10.1, par_w_m2=150.0, dt_s=121.0 * 60.0)

        self.assertEqual(out.state, "off")
        self.assertEqual(out.control_signal, 0.0)


class ThermalScreenControlTest(unittest.TestCase):
    def test_thermal_screen_opens_fast_on_warm_day(self):
        controller = ThermalScreenControl()

        out = controller.step(
            t_out_k=290.15,
            t_air_sp_k=293.15,
            sc_usable=1.0,
            r_glob_can_w_m2=100.0,
            rh_air=0.5,
            dt_s=60.0,
        )

        self.assertEqual(out.state, "opening_warm")
        self.assertLess(out.closure_fraction, 1.0)

    def test_thermal_screen_opens_slower_on_cold_day(self):
        controller = ThermalScreenControl()

        out = controller.step(
            t_out_k=285.15,
            t_air_sp_k=293.15,
            sc_usable=1.0,
            r_glob_can_w_m2=100.0,
            rh_air=0.5,
            dt_s=32.0 * 60.0,
        )

        self.assertEqual(out.state, "opening_cold")
        self.assertGreater(out.closure_fraction, 0.0)

    def test_thermal_screen_closes_after_cold_usable_period(self):
        controller = ThermalScreenControl()

        controller.step(
            t_out_k=290.15,
            t_air_sp_k=293.15,
            sc_usable=1.0,
            r_glob_can_w_m2=100.0,
            rh_air=0.5,
            dt_s=33.0 * 60.0,
        )
        out = controller.step(
            t_out_k=285.15,
            t_air_sp_k=293.15,
            sc_usable=1.0,
            r_glob_can_w_m2=0.0,
            rh_air=0.5,
            dt_s=2.0 * 3600.0,
        )

        self.assertEqual(out.state, "closing_cold")
        out = controller.step(
            t_out_k=285.15,
            t_air_sp_k=293.15,
            sc_usable=1.0,
            r_glob_can_w_m2=0.0,
            rh_air=0.5,
            dt_s=60.0,
        )
        self.assertGreater(out.closure_fraction, 0.0)

    def test_thermal_screen_cracks_for_humidity_and_clears_when_dry(self):
        controller = ThermalScreenControl()

        out = controller.step(
            t_out_k=290.15,
            t_air_sp_k=293.15,
            sc_usable=1.0,
            r_glob_can_w_m2=0.0,
            rh_air=0.84,
            dt_s=60.0,
        )
        self.assertEqual(out.state, "crack")
        self.assertAlmostEqual(out.closure_fraction, 0.98)

        out = controller.step(
            t_out_k=290.15,
            t_air_sp_k=293.15,
            sc_usable=1.0,
            r_glob_can_w_m2=0.0,
            rh_air=0.86,
            dt_s=15.0 * 60.0,
        )
        self.assertEqual(out.state, "crack2")
        self.assertAlmostEqual(out.closure_fraction, 0.96)

        out = controller.step(
            t_out_k=290.15,
            t_air_sp_k=293.15,
            sc_usable=1.0,
            r_glob_can_w_m2=0.0,
            rh_air=0.69,
            dt_s=60.0,
        )
        self.assertEqual(out.state, "closed")
        self.assertAlmostEqual(out.closure_fraction, 1.0)


class ThermalScreenControl2Test(unittest.TestCase):
    def test_screen2_cracks_when_closed_for_humidity(self):
        controller = ThermalScreenControl2()

        out = controller.step(
            t_out_k=290.15,
            t_air_k=293.15,
            t_air_sp_k=293.15,
            sc_usable=1.0,
            r_glob_can_w_m2=0.0,
            rh_air=0.90,
            dt_s=60.0,
        )

        self.assertEqual(out.state, "closed")
        self.assertAlmostEqual(out.closure_fraction, 0.96)

    def test_screen2_cracks_when_closed_for_temperature(self):
        controller = ThermalScreenControl2()

        out = controller.step(
            t_out_k=290.15,
            t_air_k=295.0,
            t_air_sp_k=293.15,
            sc_usable=1.0,
            r_glob_can_w_m2=0.0,
            rh_air=0.50,
            dt_s=60.0,
        )

        self.assertEqual(out.state, "closed")
        self.assertAlmostEqual(out.closure_fraction, 0.98)

    def test_screen2_opening_state_overrides_crack(self):
        controller = ThermalScreenControl2()

        out = controller.step(
            t_out_k=290.15,
            t_air_k=296.0,
            t_air_sp_k=293.15,
            sc_usable=1.0,
            r_glob_can_w_m2=100.0,
            rh_air=0.90,
            dt_s=60.0,
        )

        self.assertEqual(out.state, "opening_warm")
        self.assertLess(out.closure_fraction, 1.0)

    def test_thermal_screen_basic_mode_ignores_humidity_crack(self):
        controller = ThermalScreenControl(enable_humidity_crack=False)

        out = controller.step(
            t_out_k=290.15,
            t_air_sp_k=293.15,
            sc_usable=1.0,
            r_glob_can_w_m2=0.0,
            rh_air=0.95,
            dt_s=60.0,
        )

        self.assertEqual(out.state, "closed")
        self.assertAlmostEqual(out.closure_fraction, 1.0)


if __name__ == "__main__":
    unittest.main()
