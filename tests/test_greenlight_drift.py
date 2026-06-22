"""Tests for the explicit-vs-IVP OOS drift comparator (CAL-02)."""

import importlib.util
import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import greenflux.analysis.greenlight_validation as greenlight_validation
from greenflux.analysis.greenlight_validation import (
    GreenLightCalibrationParameters,
    GreenLightIVPDriftCheck,
    IVP_DRIFT_RMSE_REL_TOL,
    greenlight_ivp_drift_check,
)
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


class GreenLightIVPDriftCheckTest(unittest.TestCase):
    def test_constant_documents_cal02_threshold(self):
        self.assertEqual(IVP_DRIFT_RMSE_REL_TOL, 1.15)

    def test_returns_frozen_result_with_computed_gate(self):
        records = tuple(_record(index) for index in range(24))
        result = greenlight_ivp_drift_check(
            records,
            _parameters(),
            installation="HPS",
            ivp_options=None,
            period_days=900.0 / 86400.0,
            stride_days=900.0 / 86400.0,
            max_periods=4,
        )

        self.assertIsInstance(result, GreenLightIVPDriftCheck)
        # ivp_options=None on both arms -> identical RMSEs -> ratio 1.0 -> gate True.
        for variable, ratio in result.ratio.items():
            expected = result.ivp_oos_rmse[variable] <= IVP_DRIFT_RMSE_REL_TOL * result.explicit_oos_rmse[variable]
            self.assertEqual(ratio <= IVP_DRIFT_RMSE_REL_TOL, expected)
        self.assertEqual(
            result.within_115pct,
            all(
                result.ivp_oos_rmse[name] <= IVP_DRIFT_RMSE_REL_TOL * result.explicit_oos_rmse[name]
                for name in result.explicit_oos_rmse
            ),
        )

    def test_makes_exactly_two_replay_passes_over_same_split(self):
        from greenflux.analysis.greenlight_periods import split_greenlight_records_into_periods

        records = tuple(_record(index) for index in range(24))
        period_days = 900.0 / 86400.0
        oos_period_count = (
            len(
                split_greenlight_records_into_periods(
                    records, period_days=period_days, stride_days=period_days, max_periods=4
                )
            )
            - 1
        )

        call_count = 0
        original = greenlight_validation.simulate_greenlight_open_loop

        def _spy(*args, ivp_options=None, **kwargs):
            nonlocal call_count
            call_count += 1
            return original(*args, ivp_options=None, **kwargs)

        greenlight_validation.simulate_greenlight_open_loop = _spy
        try:
            greenlight_ivp_drift_check(
                records,
                _parameters(),
                installation="HPS",
                ivp_options=None,
                period_days=period_days,
                stride_days=period_days,
                max_periods=4,
            )
        finally:
            greenlight_validation.simulate_greenlight_open_loop = original

        # Exactly two passes (explicit arm + IVP arm) over the same OOS period split.
        self.assertEqual(call_count, 2 * oos_period_count)

    @unittest.skipIf(importlib.util.find_spec("scipy") is None, "scipy is not installed")
    def test_runs_with_real_ivp_arm(self):
        records = tuple(_record(index) for index in range(24))
        result = greenlight_ivp_drift_check(
            records,
            _parameters(),
            installation="HPS",
            ivp_options=ScipyIVPOptions(method="RK45", relative_tolerance=1e-6, absolute_tolerance=1e-9),
            period_days=900.0 / 86400.0,
            stride_days=900.0 / 86400.0,
            max_periods=4,
        )

        self.assertIsInstance(result.within_115pct, bool)
        self.assertEqual(set(result.explicit_oos_rmse), set(result.ivp_oos_rmse))


_DRIFT_ARTIFACT = Path("outputs/calibration/ivp_drift_check.json")


class GreenLightDriftArtifactGateTest(unittest.TestCase):
    """Real-data CAL-02 gate: assert the committed drift artifact passes 115% on both installations.

    Skips when the artifact is absent so the suite stays green before the drift
    runner (examples/run_ivp_drift_check.py) has produced and committed it.
    """

    @unittest.skipUnless(_DRIFT_ARTIFACT.is_file(), f"{_DRIFT_ARTIFACT} not present")
    def test_committed_artifact_passes_115pct_gate_for_both_installations(self):
        payload = json.loads(_DRIFT_ARTIFACT.read_text(encoding="utf-8"))
        for installation in ("HPS", "LED"):
            self.assertIn(installation, payload)
            block = payload[installation]
            for key in ("explicit_oos_rmse", "ivp_oos_rmse", "ratio", "within_115pct"):
                self.assertIn(key, block)
            self.assertTrue(
                block["within_115pct"],
                msg=f"{installation} drift gate failed (within_115pct false): ratio={block['ratio']}",
            )


if __name__ == "__main__":
    unittest.main()
