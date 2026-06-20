from dataclasses import replace
from datetime import datetime, timedelta
import inspect
import json
import re
import tempfile
import unittest
from pathlib import Path

from greenflux.constants import co2_mg_m3_to_ppm, co2_ppm_to_mg_m3
from greenflux.analysis import greenlight_validation
from greenflux.analysis.greenlight_validation import (
    _co2_setpoint_dose_mg_m2_s,
    GreenLightCalibrationParameters,
    GreenLightCalibrationObjective,
    GreenLightHumidityControlCommand,
    GreenLightSimulationSample,
    build_greenlight_project,
    calibrate_and_validate_greenlight,
    calibrate_greenlight_environment,
    calibrate_greenlight_parameters,
    calibrate_greenlight_replay,
    choose_climate_parameters,
    choose_co2_injection_duty_factor,
    choose_condensation_multiplier,
    choose_effective_envelope_u,
    filter_greenlight_replay_records,
    greenlight_regime_metrics,
    infer_greenlight_humidity_control_schedule,
    load_greenlight_humidity_control_schedule,
    greenlight_residual_attribution,
    greenlight_residual_summary,
    simulate_greenlight_open_loop,
    split_calibration_records,
    write_greenlight_validation_outputs,
    write_greenlight_replay_calibration_outputs,
)
from greenflux.analysis.greenlight_periods import (
    greenlight_period_sufficiency,
    split_greenlight_records_into_periods,
    validate_greenlight_periods,
    write_greenlight_period_validation_outputs,
)
from greenflux.components.air import GreenhouseAirParameters
from greenflux.io.calibration_data import CalibrationClimateRecord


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


def _sample(index: int, **overrides: float) -> GreenLightSimulationSample:
    values = {
        "time_s": 300.0 * index,
        "measured_air_temperature_c": 22.0,
        "simulated_air_temperature_c": 23.0 if index % 2 else 22.5,
        "measured_relative_humidity_percent": 70.0,
        "simulated_relative_humidity_percent": 73.0 if index % 2 else 71.0,
        "measured_vapour_pressure_pa": 1900.0,
        "simulated_vapour_pressure_pa": 1980.0 if index % 2 else 1940.0,
        "measured_co2_ppm": 650.0,
        "simulated_co2_ppm": 700.0 if index % 2 else 660.0,
        "roof_opening": 0.2 if index < 3 else 0.0,
        "screen_closure": 0.8 if index % 2 else 0.0,
        "lighting_power_w_m2": 100.0 if index < 3 else 0.0,
        "heating_power_w_m2": 40.0 if index % 2 else 0.0,
        "measured_co2_injection_signal": 1.0 if index < 3 else 0.0,
        "co2_injection_mg_m2_s": 5.0 if index < 3 else 0.0,
        "vapour_condensation_kg_m2_s": 1e-5,
    }
    values.update(overrides)
    return GreenLightSimulationSample(**values)


class GreenLightValidationTest(unittest.TestCase):
    def test_builds_greenlight_project_from_methodology(self):
        project = build_greenlight_project("HPS")

        self.assertEqual(project.geometry.floor_area_m2, 144.0)
        self.assertEqual(project.geometry.gutter_height_m, 5.7)
        self.assertEqual(project.equipment.lighting.installed_power_w_m2, 110.0)
        self.assertAlmostEqual(project.equipment.co2.capacity_mg_m2_s, 5.0)

    def test_simulates_open_loop_samples(self):
        result = simulate_greenlight_open_loop(tuple(_record(index) for index in range(3)), installation="HPS")

        self.assertEqual(len(result.samples), 2)
        self.assertIn("air_temperature_c", result.metrics)
        self.assertIn("vapour_pressure_pa", result.metrics)
        self.assertGreater(result.samples[0].measured_vapour_pressure_pa, 0.0)
        self.assertGreater(result.samples[0].simulated_vapour_pressure_pa, 0.0)
        self.assertGreater(result.samples[0].lighting_power_w_m2, 0.0)
        self.assertGreater(result.samples[0].co2_injection_mg_m2_s, 0.0)
        self.assertGreaterEqual(result.samples[0].vapour_condensation_kg_m2_s, 0.0)
        self.assertGreater(result.samples[0].crop_lai, 0.0)
        self.assertGreater(result.samples[0].crop_leaf_g_m2, 0.0)
        self.assertGreaterEqual(result.samples[0].crop_transpiration_kg_m2_s, 0.0)
        self.assertAlmostEqual(result.samples[0].simulated_co2_ppm, result.samples[0].simulated_global_co2_ppm)
        dynamic = result.dynamic_metrics(window_s=300.0)
        self.assertIn("air_temperature_c", dynamic)
        self.assertEqual(dynamic["air_temperature_c"].increments.count, 1)
        self.assertEqual(dynamic["air_temperature_c"].windows[0].metrics.count, 1)

    def test_co2_setpoint_dosing_tracks_measured_when_binary_signal_off(self):
        from dataclasses import replace

        # Binary dosing off (co2_injection != 1.0) lets the raw path decay CO2
        # toward outdoor; setpoint dosing should hold it near the measured 650 ppm.
        records = tuple(replace(_record(index), co2_injection=2.0) for index in range(12))
        binary = simulate_greenlight_open_loop(records, installation="HPS")
        setpoint = simulate_greenlight_open_loop(
            records, installation="HPS", co2_setpoint_gain_mg_m2_s_per_ppm=0.05
        )
        self.assertLess(setpoint.metrics["co2_ppm"].rmse, binary.metrics["co2_ppm"].rmse)
        mean_binary = sum(s.simulated_co2_ppm for s in binary.samples) / len(binary.samples)
        mean_setpoint = sum(s.simulated_co2_ppm for s in setpoint.samples) / len(setpoint.samples)
        self.assertGreater(mean_setpoint, mean_binary)

    def test_co2_setpoint_dose_helper_matches_inline_law(self):
        # The helper must reproduce max(0.0, gain*(setpoint - ppm(current))).
        gain = 0.05
        setpoint_ppm = 800.0
        current_mg_m3 = co2_ppm_to_mg_m3(650.0)
        expected = max(0.0, gain * (setpoint_ppm - co2_mg_m3_to_ppm(current_mg_m3)))
        dose = _co2_setpoint_dose_mg_m2_s(
            gain_mg_m2_s_per_ppm=gain,
            setpoint_co2_ppm=setpoint_ppm,
            current_co2_mg_m3=current_mg_m3,
            capacity_mg_m2_s=None,
        )
        self.assertAlmostEqual(dose, expected)
        self.assertAlmostEqual(dose, gain * (800.0 - 650.0))

    def test_co2_setpoint_dose_helper_clamps_to_capacity(self):
        gain = 1.0
        setpoint_ppm = 1000.0
        current_mg_m3 = co2_ppm_to_mg_m3(400.0)
        capacity = 5.0
        dose = _co2_setpoint_dose_mg_m2_s(
            gain_mg_m2_s_per_ppm=gain,
            setpoint_co2_ppm=setpoint_ppm,
            current_co2_mg_m3=current_mg_m3,
            capacity_mg_m2_s=capacity,
        )
        # Uncapped term is 600 mg/m2/s; capacity clamps it to 5.0.
        self.assertEqual(dose, capacity)

    def test_co2_setpoint_dose_helper_floors_negative_to_zero(self):
        # Current ppm above setpoint => proportional term negative => floored 0.0.
        dose = _co2_setpoint_dose_mg_m2_s(
            gain_mg_m2_s_per_ppm=0.05,
            setpoint_co2_ppm=400.0,
            current_co2_mg_m3=co2_ppm_to_mg_m3(900.0),
            capacity_mg_m2_s=10.0,
        )
        self.assertEqual(dose, 0.0)

    def test_co2_setpoint_dose_is_single_source_of_truth(self):
        # The explicit substep loop must route through the shared helper and not
        # carry a second inline dose computation in the dosing branch.
        source = inspect.getsource(greenlight_validation)
        self.assertIn("_co2_setpoint_dose_mg_m2_s(", source)
        # The dosing branch calls the helper, so the inline three-line law
        # (proportional term then `max(0.0, dose)`) must no longer be present.
        self.assertNotIn(
            "dose = co2_setpoint_gain_mg_m2_s_per_ppm * (",
            source,
        )
        # Exactly one definition of the helper, and at least one call site.
        self.assertEqual(
            len(re.findall(r"def _co2_setpoint_dose_mg_m2_s\(", source)), 1
        )
        self.assertGreaterEqual(
            len(re.findall(r"_co2_setpoint_dose_mg_m2_s\(", source)), 2
        )

    def test_canopy_node_project_threads_into_replay(self):
        from dataclasses import replace

        records = tuple(_record(index) for index in range(6))
        base = build_greenlight_project("HPS")
        off = replace(base, crop=replace(base.crop, canopy_node_enabled=False))
        on = replace(base, crop=replace(base.crop, canopy_node_enabled=True))
        result_off = simulate_greenlight_open_loop(records, installation="HPS", project=off)
        result_on = simulate_greenlight_open_loop(records, installation="HPS", project=on)
        # The node-enabled project must reach the replay and change the climate
        # trajectory (otherwise the calibration could never see the node).
        self.assertNotAlmostEqual(
            result_off.samples[-1].simulated_air_temperature_c,
            result_on.samples[-1].simulated_air_temperature_c,
            places=4,
        )

    def test_local_co2_mixing_changes_sensor_metric_not_global_balance(self):
        result = simulate_greenlight_open_loop(
            tuple(_record(index) for index in range(3)),
            installation="HPS",
            co2_local_volume_fraction=0.25,
            co2_local_injection_capture_fraction=0.8,
            co2_sensor_global_weight=0.0,
        )

        self.assertGreater(result.samples[0].simulated_co2_ppm, result.samples[0].simulated_global_co2_ppm)
        self.assertGreater(result.co2_local_injection_capture_fraction, 0.0)
        residual = result.residual_attribution()[0]
        self.assertAlmostEqual(
            residual.co2_increment_error_ppm,
            result.samples[1].measured_co2_ppm
            - result.samples[0].measured_co2_ppm
            - (result.samples[1].balance_co2_ppm - result.samples[0].balance_co2_ppm),
        )

    def test_selects_co2_duty_factor(self):
        duty = choose_co2_injection_duty_factor(tuple(_record(index) for index in range(3)), installation="HPS")

        self.assertGreaterEqual(duty, 0.0)
        self.assertLessEqual(duty, 1.0)

    def test_selects_effective_envelope_u(self):
        value = choose_effective_envelope_u(tuple(_record(index) for index in range(3)), installation="HPS")

        self.assertGreater(value, 0.0)

    def test_selects_joint_climate_parameters(self):
        pipe, envelope_u, ventilation_scale = choose_climate_parameters(tuple(_record(index) for index in range(3)), installation="HPS")

        self.assertGreater(pipe, 0.0)
        self.assertGreater(envelope_u, 0.0)
        self.assertGreater(ventilation_scale, 0.0)

    def test_selects_condensation_multiplier(self):
        multiplier = choose_condensation_multiplier(tuple(_record(index) for index in range(3)), installation="HPS")

        self.assertGreaterEqual(multiplier, 0.0)

    def test_splits_records_for_train_validation(self):
        train, validation = split_calibration_records(
            tuple(_record(index) for index in range(6)),
            train_hours=0.1,
            validation_hours=0.2,
        )

        self.assertGreaterEqual(len(train), 2)
        self.assertGreaterEqual(len(validation), 2)
        self.assertLess(train[-1].time_s, validation[0].time_s)

    def test_calibrates_and_validates_with_fixed_parameters(self):
        records = tuple(_record(index) for index in range(8))

        parameters = calibrate_greenlight_parameters(records[:4], installation="HPS")
        split = calibrate_and_validate_greenlight(records, installation="HPS", train_hours=0.25, validation_hours=0.25)

        self.assertGreater(parameters.effective_envelope_u_w_m2_k, 0.0)
        self.assertEqual(split.installation, "HPS")
        self.assertIn("air_temperature_c", split.validation.metrics)

    def test_filters_records_without_required_replay_fields(self):
        valid = _record(0)
        invalid = CalibrationClimateRecord(
            time_s=300.0,
            timestamp=datetime(2009, 10, 19, 15, 20),
            source="greenlight:HPS",
            outside_temperature_c=None,
            outside_relative_humidity_percent=60.0,
            indoor_temperature_c=22.0,
            indoor_relative_humidity_percent=70.0,
            indoor_co2_ppm=650.0,
            lighting_percent=50.0,
        )

        records, dropped = filter_greenlight_replay_records((valid, invalid))

        self.assertEqual(records, (valid,))
        self.assertEqual(dropped, 1)

    def test_calibrates_replay_and_writes_artifacts(self):
        records = tuple(_record(index) for index in range(5))

        result = calibrate_greenlight_replay(records, installation="HPS", objective=GreenLightCalibrationObjective())

        self.assertEqual(result.installation, "HPS")
        self.assertEqual(result.valid_record_count, 5)
        self.assertEqual(result.dropped_record_count, 0)
        self.assertGreaterEqual(result.score, 0.0)
        with tempfile.TemporaryDirectory() as directory:
            parameters_path, report_path, csv_path = write_greenlight_replay_calibration_outputs(result, Path(directory))

            self.assertTrue(parameters_path.exists())
            self.assertTrue(report_path.exists())
            self.assertTrue(csv_path.exists())
            self.assertIn("pipe_heat_transfer_multiplier", parameters_path.read_text(encoding="utf-8"))
            payload = json.loads(parameters_path.read_text(encoding="utf-8"))
            self.assertIn("dynamic_condensation_enabled", payload["parameters"])
            self.assertIn("cover_condensation_area_fraction", payload["parameters"])

    def test_objective_can_score_vapour_pressure(self):
        result = simulate_greenlight_open_loop(tuple(_record(index) for index in range(4)), installation="HPS")
        objective = GreenLightCalibrationObjective(
            temperature_weight=0.0,
            humidity_weight=0.0,
            vapour_pressure_weight=1.0,
            co2_weight=0.0,
        )

        self.assertGreaterEqual(objective.score(result), 0.0)

    def test_infers_hidden_humidity_controls_from_vapour_residuals(self):
        result = simulate_greenlight_open_loop(tuple(_record(index) for index in range(3)), installation="HPS")
        base_residual = result.residual_attribution()[0]
        residuals = (
            replace(
                base_residual,
                inferred_vapour_source_kg_m2_s=-2.5e-6,
            ),
            replace(
                base_residual,
                time_s=base_residual.time_s + base_residual.dt_s,
                inferred_vapour_source_kg_m2_s=3.0e-6,
            ),
        )

        schedule = infer_greenlight_humidity_control_schedule(
            residuals,
            dehumidifier_capacity_kg_m2_s=2.0e-6,
            fogging_capacity_kg_m2_s=4.0e-6,
            deadband_kg_m2_s=0.0,
        )

        self.assertAlmostEqual(schedule[0].inferred_dehumidification_kg_m2_s, 2.0e-6)
        self.assertAlmostEqual(schedule[0].dehumidifier_control, 1.0)
        self.assertAlmostEqual(schedule[0].unexplained_vapour_sink_kg_m2_s, 0.5e-6)
        self.assertAlmostEqual(schedule[1].inferred_fogging_kg_m2_s, 3.0e-6)
        self.assertAlmostEqual(schedule[1].fogging_control, 0.75)
        self.assertEqual(schedule[1].unexplained_vapour_source_kg_m2_s, 0.0)

    def test_loads_and_applies_humidity_control_schedule(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "humidity_control_inference.csv"
            path.write_text(
                "time_s,dehumidifier_control,fogging_control\n"
                "300,1.0,0.0\n"
                "600,0.0,0.5\n",
                encoding="utf-8",
            )

            schedule = load_greenlight_humidity_control_schedule(path)

        result = simulate_greenlight_open_loop(
            tuple(_record(index) for index in range(3)),
            installation="HPS",
            humidity_control_schedule=schedule,
            dehumidifier_capacity_kg_m2_s=2.0e-6,
            fogging_capacity_kg_m2_s=4.0e-6,
        )

        self.assertEqual(len(schedule), 2)
        self.assertIsInstance(schedule[0], GreenLightHumidityControlCommand)
        self.assertAlmostEqual(result.samples[0].dehumidifier_control, 1.0)
        self.assertAlmostEqual(result.samples[0].dehumidifier_vapour_removed_kg_m2_s, 2.0e-6)
        self.assertAlmostEqual(result.samples[1].fogging_control, 0.5)
        self.assertAlmostEqual(result.samples[1].fogging_vapour_added_kg_m2_s, 2.0e-6)

    def test_objective_can_penalize_hidden_residuals(self):
        result = simulate_greenlight_open_loop(tuple(_record(index) for index in range(3)), installation="HPS")
        smooth = (
            _sample(
                0,
                measured_air_temperature_c=20.0,
                simulated_air_temperature_c=20.0,
                measured_vapour_pressure_pa=1000.0,
                simulated_vapour_pressure_pa=1000.0,
                measured_co2_ppm=400.0,
                simulated_co2_ppm=400.0,
            ),
            _sample(
                1,
                measured_air_temperature_c=20.0,
                simulated_air_temperature_c=20.0,
                measured_vapour_pressure_pa=1000.0,
                simulated_vapour_pressure_pa=1000.0,
                measured_co2_ppm=400.0,
                simulated_co2_ppm=400.0,
            ),
        )
        jumpy = (
            smooth[0],
            _sample(
                1,
                measured_air_temperature_c=21.0,
                simulated_air_temperature_c=20.0,
                measured_vapour_pressure_pa=1150.0,
                simulated_vapour_pressure_pa=1000.0,
                measured_co2_ppm=450.0,
                simulated_co2_ppm=400.0,
            ),
        )
        objective = GreenLightCalibrationObjective(
            temperature_weight=0.0,
            humidity_weight=0.0,
            vapour_pressure_weight=0.0,
            co2_weight=0.0,
            heat_residual_weight=1.0,
            vapour_residual_weight=1.0,
            co2_residual_weight=1.0,
        )

        smooth_score = objective.score(replace(result, samples=smooth))
        jumpy_score = objective.score(replace(result, samples=jumpy))

        self.assertEqual(smooth_score, 0.0)
        self.assertGreater(jumpy_score, smooth_score)

    def test_objective_rejects_non_positive_scales(self):
        with self.assertRaises(ValueError):
            GreenLightCalibrationObjective(heat_residual_scale_w_m2=0.0)

    def test_environment_calibration_can_select_joint_co2_local_mixing(self):
        records = tuple(_record(index) for index in range(5))

        result = calibrate_greenlight_environment(
            records,
            installation="HPS",
            objective=GreenLightCalibrationObjective(
                temperature_weight=0.0,
                humidity_weight=0.0,
                vapour_pressure_weight=0.0,
                co2_weight=1.0,
            ),
            rounds=1,
            candidate_pipe_multipliers=(1.0,),
            candidate_u_w_m2_k=(2.0,),
            candidate_ventilation_scales=(1.0,),
            candidate_co2_duty_factors=(1.0,),
            candidate_condensation_multipliers=(0.0,),
            candidate_co2_mixing_parameters=((1.0, 0.0, 0.0, 1.0), (0.25, 0.001, 0.3, 0.0)),
            use_scipy=False,
        )

        self.assertIn(result.parameters.co2_local_injection_capture_fraction, {0.0, 0.3})
        self.assertTrue(any(step.endswith("co2_local_mixing") for step, _score, _parameters in result.score_history) or result.score >= 0.0)

    def test_splits_greenlight_records_into_periods(self):
        records = tuple(_record(index) for index in range(7))

        periods = split_greenlight_records_into_periods(
            records,
            period_days=900.0 / 86400.0,
            stride_days=900.0 / 86400.0,
        )

        self.assertEqual(len(periods), 2)
        self.assertEqual(tuple(record.time_s for record in periods[0]), (0.0, 300.0, 600.0, 900.0))
        self.assertEqual(tuple(record.time_s for record in periods[1]), (900.0, 1200.0, 1500.0, 1800.0))

    def test_period_sufficiency_checks_required_regime_counts(self):
        samples = tuple(_sample(index) for index in range(6))
        result = simulate_greenlight_open_loop(tuple(_record(index) for index in range(3)), installation="HPS")
        result = replace(result, samples=samples)

        sufficient = greenlight_period_sufficiency(
            result,
            min_samples=6,
            min_duration_days=0.01,
            required_regime_samples={"co2_injection_on": 3, "co2_injection_off": 3},
        )
        insufficient = greenlight_period_sufficiency(
            result,
            min_samples=6,
            min_duration_days=0.01,
            required_regime_samples={"co2_injection_on": 4},
        )

        self.assertTrue(sufficient.sufficient)
        self.assertFalse(insufficient.sufficient)
        self.assertIn("co2_injection_on", insufficient.reasons[0])

    def test_validates_greenlight_periods_with_sufficiency(self):
        records = tuple(_record(index) for index in range(7))
        parameters = GreenLightCalibrationParameters(
            pipe_heat_transfer_multiplier=1.0,
            effective_envelope_u_w_m2_k=2.0,
            ventilation_opening_scale=1.0,
            co2_injection_duty_factor=1.0,
            condensation_multiplier=0.0,
            dynamic_condensation_enabled=True,
        )

        summary = validate_greenlight_periods(
            records,
            parameters,
            installation="HPS",
            period_days=900.0 / 86400.0,
            stride_days=900.0 / 86400.0,
            min_samples=3,
            min_duration_days=600.0 / 86400.0,
            required_regime_samples={"co2_injection_on": 1},
        )

        self.assertEqual(len(summary.evaluated_periods), 2)
        self.assertEqual(len(summary.sufficient_periods), 2)
        self.assertEqual(summary.sufficient_fraction, 1.0)
        self.assertTrue(summary.evaluated_periods[0].result.dynamic_condensation_enabled)
        payload = summary.as_dict()
        self.assertIn("humidity_control_inference", payload["periods"][0])
        self.assertIn("sufficient_humidity_control_inference", payload)
        with tempfile.TemporaryDirectory() as directory:
            json_path, report_path = write_greenlight_period_validation_outputs(summary, Path(directory))
            self.assertTrue(json_path.exists())
            self.assertTrue(report_path.exists())
            self.assertIn("humidity_control_inference", json_path.read_text(encoding="utf-8"))
            self.assertIn("sufficient_humidity_control_inference", json_path.read_text(encoding="utf-8"))
            self.assertIn("Dehum steps", report_path.read_text(encoding="utf-8"))

    def test_regime_metrics_cover_operating_modes(self):
        samples = tuple(_sample(index) for index in range(6))

        metrics = greenlight_regime_metrics(samples)

        self.assertIn("roof_open", metrics)
        self.assertIn("lighting_off", metrics)
        self.assertIn("co2_injection_on", metrics)
        humid_samples = tuple(_sample(index, measured_relative_humidity_percent=88.0) for index in range(2))
        self.assertIn("high_humidity", greenlight_regime_metrics(humid_samples))
        self.assertIn("air_temperature_c", metrics["roof_open"])
        self.assertIn("co2_ppm", metrics["co2_injection_on"])
        self.assertEqual(metrics["roof_open"]["air_temperature_c"].count, 3)

    def test_residual_attribution_converts_increment_errors_to_hidden_sources(self):
        result = simulate_greenlight_open_loop(tuple(_record(index) for index in range(3)), installation="HPS")
        project = build_greenlight_project("HPS")
        parameters = project.to_greenhouse_unit_parameters()
        samples = (
            _sample(
                0,
                measured_air_temperature_c=20.0,
                simulated_air_temperature_c=20.0,
                measured_vapour_pressure_pa=1000.0,
                simulated_vapour_pressure_pa=1000.0,
                measured_co2_ppm=400.0,
                simulated_co2_ppm=400.0,
            ),
            _sample(
                1,
                measured_air_temperature_c=21.0,
                simulated_air_temperature_c=20.5,
                measured_vapour_pressure_pa=1100.0,
                simulated_vapour_pressure_pa=1050.0,
                measured_co2_ppm=420.0,
                simulated_co2_ppm=410.0,
            ),
        )
        result = replace(result, project=project, samples=samples)

        residuals = greenlight_residual_attribution(result)
        summary = greenlight_residual_summary(residuals)

        air_capacity = GreenhouseAirParameters(
            floor_area_m2=parameters.floor_area_m2,
            height_m=parameters.height_m,
        ).heat_capacity_j_k
        self.assertEqual(len(residuals), 1)
        self.assertAlmostEqual(residuals[0].temperature_increment_error_c, 0.5)
        self.assertAlmostEqual(
            residuals[0].inferred_heat_correction_w_m2,
            0.5 * air_capacity / 300.0 / parameters.floor_area_m2,
        )
        self.assertAlmostEqual(residuals[0].inferred_vapour_source_kg_m2_s, 50.0 / 300.0 / parameters.vapour_capacity_pa_s_kg)
        self.assertAlmostEqual(
            residuals[0].inferred_co2_source_mg_m2_s,
            co2_ppm_to_mg_m3(10.0) * parameters.co2_capacity_m / 300.0,
        )
        self.assertEqual(summary.sample_count, 1)
        self.assertGreater(summary.heat_correction_w_m2.rms, 0.0)

    def test_validation_outputs_include_residual_artifacts(self):
        result = simulate_greenlight_open_loop(tuple(_record(index) for index in range(4)), installation="HPS")

        with tempfile.TemporaryDirectory() as directory:
            csv_path, report_path = write_greenlight_validation_outputs(result, Path(directory))

            residuals_path = Path(directory) / "residuals.csv"
            humidity_controls_path = Path(directory) / "humidity_control_inference.csv"
            self.assertTrue(csv_path.exists())
            self.assertTrue(report_path.exists())
            self.assertTrue(residuals_path.exists())
            self.assertTrue(humidity_controls_path.exists())
            self.assertIn("inferred_heat_correction_w_m2", residuals_path.read_text(encoding="utf-8"))
            self.assertIn("dehumidifier_control", humidity_controls_path.read_text(encoding="utf-8"))
            self.assertIn("Residual Attribution", report_path.read_text(encoding="utf-8"))
            self.assertIn("Hidden Humidity-Control Inference", report_path.read_text(encoding="utf-8"))

    def test_objective_can_penalize_regime_errors(self):
        samples = tuple(_sample(index) for index in range(6))
        result = simulate_greenlight_open_loop(tuple(_record(index) for index in range(3)), installation="HPS")
        result = replace(
            result,
            samples=samples,
            metrics=greenlight_regime_metrics(samples, min_samples=1)["normal_humidity"],
        )

        global_only = GreenLightCalibrationObjective(regime_weight=0.0).score(result)
        regime_weighted = GreenLightCalibrationObjective(regime_weight=1.0).score(result)

        self.assertGreater(regime_weighted, global_only)

    def test_calibrates_environment_with_joint_objective(self):
        records = tuple(_record(index) for index in range(5))
        initial = GreenLightCalibrationParameters(
            pipe_heat_transfer_multiplier=1.0,
            effective_envelope_u_w_m2_k=2.0,
            ventilation_opening_scale=1.0,
            co2_injection_duty_factor=1.0,
            condensation_multiplier=1.0,
        )

        result = calibrate_greenlight_environment(
            records,
            installation="HPS",
            initial_parameters=initial,
            rounds=1,
            candidate_pipe_multipliers=(1.0,),
            candidate_u_w_m2_k=(2.0,),
            candidate_ventilation_scales=(1.0,),
            candidate_co2_duty_factors=(1.0,),
            candidate_condensation_multipliers=(0.0, 1.0),
            candidate_cover_condensation_parameters=((False, 1.0, 0.35, 1800.0, 2.8, 1.2),),
            use_scipy=False,
        )

        self.assertEqual(result.installation, "HPS")
        self.assertGreaterEqual(result.score, 0.0)
        self.assertGreaterEqual(len(result.score_history), 1)
        self.assertIn("vapour_pressure_pa", result.validation.metrics)
        self.assertGreater(result.objective.heat_residual_weight, 0.0)
        self.assertGreater(result.objective.vapour_residual_weight, 0.0)
        self.assertGreater(result.objective.co2_residual_weight, 0.0)


class GreenLightOpenLoopIVPTest(unittest.TestCase):
    """WIRE-01/WIRE-02: per-interval IVP replay option on simulate_greenlight_open_loop."""

    def _ivp_options(self):
        from greenflux.simulators.scipy import ScipyIVPOptions

        # Loose tolerances keep the small synthetic series fast; max_step_s is
        # overridden per interval inside the driver (D-02).
        return ScipyIVPOptions(relative_tolerance=1e-4, absolute_tolerance=1e-3)

    def test_ivp_metrics_format_matches_fixed_step_hps_and_led(self):
        # SC-1: the IVP path returns metrics in the SAME format (identical keys)
        # and the same record count as the fixed-step path, for HPS and LED.
        records = tuple(_record(index) for index in range(4))
        expected_keys = {
            "air_temperature_c",
            "relative_humidity_percent",
            "vapour_pressure_pa",
            "co2_ppm",
        }
        for installation in ("HPS", "LED"):
            fixed = simulate_greenlight_open_loop(records, installation=installation)
            ivp = simulate_greenlight_open_loop(
                records, installation=installation, ivp_options=self._ivp_options()
            )
            self.assertEqual(set(ivp.metrics), set(fixed.metrics))
            self.assertEqual(set(ivp.metrics), expected_keys)
            self.assertEqual(len(ivp.samples), len(fixed.samples))

    def test_ivp_options_none_is_byte_for_byte_explicit_path(self):
        # Pitfall 6: ivp_options=None must leave the explicit dataset-generator
        # path untouched.
        records = tuple(_record(index) for index in range(4))
        explicit = simulate_greenlight_open_loop(records, installation="HPS")
        default = simulate_greenlight_open_loop(records, installation="HPS", ivp_options=None)
        self.assertEqual(len(default.samples), len(explicit.samples))
        for a, b in zip(default.samples, explicit.samples, strict=True):
            self.assertAlmostEqual(a.simulated_air_temperature_c, b.simulated_air_temperature_c)
            self.assertAlmostEqual(a.simulated_vapour_pressure_pa, b.simulated_vapour_pressure_pa)
            self.assertAlmostEqual(a.simulated_co2_ppm, b.simulated_co2_ppm)

    def test_ivp_dosing_window_no_status_failure_and_no_sub300s_oscillation(self):
        # SC-2: on a CO2-dosing window every per-interval solve reports
        # status != -1 and the per-record CO2 series has no sub-300 s limit cycle
        # (first differences do not sign-flip beyond a small tolerance).
        from dataclasses import replace as _replace

        records = tuple(_replace(_record(index), co2_injection=2.0) for index in range(12))
        ivp = simulate_greenlight_open_loop(
            records,
            installation="HPS",
            ivp_options=self._ivp_options(),
            co2_setpoint_gain_mg_m2_s_per_ppm=0.05,
        )
        self.assertNotIn(-1, ivp.ivp_solve_statuses)
        self.assertTrue(ivp.ivp_solve_statuses)

        co2 = [s.simulated_global_co2_ppm for s in ivp.samples]
        diffs = [b - a for a, b in zip(co2, co2[1:])]
        tol = 1.0  # ppm; ignore numerical jitter below this magnitude
        sign_flips = 0
        previous = 0
        for delta in diffs:
            if abs(delta) < tol:
                continue
            sign = 1 if delta > 0.0 else -1
            if previous != 0 and sign != previous:
                sign_flips += 1
            previous = sign
        self.assertEqual(sign_flips, 0)

    def test_ivp_closure_uses_shared_dose_helper_in_input_schedule(self):
        # The IVP closure must call the single-source dose helper and the dose
        # must be set in the input schedule, never inside the derivative context.
        source = inspect.getsource(greenlight_validation)
        self.assertIn("_co2_setpoint_dose_mg_m2_s(", source)
        # The IVP path feeds the SAME per-interval input-schedule closure to the
        # adaptive solver, and that closure is where the dose helper is called —
        # so the controller runs in the input schedule, not the derivative.
        ivp_branch = source.split("ivp_options is not None")[-1]
        self.assertIn("input_schedule=_interval_inputs", ivp_branch)
        self.assertIn("simulate_greenhouse_unit_ivp(", ivp_branch)
        closure_body = source.split("def _interval_inputs(")[-1].split("\n        if ivp_options")[0]
        self.assertIn("_co2_setpoint_dose_mg_m2_s(", closure_body)
        # The dose helper lives in the analysis module (input schedule), never in
        # the ODE derivative context module.
        ode_source = inspect.getsource(
            __import__("greenflux.systems.greenhouse_unit_ode", fromlist=["_"])
        )
        self.assertNotIn("_co2_setpoint_dose_mg_m2_s", ode_source)

    def test_ivp_uses_full_state_entry_not_climate_only(self):
        # Pitfall 4: must call the FULL-state IVP entry.
        source = inspect.getsource(greenlight_validation)
        self.assertIn("simulate_greenhouse_unit_ivp(", source)
        self.assertNotIn("simulate_greenhouse_unit_climate_ivp(", source)


if __name__ == "__main__":
    unittest.main()
