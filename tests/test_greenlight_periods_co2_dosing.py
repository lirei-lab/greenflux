"""``validate_greenlight_periods`` threads the CO2 setpoint dosing gain.

Regression guard for the reliability-gate blind spot: the period-validation
primitive used by the recalibration reliability assessment historically ran the
replay with CO2 setpoint dosing OFF (gain defaulted to 0.0 and was never passed
to ``simulate_greenlight_open_loop``), so the gate measured CO2 in the raw,
structurally-inverted open-loop regime. This test pins that a positive
``co2_setpoint_gain_mg_m2_s_per_ppm`` reaches the replay and lowers the CO2 RMSE.
"""

from dataclasses import replace
from datetime import datetime, timedelta
from statistics import mean
import unittest

from greenflux.analysis.greenlight_periods import validate_greenlight_periods
from greenflux.analysis.greenlight_validation import GreenLightCalibrationParameters
from greenflux.io.calibration_data import CalibrationClimateRecord


def _record(index: int) -> CalibrationClimateRecord:
    # Binary dosing off (co2_injection != 1.0) lets the raw path decay CO2 toward
    # outdoor; setpoint dosing should hold it near the measured 650 ppm.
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
        co2_injection=2.0,
    )


def _parameters() -> GreenLightCalibrationParameters:
    return GreenLightCalibrationParameters(
        pipe_heat_transfer_multiplier=1.0,
        effective_envelope_u_w_m2_k=4.0,
        ventilation_opening_scale=1.0,
        co2_injection_duty_factor=0.2,
        condensation_multiplier=1.0,
    )


class ValidatePeriodsCo2DosingTest(unittest.TestCase):
    def _co2_rmse(self, gain: float) -> tuple[int, float]:
        records = tuple(_record(index) for index in range(20))
        summary = validate_greenlight_periods(
            records,
            _parameters(),
            installation="HPS",
            period_days=0.05,
            stride_days=0.05,
            min_samples=8,
            min_duration_days=0.02,
            co2_setpoint_gain_mg_m2_s_per_ppm=gain,
        )
        periods = summary.evaluated_periods
        rmse = mean(period.result.metrics["co2_ppm"].rmse for period in periods)
        return len(periods), rmse

    def test_setpoint_gain_threads_through_and_lowers_co2_rmse(self):
        undosed_count, undosed_rmse = self._co2_rmse(0.0)
        dosed_count, dosed_rmse = self._co2_rmse(0.05)

        self.assertGreaterEqual(undosed_count, 1)
        self.assertGreaterEqual(dosed_count, 1)
        # Dosing holds simulated CO2 near the measured setpoint; the gain default
        # (0.0) leaves it decaying, so the dosed replay must track measurably better.
        self.assertLess(dosed_rmse, undosed_rmse)


if __name__ == "__main__":
    unittest.main()
