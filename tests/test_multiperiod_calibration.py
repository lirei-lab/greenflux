from dataclasses import replace
from datetime import datetime, timedelta
import importlib.util
import tempfile
import unittest
from pathlib import Path

from greenflux.analysis.greenlight_validation import GreenLightCalibrationParameters
from greenflux.analysis.multiperiod_calibration import (
    GreenLightMultiPeriodObjective,
    _optuna_parameter_groups,
    _optuna_parameters,
    _parameters_from_trial,
    calibrate_greenlight_multi_period,
    write_greenlight_multi_period_calibration_outputs,
)
from greenflux.analysis.optimization import OptunaOptimizationOptions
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


class GreenLightMultiPeriodCalibrationTest(unittest.TestCase):
    def test_scores_period_summary(self):
        records = tuple(_record(index) for index in range(7))
        parameters = GreenLightCalibrationParameters(
            pipe_heat_transfer_multiplier=1.0,
            effective_envelope_u_w_m2_k=2.0,
            ventilation_opening_scale=1.0,
            co2_injection_duty_factor=1.0,
            condensation_multiplier=0.0,
        )

        result = calibrate_greenlight_multi_period(
            records,
            parameters,
            installation="HPS",
            period_days=900.0 / 86400.0,
            stride_days=900.0 / 86400.0,
            max_periods=2,
            rounds=1,
            required_regime_samples={"co2_injection_on": 1},
        )

        self.assertEqual(result.installation, "HPS")
        self.assertGreaterEqual(len(result.period_summary.evaluated_periods), 1)
        self.assertGreaterEqual(result.score, 0.0)
        self.assertIsInstance(result.objective, GreenLightMultiPeriodObjective)
        self.assertGreaterEqual(len(result.score_history), 1)

    def test_writes_outputs(self):
        records = tuple(_record(index) for index in range(7))
        parameters = GreenLightCalibrationParameters(
            pipe_heat_transfer_multiplier=1.0,
            effective_envelope_u_w_m2_k=2.0,
            ventilation_opening_scale=1.0,
            co2_injection_duty_factor=1.0,
            condensation_multiplier=0.0,
        )
        result = calibrate_greenlight_multi_period(
            records,
            parameters,
            installation="HPS",
            period_days=900.0 / 86400.0,
            stride_days=900.0 / 86400.0,
            max_periods=2,
            required_regime_samples={"co2_injection_on": 1},
        )

        with tempfile.TemporaryDirectory() as directory:
            parameters_path, report_path = write_greenlight_multi_period_calibration_outputs(result, Path(directory))

            self.assertTrue(parameters_path.exists())
            self.assertTrue(report_path.exists())
            self.assertIn("reliability", parameters_path.read_text(encoding="utf-8"))
            self.assertIn("Multi-Period", report_path.read_text(encoding="utf-8"))

    def test_rejects_invalid_rounds(self):
        records = tuple(_record(index) for index in range(7))
        parameters = GreenLightCalibrationParameters(
            pipe_heat_transfer_multiplier=1.0,
            effective_envelope_u_w_m2_k=2.0,
            ventilation_opening_scale=1.0,
            co2_injection_duty_factor=1.0,
            condensation_multiplier=0.0,
        )

        with self.assertRaises(ValueError):
            calibrate_greenlight_multi_period(
                records,
                replace(parameters),
                installation="HPS",
                period_days=900.0 / 86400.0,
                rounds=0,
            )

    def test_rejects_unknown_backend(self):
        records = tuple(_record(index) for index in range(7))
        parameters = GreenLightCalibrationParameters(
            pipe_heat_transfer_multiplier=1.0,
            effective_envelope_u_w_m2_k=2.0,
            ventilation_opening_scale=1.0,
            co2_injection_duty_factor=1.0,
            condensation_multiplier=0.0,
        )

        with self.assertRaises(ValueError):
            calibrate_greenlight_multi_period(
                records,
                parameters,
                installation="HPS",
                period_days=900.0 / 86400.0,
                backend="bad",
            )

    def test_optuna_backend_runs_when_installed(self):
        if importlib.util.find_spec("optuna") is None:
            self.skipTest("Optuna is not installed")
        records = tuple(_record(index) for index in range(7))
        parameters = GreenLightCalibrationParameters(
            pipe_heat_transfer_multiplier=1.0,
            effective_envelope_u_w_m2_k=2.0,
            ventilation_opening_scale=1.0,
            co2_injection_duty_factor=1.0,
            condensation_multiplier=0.0,
        )

        result = calibrate_greenlight_multi_period(
            records,
            parameters,
            installation="HPS",
            period_days=900.0 / 86400.0,
            stride_days=900.0 / 86400.0,
            max_periods=2,
            rounds=0,
            backend="optuna",
            optuna_options=OptunaOptimizationOptions(trials=3, sampler_seed=11),
            required_regime_samples={"co2_injection_on": 1},
        )

        self.assertEqual(result.optimizer_evaluations, 3)
        self.assertTrue(result.optimizer_backend.startswith("optuna:"))

    def test_staged_optuna_backend_runs_when_installed(self):
        if importlib.util.find_spec("optuna") is None:
            self.skipTest("Optuna is not installed")
        records = tuple(_record(index) for index in range(7))
        parameters = GreenLightCalibrationParameters(
            pipe_heat_transfer_multiplier=1.0,
            effective_envelope_u_w_m2_k=2.0,
            ventilation_opening_scale=1.0,
            co2_injection_duty_factor=1.0,
            condensation_multiplier=0.0,
        )

        result = calibrate_greenlight_multi_period(
            records,
            parameters,
            installation="HPS",
            period_days=900.0 / 86400.0,
            stride_days=900.0 / 86400.0,
            max_periods=2,
            rounds=0,
            backend="optuna-staged",
            optuna_options=OptunaOptimizationOptions(trials=1, sampler_seed=11),
            required_regime_samples={"co2_injection_on": 1},
        )

        self.assertEqual(result.optimizer_evaluations, 3)
        self.assertTrue(result.optimizer_backend.startswith("optuna_staged"))

    def test_staged_optuna_backend_runs_through_ivp_when_installed(self):
        if importlib.util.find_spec("optuna") is None or importlib.util.find_spec("scipy") is None:
            self.skipTest("Optuna and scipy are required for the staged IVP calibration case")
        records = tuple(_record(index) for index in range(7))
        parameters = GreenLightCalibrationParameters(
            pipe_heat_transfer_multiplier=1.0,
            effective_envelope_u_w_m2_k=2.0,
            ventilation_opening_scale=1.0,
            co2_injection_duty_factor=1.0,
            condensation_multiplier=0.0,
        )

        result = calibrate_greenlight_multi_period(
            records,
            parameters,
            installation="HPS",
            period_days=900.0 / 86400.0,
            stride_days=900.0 / 86400.0,
            max_periods=2,
            rounds=0,
            backend="optuna-staged",
            optuna_options=OptunaOptimizationOptions(trials=1, sampler_seed=11),
            required_regime_samples={"co2_injection_on": 1},
            ivp_options=ScipyIVPOptions(
                method="RK45", relative_tolerance=1e-6, absolute_tolerance=1e-9
            ),
        )

        self.assertTrue(result.optimizer_backend.startswith("optuna_staged"))
        self.assertIsNotNone(result.parameters)

    def test_optuna_space_includes_coupling_and_condensation_parameters(self):
        parameters = GreenLightCalibrationParameters(
            pipe_heat_transfer_multiplier=1.0,
            effective_envelope_u_w_m2_k=2.0,
            ventilation_opening_scale=1.0,
            co2_injection_duty_factor=1.0,
            condensation_multiplier=0.0,
        )

        names = {parameter.name for parameter in _optuna_parameters(parameters)}

        self.assertIn("vent_area_multiplier", names)
        self.assertIn("vent_discharge_coefficient", names)
        self.assertIn("vent_flow_resistance_coefficient", names)
        self.assertIn("co2_local_volume_fraction", names)
        self.assertIn("co2_local_exchange_rate_s", names)
        self.assertIn("co2_local_injection_capture_fraction", names)
        self.assertIn("co2_sensor_global_weight", names)
        self.assertIn("dynamic_condensation_enabled", names)
        self.assertIn("cover_condensation_time_constant_s", names)

    def test_staged_optuna_groups_are_physical_and_disjoint(self):
        parameters = GreenLightCalibrationParameters(
            pipe_heat_transfer_multiplier=1.0,
            effective_envelope_u_w_m2_k=2.0,
            ventilation_opening_scale=1.0,
            co2_injection_duty_factor=1.0,
            condensation_multiplier=0.0,
        )

        groups = _optuna_parameter_groups(parameters)
        grouped_names = {
            group_name: {parameter.name for parameter in group_parameters}
            for group_name, group_parameters in groups.items()
        }
        all_names = [name for names in grouped_names.values() for name in names]

        self.assertEqual(tuple(groups.keys()), ("thermal_ventilation", "co2_distribution", "vapour_condensation"))
        self.assertEqual(len(all_names), len(set(all_names)))
        self.assertIn("vent_area_multiplier", grouped_names["thermal_ventilation"])
        self.assertIn("co2_local_exchange_rate_s", grouped_names["co2_distribution"])
        self.assertIn("condensation_multiplier", grouped_names["vapour_condensation"])

    def test_trial_maps_dynamic_condensation_gate_to_bool(self):
        parameters = GreenLightCalibrationParameters(
            pipe_heat_transfer_multiplier=1.0,
            effective_envelope_u_w_m2_k=2.0,
            ventilation_opening_scale=1.0,
            co2_injection_duty_factor=1.0,
            condensation_multiplier=0.0,
        )

        mapped = _parameters_from_trial(parameters, {"dynamic_condensation_enabled": 0.7})

        self.assertTrue(mapped.dynamic_condensation_enabled)


if __name__ == "__main__":
    unittest.main()
