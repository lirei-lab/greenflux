"""Validate the greenhouse unit model against the GreenLight LED/HPS dataset."""

from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import mean

from greenflux.analysis.metrics import DynamicRegressionMetrics, RegressionMetrics
from greenflux.analysis.optimization import BoundedOptimizationOptions, BoundedParameter, minimize_bounded_parameters
from greenflux.io.calibration_data import CalibrationClimateRecord
from greenflux.projects.schema import (
    CO2MixingDefinition,
    CO2SourceDefinition,
    CropDefinition,
    EquipmentDefinition,
    GreenhouseGeometryDefinition,
    GreenhouseProject,
    LightingDefinition,
    ScreenDefinition,
    SimulationCaseDefinition,
    SiteDefinition,
    VentilationDefinition,
)

from greenflux.analysis.greenlight_metrics import (
    _metrics,
    _metrics_objective_score,
    _regime_objective_score,
    _regime_samples,
    _residual_objective_score,
    greenlight_dynamic_metrics,
    greenlight_regime_metrics,
    greenlight_regime_sample_counts,
)

from greenflux.analysis.greenlight_types import (
    GreenLightCalibrationObjective,
    GreenLightCalibrationParameters,
    GreenLightCalibrationSplitResult,
    GreenLightFidelityTargets,
    GreenLightHumidityControlCommand,
    GreenLightHumidityControlInferenceSample,
    GreenLightIVPDriftCheck,
    GreenLightReplayCalibrationResult,
    GreenLightResidualAttributionSample,
    GreenLightResidualStats,
    GreenLightResidualSummary,
    GreenLightSimulationSample,
    GreenLightValidationResult,
    _defined,
    _fraction,
    _humidity_controls_by_time,
    _required,
    greenlight_residual_attribution,
    greenlight_residual_summary,
    infer_greenlight_humidity_control_schedule,
    load_greenlight_humidity_control_schedule,
)

from greenflux.analysis.greenlight_replay import (
    GREENLIGHT_CO2_CAPACITY_MG_M2_S,
    GREENLIGHT_CO2_TANK_CAPACITY_MG_S,
    GREENLIGHT_FLOOR_AREA_M2,
    IVP_DRIFT_RMSE_REL_TOL,
    _co2_replay_signal,
    _co2_setpoint_dose_mg_m2_s,
    _cover_condensation_kg_m2_s,
    _greenlight_oos_mean_rmse,
    _greenlight_open_loop_param_kwargs,
    _greenlight_pipe_heating_w_m2,
    _inputs_from_record,
    _project_with_greenlight_calibration,
    _record_has_replay_fields,
    _sample_from_state,
    build_greenlight_project,
    greenlight_ivp_drift_check,
    simulate_greenlight_open_loop,
)


def choose_pipe_heat_transfer_multiplier(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str = "HPS",
    effective_envelope_u_w_m2_k: float | None = None,
    ventilation_opening_scale: float = 1.0,
    candidate_multipliers: tuple[float, ...] = (0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0),
) -> float:
    if not candidate_multipliers:
        raise ValueError("candidate multipliers must not be empty")
    scored = []
    for multiplier in candidate_multipliers:
        result = simulate_greenlight_open_loop(
            records,
            installation=installation,
            pipe_heat_transfer_multiplier=multiplier,
            effective_envelope_u_w_m2_k=effective_envelope_u_w_m2_k,
            ventilation_opening_scale=ventilation_opening_scale,
        )
        scored.append((result.metrics["air_temperature_c"].rmse, multiplier))
    return min(scored)[1]


def choose_effective_envelope_u(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str = "HPS",
    pipe_heat_transfer_multiplier: float = 1.0,
    ventilation_opening_scale: float = 1.0,
    candidate_u_w_m2_k: tuple[float, ...] = (1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.5),
) -> float:
    if not candidate_u_w_m2_k:
        raise ValueError("candidate envelope U values must not be empty")
    scored = []
    for value in candidate_u_w_m2_k:
        result = simulate_greenlight_open_loop(
            records,
            installation=installation,
            pipe_heat_transfer_multiplier=pipe_heat_transfer_multiplier,
            effective_envelope_u_w_m2_k=value,
            ventilation_opening_scale=ventilation_opening_scale,
        )
        scored.append((result.metrics["air_temperature_c"].rmse, value))
    return min(scored)[1]


def choose_climate_parameters(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str = "HPS",
    project: GreenhouseProject | None = None,
    candidate_pipe_multipliers: tuple[float, ...] = (1.0, 1.5, 2.0, 2.5, 3.0),
    candidate_u_w_m2_k: tuple[float, ...] = (1.5, 2.0, 2.5, 3.0, 4.0, 5.5),
    candidate_ventilation_scales: tuple[float, ...] = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5),
) -> tuple[float, float, float]:
    if not candidate_pipe_multipliers:
        raise ValueError("candidate pipe multipliers must not be empty")
    if not candidate_u_w_m2_k:
        raise ValueError("candidate envelope U values must not be empty")
    if not candidate_ventilation_scales:
        raise ValueError("candidate ventilation scales must not be empty")
    scored = []
    for pipe_multiplier in candidate_pipe_multipliers:
        for envelope_u in candidate_u_w_m2_k:
            for ventilation_scale in candidate_ventilation_scales:
                result = simulate_greenlight_open_loop(
                    records,
                    installation=installation,
                    project=project,
                    pipe_heat_transfer_multiplier=pipe_multiplier,
                    effective_envelope_u_w_m2_k=envelope_u,
                    ventilation_opening_scale=ventilation_scale,
                    condensation_multiplier=0.0,
                )
                metrics = result.metrics
                score = (
                    metrics["air_temperature_c"].rmse / 5.0
                    + metrics["relative_humidity_percent"].rmse / 20.0
                    + metrics["co2_ppm"].rmse / 350.0
                )
                scored.append((score, pipe_multiplier, envelope_u, ventilation_scale))
    _score, pipe_multiplier, envelope_u, ventilation_scale = min(scored)
    return pipe_multiplier, envelope_u, ventilation_scale


def choose_co2_injection_duty_factor(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str = "HPS",
    project: GreenhouseProject | None = None,
    pipe_heat_transfer_multiplier: float = 1.0,
    effective_envelope_u_w_m2_k: float | None = None,
    ventilation_opening_scale: float = 1.0,
    candidate_duty_factors: tuple[float, ...] = (0.0, 0.05, 0.1, 0.2, 0.35, 0.5, 0.75, 1.0),
) -> float:
    if not candidate_duty_factors:
        raise ValueError("candidate duty factors must not be empty")
    scored = []
    for duty in candidate_duty_factors:
        result = simulate_greenlight_open_loop(
            records,
            installation=installation,
            project=project,
            pipe_heat_transfer_multiplier=pipe_heat_transfer_multiplier,
            effective_envelope_u_w_m2_k=effective_envelope_u_w_m2_k,
            ventilation_opening_scale=ventilation_opening_scale,
            co2_injection_duty_factor=duty,
        )
        scored.append((result.metrics["co2_ppm"].rmse, duty))
    return min(scored)[1]


def choose_condensation_multiplier(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str = "HPS",
    project: GreenhouseProject | None = None,
    pipe_heat_transfer_multiplier: float = 1.0,
    effective_envelope_u_w_m2_k: float | None = None,
    ventilation_opening_scale: float = 1.0,
    co2_injection_duty_factor: float = 1.0,
    candidate_multipliers: tuple[float, ...] = (0.0, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0),
) -> float:
    if not candidate_multipliers:
        raise ValueError("candidate multipliers must not be empty")
    scored = []
    for multiplier in candidate_multipliers:
        result = simulate_greenlight_open_loop(
            records,
            installation=installation,
            project=project,
            pipe_heat_transfer_multiplier=pipe_heat_transfer_multiplier,
            effective_envelope_u_w_m2_k=effective_envelope_u_w_m2_k,
            ventilation_opening_scale=ventilation_opening_scale,
            co2_injection_duty_factor=co2_injection_duty_factor,
            condensation_multiplier=multiplier,
        )
        scored.append((result.metrics["relative_humidity_percent"].rmse, multiplier))
    return min(scored)[1]


def calibrate_greenlight_parameters(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str = "HPS",
    project: GreenhouseProject | None = None,
) -> GreenLightCalibrationParameters:
    pipe_multiplier, envelope_u, ventilation_scale = choose_climate_parameters(
        records, installation=installation, project=project
    )
    co2_duty = choose_co2_injection_duty_factor(
        records,
        installation=installation,
        project=project,
        pipe_heat_transfer_multiplier=pipe_multiplier,
        effective_envelope_u_w_m2_k=envelope_u,
        ventilation_opening_scale=ventilation_scale,
    )
    condensation = choose_condensation_multiplier(
        records,
        installation=installation,
        project=project,
        pipe_heat_transfer_multiplier=pipe_multiplier,
        effective_envelope_u_w_m2_k=envelope_u,
        ventilation_opening_scale=ventilation_scale,
        co2_injection_duty_factor=co2_duty,
    )
    return GreenLightCalibrationParameters(
        pipe_heat_transfer_multiplier=pipe_multiplier,
        effective_envelope_u_w_m2_k=envelope_u,
        ventilation_opening_scale=ventilation_scale,
        co2_injection_duty_factor=co2_duty,
        condensation_multiplier=condensation,
    )


def calibrate_greenlight_replay(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str = "HPS",
    objective: GreenLightCalibrationObjective | None = None,
) -> GreenLightReplayCalibrationResult:
    valid_records, dropped_count = filter_greenlight_replay_records(records)
    if len(valid_records) < 3:
        raise ValueError("at least three valid GreenLight replay records are required")
    objective = objective or GreenLightCalibrationObjective()
    parameters = calibrate_greenlight_parameters(valid_records, installation=installation)
    validation = validate_greenlight_with_parameters(valid_records, parameters, installation=installation)
    return GreenLightReplayCalibrationResult(
        installation=installation.upper(),
        parameters=parameters,
        objective=objective,
        score=objective.score(validation),
        valid_record_count=len(valid_records),
        dropped_record_count=dropped_count,
        validation=validation,
    )


def calibrate_greenlight_environment(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str = "HPS",
    objective: GreenLightCalibrationObjective | None = None,
    initial_parameters: GreenLightCalibrationParameters | None = None,
    rounds: int = 2,
    candidate_pipe_multipliers: tuple[float, ...] = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0),
    candidate_u_w_m2_k: tuple[float, ...] = (1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0),
    candidate_ventilation_scales: tuple[float, ...] = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5),
    candidate_co2_duty_factors: tuple[float, ...] = (0.0, 0.25, 0.5, 0.75, 1.0),
    candidate_condensation_multipliers: tuple[float, ...] = (0.0, 0.25, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0),
    candidate_co2_mixing_parameters: tuple[tuple[float, float, float, float], ...] = (
        (1.0, 0.0, 0.0, 1.0),
        (0.25, 0.001, 0.3, 0.0),
        (0.5, 0.001, 0.3, 0.0),
        (0.25, 0.003, 0.3, 0.25),
        (0.25, 0.01, 0.1, 0.75),
    ),
    candidate_cover_condensation_parameters: tuple[tuple[bool, float, float, float, float, float], ...] = (
        (False, 1.0, 0.35, 1800.0, 2.8, 1.2),
        (True, 0.6, 0.25, 900.0, 2.8, 1.2),
        (True, 1.0, 0.35, 1800.0, 2.8, 1.2),
        (True, 1.0, 0.2, 3600.0, 3.5, 1.6),
    ),
    use_scipy: bool = True,
    scipy_max_evaluations: int = 240,
    project: GreenhouseProject | None = None,
) -> GreenLightReplayCalibrationResult:
    """Fit environmental replay parameters with a joint physical objective.

    ``project`` lets the caller drive every trial simulation with a specific
    project (e.g. one with the canopy energy node enabled), so the heat budget is
    re-fitted around that structural change rather than the default model.
    """

    if rounds < 1:
        raise ValueError("rounds must be at least one")
    _require_candidates("candidate pipe multipliers", candidate_pipe_multipliers)
    _require_candidates("candidate envelope U values", candidate_u_w_m2_k)
    _require_candidates("candidate ventilation scales", candidate_ventilation_scales)
    _require_candidates("candidate CO2 duty factors", candidate_co2_duty_factors)
    _require_candidates("candidate condensation multipliers", candidate_condensation_multipliers)
    _require_co2_mixing_candidates(candidate_co2_mixing_parameters)
    _require_cover_condensation_candidates(candidate_cover_condensation_parameters)

    valid_records, dropped_count = filter_greenlight_replay_records(records)
    if len(valid_records) < 3:
        raise ValueError("at least three valid GreenLight replay records are required")

    objective = objective or GreenLightCalibrationObjective(
        vapour_pressure_weight=1.0,
        heat_residual_weight=0.15,
        vapour_residual_weight=0.15,
        co2_residual_weight=0.15,
    )
    parameters = initial_parameters or calibrate_greenlight_parameters(
        valid_records, installation=installation, project=project
    )
    validation = validate_greenlight_with_parameters(
        valid_records, parameters, installation=installation, project=project
    )
    best_score = objective.score(validation)
    history: list[tuple[str, float, GreenLightCalibrationParameters]] = [("initial", best_score, parameters)]

    grids = (
        ("pipe_heat_transfer_multiplier", candidate_pipe_multipliers),
        ("effective_envelope_u_w_m2_k", candidate_u_w_m2_k),
        ("ventilation_opening_scale", candidate_ventilation_scales),
        ("co2_injection_duty_factor", candidate_co2_duty_factors),
        ("condensation_multiplier", candidate_condensation_multipliers),
    )
    for round_index in range(rounds):
        for field_name, candidates in grids:
            selected_parameters = parameters
            selected_validation = validation
            selected_score = best_score
            for candidate in candidates:
                trial_parameters = replace(parameters, **{field_name: candidate})
                trial_validation = validate_greenlight_with_parameters(
                    valid_records,
                    trial_parameters,
                    installation=installation,
                    project=project,
                )
                trial_score = objective.score(trial_validation)
                if trial_score < selected_score:
                    selected_parameters = trial_parameters
                    selected_validation = trial_validation
                    selected_score = trial_score
            if selected_score < best_score:
                parameters = selected_parameters
                validation = selected_validation
                best_score = selected_score
                history.append((f"round_{round_index + 1}.{field_name}", best_score, parameters))
        selected_parameters = parameters
        selected_validation = validation
        selected_score = best_score
        for candidate in candidate_co2_mixing_parameters:
            trial_parameters = replace(parameters, **_co2_mixing_candidate_fields(candidate))
            trial_validation = validate_greenlight_with_parameters(
                valid_records,
                trial_parameters,
                installation=installation,
                project=project,
            )
            trial_score = objective.score(trial_validation)
            if trial_score < selected_score:
                selected_parameters = trial_parameters
                selected_validation = trial_validation
                selected_score = trial_score
        if selected_score < best_score:
            parameters = selected_parameters
            validation = selected_validation
            best_score = selected_score
            history.append((f"round_{round_index + 1}.co2_local_mixing", best_score, parameters))
        selected_parameters = parameters
        selected_validation = validation
        selected_score = best_score
        for candidate in candidate_cover_condensation_parameters:
            trial_parameters = replace(parameters, **_cover_condensation_candidate_fields(candidate))
            trial_validation = validate_greenlight_with_parameters(
                valid_records,
                trial_parameters,
                installation=installation,
                project=project,
            )
            trial_score = objective.score(trial_validation)
            if trial_score < selected_score:
                selected_parameters = trial_parameters
                selected_validation = trial_validation
                selected_score = trial_score
        if selected_score < best_score:
            parameters = selected_parameters
            validation = selected_validation
            best_score = selected_score
            history.append((f"round_{round_index + 1}.cover_condensation", best_score, parameters))

    optimizer_backend = None
    optimizer_message = None
    optimizer_evaluations = 0
    if use_scipy:
        try:
            optimizer_result = _refine_environment_parameters_with_scipy(
                valid_records,
                parameters,
                objective,
                installation=installation,
                max_evaluations=scipy_max_evaluations,
                project=project,
            )
        except ModuleNotFoundError as exc:
            optimizer_backend = "coordinate_search"
            optimizer_message = str(exc)
        else:
            optimizer_backend = optimizer_result.backend
            optimizer_message = optimizer_result.message
            optimizer_evaluations = optimizer_result.evaluations
            if optimizer_result.score < best_score:
                parameters = _greenlight_parameters_from_dict(optimizer_result.parameters)
                validation = validate_greenlight_with_parameters(
                    valid_records, parameters, installation=installation, project=project
                )
                best_score = optimizer_result.score
                history.append(("scipy_refine", best_score, parameters))

    return GreenLightReplayCalibrationResult(
        installation=installation.upper(),
        parameters=parameters,
        objective=objective,
        score=best_score,
        valid_record_count=len(valid_records),
        dropped_record_count=dropped_count,
        validation=validation,
        score_history=tuple(history),
        optimizer_backend=optimizer_backend,
        optimizer_message=optimizer_message,
        optimizer_evaluations=optimizer_evaluations,
    )


def filter_greenlight_replay_records(
    records: tuple[CalibrationClimateRecord, ...],
) -> tuple[tuple[CalibrationClimateRecord, ...], int]:
    """Keep records that can drive measured-control GreenLight replay."""

    valid = tuple(record for record in records if _record_has_replay_fields(record))
    return valid, len(records) - len(valid)


def validate_greenlight_with_parameters(
    records: tuple[CalibrationClimateRecord, ...],
    parameters: GreenLightCalibrationParameters,
    *,
    installation: str = "HPS",
    project: GreenhouseProject | None = None,
) -> GreenLightValidationResult:
    return simulate_greenlight_open_loop(
        records,
        installation=installation,
        project=project,
        pipe_heat_transfer_multiplier=parameters.pipe_heat_transfer_multiplier,
        effective_envelope_u_w_m2_k=parameters.effective_envelope_u_w_m2_k,
        ventilation_opening_scale=parameters.ventilation_opening_scale,
        vent_area_multiplier=parameters.vent_area_multiplier,
        vent_discharge_coefficient=parameters.vent_discharge_coefficient,
        vent_flow_resistance_coefficient=parameters.vent_flow_resistance_coefficient,
        co2_capacity_multiplier=parameters.co2_capacity_multiplier,
        co2_ventilation_loss_multiplier=parameters.co2_ventilation_loss_multiplier,
        co2_injection_timing_blend=parameters.co2_injection_timing_blend,
        co2_pulse_gain=parameters.co2_pulse_gain,
        co2_pulse_time_constant_s=parameters.co2_pulse_time_constant_s,
        co2_local_volume_fraction=parameters.co2_local_volume_fraction,
        co2_local_exchange_rate_s=parameters.co2_local_exchange_rate_s,
        co2_local_injection_capture_fraction=parameters.co2_local_injection_capture_fraction,
        co2_sensor_global_weight=parameters.co2_sensor_global_weight,
        dynamic_condensation_enabled=parameters.dynamic_condensation_enabled,
        cover_condensation_area_fraction=parameters.cover_condensation_area_fraction,
        cover_condensation_air_temperature_weight=parameters.cover_condensation_air_temperature_weight,
        cover_condensation_time_constant_s=parameters.cover_condensation_time_constant_s,
        cover_condensation_heat_exchange_base_w_m2_k=parameters.cover_condensation_heat_exchange_base_w_m2_k,
        cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s=parameters.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s,
        co2_injection_duty_factor=parameters.co2_injection_duty_factor,
        condensation_multiplier=parameters.condensation_multiplier,
    )


def _refine_environment_parameters_with_scipy(
    records: tuple[CalibrationClimateRecord, ...],
    parameters: GreenLightCalibrationParameters,
    objective: GreenLightCalibrationObjective,
    *,
    installation: str,
    max_evaluations: int,
    project: GreenhouseProject | None = None,
):
    optimizer_parameters = (
        BoundedParameter(
            "pipe_heat_transfer_multiplier",
            parameters.pipe_heat_transfer_multiplier,
            lower_bound=0.35,
            upper_bound=2.5,
        ),
        BoundedParameter(
            "effective_envelope_u_w_m2_k",
            parameters.effective_envelope_u_w_m2_k,
            lower_bound=0.8,
            upper_bound=4.5,
        ),
        BoundedParameter(
            "ventilation_opening_scale",
            parameters.ventilation_opening_scale,
            lower_bound=0.1,
            upper_bound=1.5,
        ),
        BoundedParameter(
            "vent_area_multiplier",
            parameters.vent_area_multiplier,
            lower_bound=0.75,
            upper_bound=3.0,
        ),
        BoundedParameter(
            "vent_discharge_coefficient",
            parameters.vent_discharge_coefficient,
            lower_bound=0.5,
            upper_bound=1.2,
        ),
        BoundedParameter(
            "vent_flow_resistance_coefficient",
            parameters.vent_flow_resistance_coefficient,
            lower_bound=0.0,
            upper_bound=120.0,
        ),
        BoundedParameter(
            "co2_injection_duty_factor",
            parameters.co2_injection_duty_factor,
            lower_bound=0.0,
            upper_bound=1.0,
        ),
        BoundedParameter(
            "co2_capacity_multiplier",
            parameters.co2_capacity_multiplier,
            lower_bound=0.5,
            upper_bound=2.0,
        ),
        BoundedParameter(
            "co2_ventilation_loss_multiplier",
            parameters.co2_ventilation_loss_multiplier,
            lower_bound=0.25,
            upper_bound=1.5,
        ),
        BoundedParameter(
            "co2_injection_timing_blend",
            parameters.co2_injection_timing_blend,
            lower_bound=0.0,
            upper_bound=1.0,
        ),
        BoundedParameter(
            "co2_pulse_gain",
            parameters.co2_pulse_gain,
            lower_bound=0.0,
            upper_bound=3.0,
        ),
        BoundedParameter(
            "co2_pulse_time_constant_s",
            parameters.co2_pulse_time_constant_s,
            lower_bound=60.0,
            upper_bound=1800.0,
        ),
        BoundedParameter(
            "co2_local_volume_fraction",
            parameters.co2_local_volume_fraction,
            lower_bound=0.05,
            upper_bound=1.0,
        ),
        BoundedParameter(
            "co2_local_exchange_rate_s",
            parameters.co2_local_exchange_rate_s,
            lower_bound=0.0,
            upper_bound=0.03,
        ),
        BoundedParameter(
            "co2_local_injection_capture_fraction",
            parameters.co2_local_injection_capture_fraction,
            lower_bound=0.0,
            upper_bound=1.0,
        ),
        BoundedParameter(
            "co2_sensor_global_weight",
            parameters.co2_sensor_global_weight,
            lower_bound=0.0,
            upper_bound=1.0,
        ),
        BoundedParameter(
            "condensation_multiplier",
            parameters.condensation_multiplier,
            lower_bound=0.0,
            upper_bound=4.0,
        ),
        BoundedParameter(
            "dynamic_condensation_enabled",
            1.0 if parameters.dynamic_condensation_enabled else 0.0,
            lower_bound=0.0,
            upper_bound=1.0,
        ),
        BoundedParameter(
            "cover_condensation_area_fraction",
            parameters.cover_condensation_area_fraction,
            lower_bound=0.05,
            upper_bound=1.0,
        ),
        BoundedParameter(
            "cover_condensation_air_temperature_weight",
            parameters.cover_condensation_air_temperature_weight,
            lower_bound=0.0,
            upper_bound=0.8,
        ),
        BoundedParameter(
            "cover_condensation_time_constant_s",
            parameters.cover_condensation_time_constant_s,
            lower_bound=300.0,
            upper_bound=7200.0,
        ),
        BoundedParameter(
            "cover_condensation_heat_exchange_base_w_m2_k",
            parameters.cover_condensation_heat_exchange_base_w_m2_k,
            lower_bound=0.5,
            upper_bound=8.0,
        ),
        BoundedParameter(
            "cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s",
            parameters.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s,
            lower_bound=0.0,
            upper_bound=3.5,
        ),
    )

    def score(values: dict[str, float]) -> float:
        trial_parameters = _greenlight_parameters_from_dict(values)
        trial_validation = validate_greenlight_with_parameters(
            records, trial_parameters, installation=installation, project=project
        )
        return objective.score(trial_validation)

    return minimize_bounded_parameters(
        score,
        optimizer_parameters,
        options=BoundedOptimizationOptions(max_evaluations=max_evaluations, tolerance=5.0e-3),
    )


def _greenlight_parameters_from_dict(values: dict[str, float]) -> GreenLightCalibrationParameters:
    return GreenLightCalibrationParameters(
        pipe_heat_transfer_multiplier=values["pipe_heat_transfer_multiplier"],
        effective_envelope_u_w_m2_k=values["effective_envelope_u_w_m2_k"],
        ventilation_opening_scale=values["ventilation_opening_scale"],
        co2_injection_duty_factor=values["co2_injection_duty_factor"],
        condensation_multiplier=values["condensation_multiplier"],
        vent_area_multiplier=values.get("vent_area_multiplier", 1.0),
        vent_discharge_coefficient=values.get("vent_discharge_coefficient", 0.75),
        vent_flow_resistance_coefficient=values.get("vent_flow_resistance_coefficient", 0.0),
        co2_capacity_multiplier=values.get("co2_capacity_multiplier", 1.0),
        co2_ventilation_loss_multiplier=values.get("co2_ventilation_loss_multiplier", 1.0),
        co2_injection_timing_blend=values.get("co2_injection_timing_blend", 0.0),
        co2_pulse_gain=values.get("co2_pulse_gain", 0.0),
        co2_pulse_time_constant_s=values.get("co2_pulse_time_constant_s", 300.0),
        co2_local_volume_fraction=values.get("co2_local_volume_fraction", 1.0),
        co2_local_exchange_rate_s=values.get("co2_local_exchange_rate_s", 0.0),
        co2_local_injection_capture_fraction=values.get("co2_local_injection_capture_fraction", 0.0),
        co2_sensor_global_weight=values.get("co2_sensor_global_weight", 1.0),
        dynamic_condensation_enabled=values.get("dynamic_condensation_enabled", 0.0) >= 0.5,
        cover_condensation_area_fraction=values.get("cover_condensation_area_fraction", 1.0),
        cover_condensation_air_temperature_weight=values.get("cover_condensation_air_temperature_weight", 0.35),
        cover_condensation_time_constant_s=values.get("cover_condensation_time_constant_s", 1800.0),
        cover_condensation_heat_exchange_base_w_m2_k=values.get("cover_condensation_heat_exchange_base_w_m2_k", 2.8),
        cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s=values.get(
            "cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s",
            1.2,
        ),
    )


def write_greenlight_replay_calibration_outputs(
    result: GreenLightReplayCalibrationResult,
    output_dir: str | Path,
) -> tuple[Path, Path, Path]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    parameters_path = output_path / "parameters.json"
    report_path = output_path / "calibration_report.md"
    csv_path, _validation_report = write_greenlight_validation_outputs(result.validation, output_path / "validation")
    parameters_payload = {
        "installation": result.installation,
        "score": result.score,
        "valid_record_count": result.valid_record_count,
        "dropped_record_count": result.dropped_record_count,
        "optimizer": {
            "backend": result.optimizer_backend,
            "message": result.optimizer_message,
            "evaluations": result.optimizer_evaluations,
        },
        "objective": {
            "temperature_weight": result.objective.temperature_weight,
            "humidity_weight": result.objective.humidity_weight,
            "vapour_pressure_weight": result.objective.vapour_pressure_weight,
            "co2_weight": result.objective.co2_weight,
            "heat_residual_weight": result.objective.heat_residual_weight,
            "vapour_residual_weight": result.objective.vapour_residual_weight,
            "co2_residual_weight": result.objective.co2_residual_weight,
            "temperature_scale_c": result.objective.temperature_scale_c,
            "humidity_scale_percent": result.objective.humidity_scale_percent,
            "vapour_pressure_scale_pa": result.objective.vapour_pressure_scale_pa,
            "co2_scale_ppm": result.objective.co2_scale_ppm,
            "heat_residual_scale_w_m2": result.objective.heat_residual_scale_w_m2,
            "vapour_residual_scale_kg_m2_s": result.objective.vapour_residual_scale_kg_m2_s,
            "co2_residual_scale_mg_m2_s": result.objective.co2_residual_scale_mg_m2_s,
            "regime_weight": result.objective.regime_weight,
        },
        "parameters": _greenlight_parameters_payload(result.parameters),
        "score_history": [
            {
                "step": step,
                "score": score,
                "parameters": _greenlight_parameters_payload(parameters),
            }
            for step, score, parameters in result.score_history
        ],
        "regime_metrics": _metrics_payload(result.validation.regime_metrics()),
        "residual_attribution": result.validation.residual_summary().as_dict(),
    }
    parameters_path.write_text(json.dumps(parameters_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_replay_calibration_report(result, report_path, validation_csv=csv_path)
    return parameters_path, report_path, csv_path


def _greenlight_parameters_payload(parameters: GreenLightCalibrationParameters) -> dict[str, float | bool | None]:
    return {
        "pipe_heat_transfer_multiplier": parameters.pipe_heat_transfer_multiplier,
        "effective_envelope_u_w_m2_k": parameters.effective_envelope_u_w_m2_k,
        "ventilation_opening_scale": parameters.ventilation_opening_scale,
        "vent_area_multiplier": parameters.vent_area_multiplier,
        "vent_discharge_coefficient": parameters.vent_discharge_coefficient,
        "vent_flow_resistance_coefficient": parameters.vent_flow_resistance_coefficient,
        "co2_capacity_multiplier": parameters.co2_capacity_multiplier,
        "co2_ventilation_loss_multiplier": parameters.co2_ventilation_loss_multiplier,
        "co2_injection_timing_blend": parameters.co2_injection_timing_blend,
        "co2_pulse_gain": parameters.co2_pulse_gain,
        "co2_pulse_time_constant_s": parameters.co2_pulse_time_constant_s,
        "co2_local_volume_fraction": parameters.co2_local_volume_fraction,
        "co2_local_exchange_rate_s": parameters.co2_local_exchange_rate_s,
        "co2_local_injection_capture_fraction": parameters.co2_local_injection_capture_fraction,
        "co2_sensor_global_weight": parameters.co2_sensor_global_weight,
        "dynamic_condensation_enabled": parameters.dynamic_condensation_enabled,
        "cover_condensation_area_fraction": parameters.cover_condensation_area_fraction,
        "cover_condensation_air_temperature_weight": parameters.cover_condensation_air_temperature_weight,
        "cover_condensation_time_constant_s": parameters.cover_condensation_time_constant_s,
        "cover_condensation_heat_exchange_base_w_m2_k": parameters.cover_condensation_heat_exchange_base_w_m2_k,
        "cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s": (
            parameters.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s
        ),
        "co2_injection_duty_factor": parameters.co2_injection_duty_factor,
        "condensation_multiplier": parameters.condensation_multiplier,
    }


def calibrate_and_validate_greenlight(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str = "HPS",
    train_hours: float = 24.0,
    validation_hours: float = 24.0,
) -> GreenLightCalibrationSplitResult:
    train_records, validation_records = split_calibration_records(
        records,
        train_hours=train_hours,
        validation_hours=validation_hours,
    )
    parameters = calibrate_greenlight_parameters(train_records, installation=installation)
    return GreenLightCalibrationSplitResult(
        installation=installation.upper(),
        parameters=parameters,
        train=validate_greenlight_with_parameters(train_records, parameters, installation=installation),
        validation=validate_greenlight_with_parameters(validation_records, parameters, installation=installation),
    )


def split_calibration_records(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    train_hours: float,
    validation_hours: float,
) -> tuple[tuple[CalibrationClimateRecord, ...], tuple[CalibrationClimateRecord, ...]]:
    if train_hours <= 0.0:
        raise ValueError("train_hours must be positive")
    if validation_hours <= 0.0:
        raise ValueError("validation_hours must be positive")
    if len(records) < 3:
        raise ValueError("at least three records are required")
    train_stop_s = records[0].time_s + train_hours * 3600.0
    validation_stop_s = train_stop_s + validation_hours * 3600.0
    train = tuple(record for record in records if record.time_s <= train_stop_s)
    validation = tuple(record for record in records if train_stop_s <= record.time_s <= validation_stop_s)
    if len(train) < 2:
        raise ValueError("train split must contain at least two records")
    if len(validation) < 2:
        raise ValueError("validation split must contain at least two records")
    return train, validation


def write_greenlight_validation_outputs(result: GreenLightValidationResult, output_dir: str | Path) -> tuple[Path, Path]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    csv_path = output_path / "timeseries.csv"
    residuals_path = output_path / "residuals.csv"
    humidity_controls_path = output_path / "humidity_control_inference.csv"
    report_path = output_path / "report.md"
    plot_path = output_path / "comparison.png"
    _write_samples_csv(result.samples, csv_path)
    _write_residuals_csv(result.residual_attribution(), residuals_path)
    _write_humidity_control_inference_csv(result.humidity_control_inference(), humidity_controls_path)
    plot_written = _write_comparison_plot(result.samples, plot_path)
    _write_report(result, report_path, plot_written=plot_written)
    return csv_path, report_path


def _write_samples_csv(samples: tuple[GreenLightSimulationSample, ...], path: Path) -> None:
    fieldnames = tuple(GreenLightSimulationSample.__dataclass_fields__)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for sample in samples:
            writer.writerow({name: getattr(sample, name) for name in fieldnames})


def _write_residuals_csv(samples: tuple[GreenLightResidualAttributionSample, ...], path: Path) -> None:
    fieldnames = tuple(GreenLightResidualAttributionSample.__dataclass_fields__)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for sample in samples:
            writer.writerow({name: getattr(sample, name) for name in fieldnames})


def _write_humidity_control_inference_csv(samples: tuple[GreenLightHumidityControlInferenceSample, ...], path: Path) -> None:
    fieldnames = tuple(GreenLightHumidityControlInferenceSample.__dataclass_fields__)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for sample in samples:
            writer.writerow({name: getattr(sample, name) for name in fieldnames})


def _write_report(result: GreenLightValidationResult, path: Path, *, plot_written: bool = False) -> None:
    lines = [
        "# GreenLight Real-Data Validation",
        "",
        f"- Installation: `{result.installation}`",
        f"- Project: `{result.project.project_id}`",
        f"- Samples: {len(result.samples)}",
        f"- Pipe heat transfer multiplier: {result.pipe_heat_transfer_multiplier:.3g}",
        f"- Effective envelope U: {result.effective_envelope_u_w_m2_k:.3g} W m-2 K-1",
        f"- Ventilation opening scale: {result.ventilation_opening_scale:.3g}",
        f"- Vent area multiplier: {result.vent_area_multiplier:.3g}",
        f"- Vent discharge coefficient: {result.vent_discharge_coefficient:.3g}",
        f"- Vent flow resistance coefficient: {result.vent_flow_resistance_coefficient:.3g}",
        f"- CO2 capacity multiplier: {result.co2_capacity_multiplier:.3g}",
        f"- CO2 ventilation loss multiplier: {result.co2_ventilation_loss_multiplier:.3g}",
        f"- CO2 injection timing blend: {result.co2_injection_timing_blend:.3g}",
        f"- CO2 pulse gain: {result.co2_pulse_gain:.3g}",
        f"- CO2 pulse time constant: {result.co2_pulse_time_constant_s:.3g} s",
        f"- CO2 local volume fraction: {result.co2_local_volume_fraction:.3g}",
        f"- CO2 local exchange rate: {result.co2_local_exchange_rate_s:.3g} s-1",
        f"- CO2 local injection capture fraction: {result.co2_local_injection_capture_fraction:.3g}",
        f"- CO2 sensor global weight: {result.co2_sensor_global_weight:.3g}",
        f"- Dynamic cover condensation enabled: {result.dynamic_condensation_enabled}",
        f"- Cover condensation area fraction: {result.cover_condensation_area_fraction:.3g}",
        f"- Cover condensation air temperature weight: {result.cover_condensation_air_temperature_weight:.3g}",
        f"- Cover condensation time constant: {result.cover_condensation_time_constant_s:.3g} s",
        f"- Cover condensation base heat exchange: {result.cover_condensation_heat_exchange_base_w_m2_k:.3g} W m-2 K-1",
        f"- Cover condensation wind heat exchange gain: {result.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s:.3g} W m-2 K-1 per m s-1",
        f"- CO2 injection duty factor: {result.co2_injection_duty_factor:.3g}",
        f"- Condensation multiplier: {result.condensation_multiplier:.3g}",
        f"- Assessment: **{result.assessment()}**",
        "",
        "| Variable | RMSE | MAE | Bias | Mean observed | Mean simulated |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for variable, metrics in result.metrics.items():
        lines.append(
            f"| `{variable}` | {metrics.rmse:.3g} | {metrics.mae:.3g} | {metrics.bias:.3g} | "
            f"{metrics.mean_observed:.3g} | {metrics.mean_predicted:.3g} |"
        )
    _append_dynamic_metrics_table(lines, result.dynamic_metrics())
    _append_residual_attribution_table(lines, result.residual_summary())
    _append_humidity_control_inference_table(lines, result.humidity_control_inference())
    _append_regime_metrics_table(lines, result.regime_metrics())
    if plot_written:
        lines.extend(["", "## Plot", "", "![Measured versus simulated comparison](comparison.png)"])
    lines.extend(
        [
            "",
            "## Interpretation",
            "",
            "This is an open-loop comparison driven by measured weather and measured actuator states.",
            "The heating input uses GreenLight pipe lengths and diameters with a calibrated heat-transfer multiplier.",
            "The envelope U is an effective compartment value that accounts for roof exposure and neighbouring indoor boundaries.",
            "Ventilation uses measured vent positions with a bounded effective-opening scale.",
            "CO2 injection uses the documented 720 mg/s per compartment capacity and a fitted duty factor for momentary on/off samples.",
            "Condensation is represented as a physically signed vapour sink to an estimated cover temperature.",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_greenlight_calibration_split_report(result: GreenLightCalibrationSplitResult, output_dir: str | Path) -> Path:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    report_path = output_path / "calibration_report.md"
    lines = [
        "# GreenLight Train/Validation Calibration",
        "",
        f"- Installation: `{result.installation}`",
        f"- Pipe heat transfer multiplier: {result.parameters.pipe_heat_transfer_multiplier:.3g}",
        f"- Effective envelope U: {result.parameters.effective_envelope_u_w_m2_k:.3g} W m-2 K-1",
        f"- Ventilation opening scale: {result.parameters.ventilation_opening_scale:.3g}",
        f"- Vent area multiplier: {result.parameters.vent_area_multiplier:.3g}",
        f"- Vent discharge coefficient: {result.parameters.vent_discharge_coefficient:.3g}",
        f"- Vent flow resistance coefficient: {result.parameters.vent_flow_resistance_coefficient:.3g}",
        f"- CO2 capacity multiplier: {result.parameters.co2_capacity_multiplier:.3g}",
        f"- CO2 ventilation loss multiplier: {result.parameters.co2_ventilation_loss_multiplier:.3g}",
        f"- CO2 injection timing blend: {result.parameters.co2_injection_timing_blend:.3g}",
        f"- CO2 pulse gain: {result.parameters.co2_pulse_gain:.3g}",
        f"- CO2 pulse time constant: {result.parameters.co2_pulse_time_constant_s:.3g} s",
        f"- CO2 local volume fraction: {result.parameters.co2_local_volume_fraction:.3g}",
        f"- CO2 local exchange rate: {result.parameters.co2_local_exchange_rate_s:.3g} s-1",
        f"- CO2 local injection capture fraction: {result.parameters.co2_local_injection_capture_fraction:.3g}",
        f"- CO2 sensor global weight: {result.parameters.co2_sensor_global_weight:.3g}",
        f"- Dynamic cover condensation enabled: {result.parameters.dynamic_condensation_enabled}",
        f"- Cover condensation area fraction: {result.parameters.cover_condensation_area_fraction:.3g}",
        f"- Cover condensation air temperature weight: {result.parameters.cover_condensation_air_temperature_weight:.3g}",
        f"- Cover condensation time constant: {result.parameters.cover_condensation_time_constant_s:.3g} s",
        f"- Cover condensation base heat exchange: {result.parameters.cover_condensation_heat_exchange_base_w_m2_k:.3g} W m-2 K-1",
        f"- Cover condensation wind heat exchange gain: {result.parameters.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s:.3g} W m-2 K-1 per m s-1",
        f"- CO2 injection duty factor: {result.parameters.co2_injection_duty_factor:.3g}",
        f"- Condensation multiplier: {result.parameters.condensation_multiplier:.3g}",
        "",
        "| Split | Variable | RMSE | MAE | Bias | Mean observed | Mean simulated | Assessment |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for split_name, split_result in (("train", result.train), ("validation", result.validation)):
        for variable, metrics in split_result.metrics.items():
            lines.append(
                f"| {split_name} | `{variable}` | {metrics.rmse:.3g} | {metrics.mae:.3g} | {metrics.bias:.3g} | "
                f"{metrics.mean_observed:.3g} | {metrics.mean_predicted:.3g} | {split_result.assessment()} |"
            )
    _append_regime_metrics_table(lines, result.validation.regime_metrics())
    lines.extend(
        [
            "",
            "## Notes",
            "",
            "Parameters are fitted only on the train split and reused unchanged on the validation split.",
            "This report is intended to expose overfitting and parameter identifiability issues before deeper model changes.",
        ]
    )
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_path


def _write_comparison_plot(samples: tuple[GreenLightSimulationSample, ...], path: Path) -> bool:
    try:
        os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib-cache")
        import matplotlib

        matplotlib.use("Agg")
        from matplotlib import pyplot as plt
    except ModuleNotFoundError:
        return False

    hours = tuple(sample.time_s / 3600.0 for sample in samples)
    fig, axes = plt.subplots(4, 1, figsize=(10, 10), sharex=True)
    series = (
        (
            "Air temperature (C)",
            tuple(sample.measured_air_temperature_c for sample in samples),
            tuple(sample.simulated_air_temperature_c for sample in samples),
        ),
        (
            "Relative humidity (%)",
            tuple(sample.measured_relative_humidity_percent for sample in samples),
            tuple(sample.simulated_relative_humidity_percent for sample in samples),
        ),
        (
            "Vapour pressure (Pa)",
            tuple(sample.measured_vapour_pressure_pa for sample in samples),
            tuple(sample.simulated_vapour_pressure_pa for sample in samples),
        ),
        (
            "CO2 (ppm)",
            tuple(sample.measured_co2_ppm for sample in samples),
            tuple(sample.simulated_co2_ppm for sample in samples),
        ),
    )
    for axis, (label, measured, simulated) in zip(axes, series, strict=True):
        axis.plot(hours, measured, label="measured", color="#1f77b4", linewidth=1.4)
        axis.plot(hours, simulated, label="simulated", color="#d62728", linewidth=1.4)
        axis.set_ylabel(label)
        axis.grid(True, alpha=0.25)
    axes[-1].set_xlabel("Time (h)")
    axes[0].legend(loc="best")
    fig.tight_layout()
    fig.savefig(path, dpi=140)
    plt.close(fig)
    return True


def _require_candidates(name: str, candidates: tuple[float, ...]) -> None:
    if not candidates:
        raise ValueError(f"{name} must not be empty")


def _require_co2_mixing_candidates(candidates: tuple[tuple[float, float, float, float], ...]) -> None:
    if not candidates:
        raise ValueError("candidate CO2 mixing parameters must not be empty")
    for candidate in candidates:
        CO2MixingDefinition(
            local_volume_fraction=candidate[0],
            exchange_rate_s=candidate[1],
            injection_capture_fraction=candidate[2],
            sensor_global_weight=candidate[3],
        ).validate()


def _require_cover_condensation_candidates(candidates: tuple[tuple[bool, float, float, float, float, float], ...]) -> None:
    if not candidates:
        raise ValueError("candidate cover condensation parameters must not be empty")
    for candidate in candidates:
        envelope = build_greenlight_project("HPS").envelope
        replace(envelope, **_cover_condensation_envelope_candidate_fields(candidate)).validate()


def _co2_mixing_candidate_fields(candidate: tuple[float, float, float, float]) -> dict[str, float]:
    return {
        "co2_local_volume_fraction": candidate[0],
        "co2_local_exchange_rate_s": candidate[1],
        "co2_local_injection_capture_fraction": candidate[2],
        "co2_sensor_global_weight": candidate[3],
    }


def _cover_condensation_candidate_fields(candidate: tuple[bool, float, float, float, float, float]) -> dict[str, float | bool]:
    return {
        "dynamic_condensation_enabled": candidate[0],
        "cover_condensation_area_fraction": candidate[1],
        "cover_condensation_air_temperature_weight": candidate[2],
        "cover_condensation_time_constant_s": candidate[3],
        "cover_condensation_heat_exchange_base_w_m2_k": candidate[4],
        "cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s": candidate[5],
    }


def _cover_condensation_envelope_candidate_fields(candidate: tuple[bool, float, float, float, float, float]) -> dict[str, float | bool]:
    return {
        "cover_condensation_enabled": candidate[0],
        "cover_condensation_area_fraction": candidate[1],
        "cover_condensation_air_temperature_weight": candidate[2],
        "cover_condensation_time_constant_s": candidate[3],
        "cover_condensation_heat_exchange_base_w_m2_k": candidate[4],
        "cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s": candidate[5],
    }


def _write_replay_calibration_report(
    result: GreenLightReplayCalibrationResult,
    path: Path,
    *,
    validation_csv: Path,
) -> None:
    lines = [
        "# GreenLight Measured-Replay Calibration",
        "",
        f"- Installation: `{result.installation}`",
        f"- Objective score: {result.score:.4g}",
        f"- Valid records: {result.valid_record_count}",
        f"- Dropped records: {result.dropped_record_count}",
        f"- Validation CSV: `{validation_csv}`",
    ]
    if result.optimizer_backend:
        lines.append(f"- Optimizer: `{result.optimizer_backend}`")
        lines.append(f"- Optimizer evaluations: {result.optimizer_evaluations}")
        if result.optimizer_message:
            lines.append(f"- Optimizer message: {result.optimizer_message}")
    lines.extend(
        [
            "",
            "## Objective",
            "",
            f"- Temperature weight: {result.objective.temperature_weight:.3g}",
            f"- Humidity weight: {result.objective.humidity_weight:.3g}",
            f"- Vapour pressure weight: {result.objective.vapour_pressure_weight:.3g}",
            f"- CO2 weight: {result.objective.co2_weight:.3g}",
            f"- Heat residual weight: {result.objective.heat_residual_weight:.3g}",
            f"- Vapour residual weight: {result.objective.vapour_residual_weight:.3g}",
            f"- CO2 residual weight: {result.objective.co2_residual_weight:.3g}",
            "",
            "## Parameters",
            "",
            f"- Pipe heat transfer multiplier: {result.parameters.pipe_heat_transfer_multiplier:.3g}",
            f"- Effective envelope U: {result.parameters.effective_envelope_u_w_m2_k:.3g} W m-2 K-1",
            f"- Ventilation opening scale: {result.parameters.ventilation_opening_scale:.3g}",
            f"- Vent area multiplier: {result.parameters.vent_area_multiplier:.3g}",
            f"- Vent discharge coefficient: {result.parameters.vent_discharge_coefficient:.3g}",
            f"- Vent flow resistance coefficient: {result.parameters.vent_flow_resistance_coefficient:.3g}",
            f"- CO2 capacity multiplier: {result.parameters.co2_capacity_multiplier:.3g}",
            f"- CO2 ventilation loss multiplier: {result.parameters.co2_ventilation_loss_multiplier:.3g}",
            f"- CO2 injection timing blend: {result.parameters.co2_injection_timing_blend:.3g}",
            f"- CO2 pulse gain: {result.parameters.co2_pulse_gain:.3g}",
            f"- CO2 pulse time constant: {result.parameters.co2_pulse_time_constant_s:.3g} s",
            f"- CO2 local volume fraction: {result.parameters.co2_local_volume_fraction:.3g}",
            f"- CO2 local exchange rate: {result.parameters.co2_local_exchange_rate_s:.3g} s-1",
            f"- CO2 local injection capture fraction: {result.parameters.co2_local_injection_capture_fraction:.3g}",
            f"- CO2 sensor global weight: {result.parameters.co2_sensor_global_weight:.3g}",
            f"- Dynamic cover condensation enabled: {result.parameters.dynamic_condensation_enabled}",
            f"- Cover condensation area fraction: {result.parameters.cover_condensation_area_fraction:.3g}",
            f"- Cover condensation air temperature weight: {result.parameters.cover_condensation_air_temperature_weight:.3g}",
            f"- Cover condensation time constant: {result.parameters.cover_condensation_time_constant_s:.3g} s",
            f"- Cover condensation base heat exchange: {result.parameters.cover_condensation_heat_exchange_base_w_m2_k:.3g} W m-2 K-1",
            f"- Cover condensation wind heat exchange gain: {result.parameters.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s:.3g} W m-2 K-1 per m s-1",
            f"- CO2 injection duty factor: {result.parameters.co2_injection_duty_factor:.3g}",
            f"- Condensation multiplier: {result.parameters.condensation_multiplier:.3g}",
            "",
            "## Metrics",
            "",
            "| Variable | RMSE | MAE | Bias | Mean observed | Mean simulated |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for variable, metrics in result.validation.metrics.items():
        lines.append(
            f"| `{variable}` | {metrics.rmse:.3g} | {metrics.mae:.3g} | {metrics.bias:.3g} | "
            f"{metrics.mean_observed:.3g} | {metrics.mean_predicted:.3g} |"
        )
    _append_regime_metrics_table(lines, result.validation.regime_metrics())
    if result.score_history:
        lines.extend(
            [
                "",
                "## Score History",
                "",
                "| Step | Score | Pipe multiplier | Effective U | Opening gain | Area multiplier | Cd | Flow resistance | CO2 capacity | CO2 vent loss | CO2 timing | CO2 pulse gain | CO2 pulse tau | CO2 local volume | CO2 local exchange | CO2 local capture | CO2 sensor global | Dynamic condensation | Cover area | Cover air weight | Cover tau | Cover h base | Cover h wind | CO2 duty | Condensation |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for step, score, parameters in result.score_history:
            lines.append(
                f"| `{step}` | {score:.4g} | {parameters.pipe_heat_transfer_multiplier:.3g} | "
                f"{parameters.effective_envelope_u_w_m2_k:.3g} | {parameters.ventilation_opening_scale:.3g} | "
                f"{parameters.vent_area_multiplier:.3g} | {parameters.vent_discharge_coefficient:.3g} | "
                f"{parameters.vent_flow_resistance_coefficient:.3g} | "
                f"{parameters.co2_capacity_multiplier:.3g} | {parameters.co2_ventilation_loss_multiplier:.3g} | "
                f"{parameters.co2_injection_timing_blend:.3g} | "
                f"{parameters.co2_pulse_gain:.3g} | {parameters.co2_pulse_time_constant_s:.3g} | "
                f"{parameters.co2_local_volume_fraction:.3g} | {parameters.co2_local_exchange_rate_s:.3g} | "
                f"{parameters.co2_local_injection_capture_fraction:.3g} | {parameters.co2_sensor_global_weight:.3g} | "
                f"{parameters.dynamic_condensation_enabled} | {parameters.cover_condensation_area_fraction:.3g} | "
                f"{parameters.cover_condensation_air_temperature_weight:.3g} | "
                f"{parameters.cover_condensation_time_constant_s:.3g} | "
                f"{parameters.cover_condensation_heat_exchange_base_w_m2_k:.3g} | "
                f"{parameters.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s:.3g} | "
                f"{parameters.co2_injection_duty_factor:.3g} | {parameters.condensation_multiplier:.3g} |"
            )
    lines.extend(
        [
            "",
            "## Replay Inputs",
            "",
            "The replay uses measured outdoor weather and measured actuator states from the GreenLight raw dataset:",
            "vent openings, screen positions, lighting fraction, pipe temperatures and CO2 injection state.",
            "Records missing required outdoor or indoor target variables are removed before calibration.",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _append_regime_metrics_table(lines: list[str], regime_metrics: dict[str, dict[str, RegressionMetrics]]) -> None:
    if not regime_metrics:
        return
    lines.extend(
        [
            "",
            "## Operating Regime Diagnostics",
            "",
            "| Regime | Variable | Samples | RMSE | MAE | Bias | Mean observed | Mean simulated |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for regime_name, metrics_by_variable in regime_metrics.items():
        for variable, metrics in metrics_by_variable.items():
            lines.append(
                f"| `{regime_name}` | `{variable}` | {metrics.count} | {metrics.rmse:.3g} | "
                f"{metrics.mae:.3g} | {metrics.bias:.3g} | {metrics.mean_observed:.3g} | "
                f"{metrics.mean_predicted:.3g} |"
            )


def _append_dynamic_metrics_table(lines: list[str], dynamic_metrics: dict[str, DynamicRegressionMetrics]) -> None:
    if not dynamic_metrics:
        return
    lines.extend(
        [
            "",
            "## Dynamic Diagnostics",
            "",
            "| Variable | Level RMSE | Increment RMSE | Increment-rate RMSE h-1 | Final error | Drift day-1 | Max abs error |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for variable, metrics in dynamic_metrics.items():
        lines.append(
            f"| `{variable}` | {metrics.level.rmse:.3g} | {metrics.increments.rmse:.3g} | "
            f"{metrics.increment_rates_per_s.rmse * 3600.0:.3g} | {metrics.drift.final_error:.3g} | "
            f"{metrics.drift.drift_per_hour * 24.0:.3g} | {metrics.drift.max_abs_error:.3g} |"
        )

    window_rows = [
        (variable, window)
        for variable, metrics in dynamic_metrics.items()
        for window in metrics.windows
    ]
    if not window_rows:
        return
    lines.extend(
        [
            "",
            "### Horizon Windows",
            "",
            "| Variable | Window | Samples | RMSE | MAE | Bias |",
            "| --- | --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for variable, window in window_rows:
        metrics = window.metrics
        lines.append(
            f"| `{variable}` | `{window.label}` | {metrics.count} | {metrics.rmse:.3g} | "
            f"{metrics.mae:.3g} | {metrics.bias:.3g} |"
        )


def _append_residual_attribution_table(lines: list[str], summary: GreenLightResidualSummary) -> None:
    if summary.sample_count == 0:
        return
    rows = (
        ("Heat correction", "W m-2", summary.heat_correction_w_m2),
        ("Vapour source", "kg m-2 s-1", summary.vapour_source_kg_m2_s),
        ("CO2 source", "mg m-2 s-1", summary.co2_source_mg_m2_s),
    )
    lines.extend(
        [
            "",
            "## Residual Attribution",
            "",
            "Equivalent hidden source terms inferred from measured minus simulated increments.",
            "Positive means the model is missing a source or underestimating a gain; negative means the model is missing a sink or overestimating a gain.",
            "",
            "| Term | Unit | Samples | Mean | Mean abs | RMS | Min | Max |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for label, unit, stats in rows:
        lines.append(
            f"| {label} | `{unit}` | {stats.count} | {stats.mean:.3g} | {stats.mean_abs:.3g} | "
            f"{stats.rms:.3g} | {stats.minimum:.3g} | {stats.maximum:.3g} |"
        )


def _append_humidity_control_inference_table(
    lines: list[str],
    schedule: tuple[GreenLightHumidityControlInferenceSample, ...],
) -> None:
    if not schedule:
        return
    dehumidification = tuple(sample.inferred_dehumidification_kg_m2_s for sample in schedule)
    fogging = tuple(sample.inferred_fogging_kg_m2_s for sample in schedule)
    unexplained_sink = tuple(sample.unexplained_vapour_sink_kg_m2_s for sample in schedule)
    unexplained_source = tuple(sample.unexplained_vapour_source_kg_m2_s for sample in schedule)
    dehumidifier_steps = sum(1 for value in dehumidification if value > 0.0)
    fogging_steps = sum(1 for value in fogging if value > 0.0)
    lines.extend(
        [
            "",
            "## Hidden Humidity-Control Inference",
            "",
            "Equivalent controls inferred from vapour residuals using bounded nominal equipment capacity.",
            "This is a diagnostic schedule, not an input used by the open-loop replay.",
            "",
            "| Signal | Active steps | Mean kg m-2 s-1 | Max kg m-2 s-1 | Unexplained mean kg m-2 s-1 |",
            "| --- | ---: | ---: | ---: | ---: |",
            (
                f"| Dehumidification | {dehumidifier_steps} | {mean(dehumidification):.3g} | "
                f"{max(dehumidification):.3g} | {mean(unexplained_sink):.3g} |"
            ),
            (
                f"| Fogging/misting | {fogging_steps} | {mean(fogging):.3g} | "
                f"{max(fogging):.3g} | {mean(unexplained_source):.3g} |"
            ),
        ]
    )


def _metrics_payload(regime_metrics: dict[str, dict[str, RegressionMetrics]]) -> dict[str, dict[str, dict[str, float]]]:
    return {
        regime: {
            variable: {
                "count": metrics.count,
                "rmse": metrics.rmse,
                "mae": metrics.mae,
                "bias": metrics.bias,
                "mean_observed": metrics.mean_observed,
                "mean_predicted": metrics.mean_predicted,
                "nrmse_mean_percent": metrics.nrmse_mean_percent,
            }
            for variable, metrics in metrics_by_variable.items()
        }
        for regime, metrics_by_variable in regime_metrics.items()
    }


__all__ = [
    "GREENLIGHT_CO2_CAPACITY_MG_M2_S",
    "GREENLIGHT_FLOOR_AREA_M2",
    "IVP_DRIFT_RMSE_REL_TOL",
    "GreenLightCalibrationParameters",
    "GreenLightCalibrationSplitResult",
    "GreenLightCalibrationObjective",
    "GreenLightIVPDriftCheck",
    "GreenLightReplayCalibrationResult",
    "GreenLightHumidityControlCommand",
    "GreenLightHumidityControlInferenceSample",
    "GreenLightResidualAttributionSample",
    "GreenLightResidualStats",
    "GreenLightResidualSummary",
    "GreenLightSimulationSample",
    "GreenLightValidationResult",
    "GreenLightFidelityTargets",
    "build_greenlight_project",
    "greenlight_ivp_drift_check",
    "calibrate_and_validate_greenlight",
    "calibrate_greenlight_environment",
    "calibrate_greenlight_parameters",
    "calibrate_greenlight_replay",
    "choose_climate_parameters",
    "choose_co2_injection_duty_factor",
    "choose_condensation_multiplier",
    "choose_effective_envelope_u",
    "choose_pipe_heat_transfer_multiplier",
    "filter_greenlight_replay_records",
    "greenlight_dynamic_metrics",
    "greenlight_regime_metrics",
    "greenlight_regime_sample_counts",
    "infer_greenlight_humidity_control_schedule",
    "load_greenlight_humidity_control_schedule",
    "greenlight_residual_attribution",
    "greenlight_residual_summary",
    "simulate_greenlight_open_loop",
    "split_calibration_records",
    "validate_greenlight_with_parameters",
    "write_greenlight_calibration_split_report",
    "write_greenlight_replay_calibration_outputs",
    "write_greenlight_validation_outputs",
]
