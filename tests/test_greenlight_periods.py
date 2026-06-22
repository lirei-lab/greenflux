"""Tests for ivp_options passthrough on validate_greenlight_periods."""

import importlib.util
import unittest
from datetime import datetime, timedelta

import greenflux.analysis.greenlight_periods as greenlight_periods
from greenflux.analysis.greenlight_validation import GreenLightCalibrationParameters
from greenflux.analysis.greenlight_periods import validate_greenlight_periods
from greenflux.io.calibration_data import CalibrationClimateRecord
from greenflux.simulators.scipy import ScipyIVPOptions


def _record(index: int) -> CalibrationClimateRecord:
    return CalibrationClimateRecord(
        time_s=300.0 * index,
        timestamp=datetime(2009, 10, 19, 15, 15) + timedelta(minutes=5 * index),
        source="greenlight:HPS",
        outside_temperature_c=10.0,
        outside_relative_humidity_percent=60.0,
        global_radiation_w_m2=100.0,
        wind_speed_m_s=3.0,
        indoor_temperature_c=22.0,
        indoor_relative_humidity_percent=70.0,
        indoor_co2_ppm=650.0,
        lighting_percent=50.0,
        energy_screen_percent=20.0,
        blackout_screen_percent=0.0,
        vent_lee_percent=5.0,
        vent_wind_percent=5.0,
        pipe_grow_temperature_c=35.0,
        pipe_low_temperature_c=45.0,
        co2_injection=1.0,
    )


def _parameters() -> GreenLightCalibrationParameters:
    return GreenLightCalibrationParameters(
        pipe_heat_transfer_multiplier=1.0,
        effective_envelope_u_w_m2_k=2.0,
        ventilation_opening_scale=1.0,
        co2_injection_duty_factor=1.0,
        condensation_multiplier=0.0,
    )


class ValidateGreenlightPeriodsPassthroughTest(unittest.TestCase):
    def test_none_ivp_options_is_inert(self):
        records = tuple(_record(index) for index in range(7))
        summary = validate_greenlight_periods(
            records,
            _parameters(),
            installation="HPS",
            period_days=900.0 / 86400.0,
            stride_days=900.0 / 86400.0,
            max_periods=2,
            required_regime_samples={"co2_injection_on": 1},
            ivp_options=None,
        )

        self.assertEqual(summary.installation, "HPS")
        self.assertGreaterEqual(len(summary.evaluated_periods), 1)

    def test_ivp_options_is_passed_through_identity_equal(self):
        records = tuple(_record(index) for index in range(7))
        sentinel = ScipyIVPOptions(method="RK45", relative_tolerance=1e-6, absolute_tolerance=1e-9)
        seen: list[object] = []
        original = greenlight_periods.simulate_greenlight_open_loop

        def _spy(*args, ivp_options=None, **kwargs):
            seen.append(ivp_options)
            return original(*args, ivp_options=None, **kwargs)

        greenlight_periods.simulate_greenlight_open_loop = _spy
        try:
            validate_greenlight_periods(
                records,
                _parameters(),
                installation="HPS",
                period_days=900.0 / 86400.0,
                stride_days=900.0 / 86400.0,
                max_periods=2,
                required_regime_samples={"co2_injection_on": 1},
                ivp_options=sentinel,
            )
        finally:
            greenlight_periods.simulate_greenlight_open_loop = original

        self.assertTrue(seen, "replay was never called")
        for observed in seen:
            self.assertIs(observed, sentinel)

    @unittest.skipIf(
        importlib.util.find_spec("scipy") is None,
        "scipy is not installed",
    )
    def test_ivp_options_runs_through_replay(self):
        records = tuple(_record(index) for index in range(7))
        summary = validate_greenlight_periods(
            records,
            _parameters(),
            installation="HPS",
            period_days=900.0 / 86400.0,
            stride_days=900.0 / 86400.0,
            max_periods=2,
            required_regime_samples={"co2_injection_on": 1},
            ivp_options=ScipyIVPOptions(method="RK45", relative_tolerance=1e-6, absolute_tolerance=1e-9),
        )

        self.assertGreaterEqual(len(summary.evaluated_periods), 1)


if __name__ == "__main__":
    unittest.main()
