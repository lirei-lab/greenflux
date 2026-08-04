"""Fitting GreenLight calibration parameters against measured replay records.

Covers the coordinate choices, the SciPy refinement and the train/test split. Extracted from
greenlight_validation.py.

A standing warning for anyone working here: a fit that scores better in-sample is not evidence.
A one-day fit measured 2026-07-29 scored 40-67 % better on its training window and landed 3x
worse out of sample, on non-physical parameters. Always evaluate on periods the fit never saw.
"""

from __future__ import annotations

from dataclasses import replace

from greenflux.analysis.greenlight_replay import (
    _record_has_replay_fields,
    build_greenlight_project,
    simulate_greenlight_open_loop,
)
from greenflux.analysis.greenlight_types import (
    GreenLightCalibrationObjective,
    GreenLightCalibrationParameters,
    GreenLightCalibrationSplitResult,
    GreenLightReplayCalibrationResult,
    GreenLightValidationResult,
)
from greenflux.analysis.optimization import BoundedOptimizationOptions, BoundedParameter, minimize_bounded_parameters
from greenflux.io.calibration_data import CalibrationClimateRecord
from greenflux.projects.schema import CO2MixingDefinition, GreenhouseProject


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
