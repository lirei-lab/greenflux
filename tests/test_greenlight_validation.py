from dataclasses import replace
from datetime import datetime, timedelta
import tempfile
import unittest
from pathlib import Path

from greenflux.analysis.greenlight_validation import (
    GreenLightCalibrationParameters,
    GreenLightCalibrationObjective,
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
    greenlight_residual_attribution,
    greenlight_residual_summary,
    simulate_greenlight_open_loop,
    split_calibration_records,
    write_greenlight_validation_outputs,
    write_greenlight_replay_calibration_outputs,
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
        dynamic = result.dynamic_metrics(window_s=300.0)
        self.assertIn("air_temperature_c", dynamic)
        self.assertEqual(dynamic["air_temperature_c"].increments.count, 1)
        self.assertEqual(dynamic["air_temperature_c"].windows[0].metrics.count, 1)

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

    def test_objective_can_score_vapour_pressure(self):
        result = simulate_greenlight_open_loop(tuple(_record(index) for index in range(3)), installation="HPS")
        objective = GreenLightCalibrationObjective(
            temperature_weight=0.0,
            humidity_weight=0.0,
            vapour_pressure_weight=1.0,
            co2_weight=0.0,
        )

        self.assertGreaterEqual(objective.score(result), 0.0)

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
        self.assertAlmostEqual(residuals[0].inferred_co2_source_mg_m2_s, 10.0 * 1.94 * parameters.co2_capacity_m / 300.0)
        self.assertEqual(summary.sample_count, 1)
        self.assertGreater(summary.heat_correction_w_m2.rms, 0.0)

    def test_validation_outputs_include_residual_artifacts(self):
        result = simulate_greenlight_open_loop(tuple(_record(index) for index in range(4)), installation="HPS")

        with tempfile.TemporaryDirectory() as directory:
            csv_path, report_path = write_greenlight_validation_outputs(result, Path(directory))

            residuals_path = Path(directory) / "residuals.csv"
            self.assertTrue(csv_path.exists())
            self.assertTrue(report_path.exists())
            self.assertTrue(residuals_path.exists())
            self.assertIn("inferred_heat_correction_w_m2", residuals_path.read_text(encoding="utf-8"))
            self.assertIn("Residual Attribution", report_path.read_text(encoding="utf-8"))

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
            use_scipy=False,
        )

        self.assertEqual(result.installation, "HPS")
        self.assertGreaterEqual(result.score, 0.0)
        self.assertGreaterEqual(len(result.score_history), 1)
        self.assertIn("vapour_pressure_pa", result.validation.metrics)
        self.assertGreater(result.objective.heat_residual_weight, 0.0)
        self.assertGreater(result.objective.vapour_residual_weight, 0.0)
        self.assertGreater(result.objective.co2_residual_weight, 0.0)


if __name__ == "__main__":
    unittest.main()
