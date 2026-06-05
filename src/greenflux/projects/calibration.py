"""Project-local calibration and validation run helpers."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from greenflux.analysis import (
    GreenLightCalibrationObjective,
    GreenLightReplayCalibrationResult,
    GreenLightValidationResult,
    calibrate_greenlight_environment,
    calibrate_greenlight_replay,
    choose_climate_parameters,
    choose_co2_injection_duty_factor,
    choose_condensation_multiplier,
    simulate_greenlight_open_loop,
    write_greenlight_replay_calibration_outputs,
    write_greenlight_validation_outputs,
)
from greenflux.io.calibration_data import CalibrationClimateRecord, load_greenlight_raw_records
from greenflux.projects.runs import timestamp_run_id
from greenflux.projects.schema import GreenhouseProject
from greenflux.projects.store import load_project


@dataclass(frozen=True)
class ProjectGreenLightCalibrationPaths:
    project_path: Path
    output_dir: Path
    parameters_json: Path
    report_md: Path
    validation_csv: Path


@dataclass(frozen=True)
class ProjectGreenLightCalibrationRun:
    project: GreenhouseProject
    installation: str
    run_id: str
    paths: ProjectGreenLightCalibrationPaths
    result: GreenLightReplayCalibrationResult


@dataclass(frozen=True)
class ProjectGreenLightValidationPaths:
    project_path: Path
    output_dir: Path
    timeseries_csv: Path
    report_md: Path


@dataclass(frozen=True)
class ProjectGreenLightValidationRun:
    project: GreenhouseProject
    installation: str
    run_id: str
    paths: ProjectGreenLightValidationPaths
    result: GreenLightValidationResult


def project_calibration_dir(project_path: str | Path, *, name: str = "greenlight_replay", run_id: str | None = None) -> Path:
    """Return the canonical project-local calibration artifact directory."""

    path = Path(project_path)
    return path.parent / "calibration" / name / (run_id or timestamp_run_id())


def project_validation_dir(project_path: str | Path, *, name: str = "greenlight_open_loop", run_id: str | None = None) -> Path:
    """Return the canonical project-local validation artifact directory."""

    path = Path(project_path)
    return path.parent / "results" / "validation" / name / (run_id or timestamp_run_id())


def calibrate_greenlight_project(
    project_path: str | Path,
    *,
    installation: str,
    run_id: str | None = None,
    output_dir: str | Path | None = None,
    data_root: str | Path = "data/raw/greenlight_led_hps",
    limit: int | None = 289,
    strategy: str = "environment",
    use_scipy: bool = True,
    scipy_max_evaluations: int = 300,
    objective: GreenLightCalibrationObjective | None = None,
    records: tuple[CalibrationClimateRecord, ...] | None = None,
) -> ProjectGreenLightCalibrationRun:
    """Calibrate one GreenLight-backed project and write artifacts beside it."""

    selected_strategy = strategy.lower()
    if selected_strategy not in {"environment", "sequential"}:
        raise ValueError("strategy must be 'environment' or 'sequential'")
    selected_run_id = run_id or timestamp_run_id()
    path = Path(project_path)
    project = load_project(path)
    destination = (
        Path(output_dir)
        if output_dir is not None
        else project_calibration_dir(path, name="greenlight_replay", run_id=selected_run_id)
    )
    loaded_records = records or load_greenlight_raw_records(data_root, installation=installation, limit=limit)
    if selected_strategy == "environment":
        result = calibrate_greenlight_environment(
            loaded_records,
            installation=installation,
            objective=objective,
            use_scipy=use_scipy,
            scipy_max_evaluations=scipy_max_evaluations,
        )
    else:
        result = calibrate_greenlight_replay(loaded_records, installation=installation, objective=objective)
    parameters_path, report_path, validation_csv = write_greenlight_replay_calibration_outputs(result, destination)
    return ProjectGreenLightCalibrationRun(
        project=project,
        installation=result.installation,
        run_id=selected_run_id,
        paths=ProjectGreenLightCalibrationPaths(
            project_path=path,
            output_dir=destination,
            parameters_json=parameters_path,
            report_md=report_path,
            validation_csv=validation_csv,
        ),
        result=result,
    )


def validate_greenlight_project(
    project_path: str | Path,
    *,
    installation: str,
    run_id: str | None = None,
    output_dir: str | Path | None = None,
    data_root: str | Path = "data/raw/greenlight_led_hps",
    hours: float = 24.0,
    calibration_hours: float = 6.0,
    pipe_heat_transfer_multiplier: float | None = None,
    effective_envelope_u_w_m2_k: float | None = None,
    ventilation_opening_scale: float | None = None,
    co2_injection_duty_factor: float | None = None,
    condensation_multiplier: float | None = None,
    records: tuple[CalibrationClimateRecord, ...] | None = None,
) -> ProjectGreenLightValidationRun:
    """Validate one GreenLight-backed project against measured replay records."""

    if hours <= 0.0:
        raise ValueError("hours must be positive")
    if calibration_hours <= 0.0:
        raise ValueError("calibration_hours must be positive")
    selected_run_id = run_id or timestamp_run_id()
    path = Path(project_path)
    project = load_project(path)
    destination = (
        Path(output_dir)
        if output_dir is not None
        else project_validation_dir(path, name="greenlight_open_loop", run_id=selected_run_id)
    )
    samples = int(hours * 3600.0 / 300.0) + 1
    loaded_records = records or load_greenlight_raw_records(data_root, installation=installation, limit=samples)
    calibration_samples = max(2, int(calibration_hours * 3600.0 / 300.0) + 1)
    calibration_records = loaded_records[:calibration_samples]

    calibrated_pipe, calibrated_u, calibrated_vent = choose_climate_parameters(
        calibration_records,
        installation=installation,
    )
    pipe_multiplier = pipe_heat_transfer_multiplier if pipe_heat_transfer_multiplier is not None else calibrated_pipe
    envelope_u = effective_envelope_u_w_m2_k if effective_envelope_u_w_m2_k is not None else calibrated_u
    vent_scale = ventilation_opening_scale if ventilation_opening_scale is not None else calibrated_vent
    if co2_injection_duty_factor is None:
        co2_duty = choose_co2_injection_duty_factor(
            calibration_records,
            installation=installation,
            pipe_heat_transfer_multiplier=pipe_multiplier,
            effective_envelope_u_w_m2_k=envelope_u,
            ventilation_opening_scale=vent_scale,
        )
    else:
        co2_duty = co2_injection_duty_factor
    if condensation_multiplier is None:
        condensation = choose_condensation_multiplier(
            calibration_records,
            installation=installation,
            pipe_heat_transfer_multiplier=pipe_multiplier,
            effective_envelope_u_w_m2_k=envelope_u,
            ventilation_opening_scale=vent_scale,
            co2_injection_duty_factor=co2_duty,
        )
    else:
        condensation = condensation_multiplier

    result = simulate_greenlight_open_loop(
        loaded_records,
        installation=installation,
        pipe_heat_transfer_multiplier=pipe_multiplier,
        effective_envelope_u_w_m2_k=envelope_u,
        ventilation_opening_scale=vent_scale,
        co2_injection_duty_factor=co2_duty,
        condensation_multiplier=condensation,
    )
    csv_path, report_path = write_greenlight_validation_outputs(result, destination)
    return ProjectGreenLightValidationRun(
        project=project,
        installation=result.installation,
        run_id=selected_run_id,
        paths=ProjectGreenLightValidationPaths(
            project_path=path,
            output_dir=destination,
            timeseries_csv=csv_path,
            report_md=report_path,
        ),
        result=result,
    )


__all__ = [
    "ProjectGreenLightCalibrationPaths",
    "ProjectGreenLightCalibrationRun",
    "ProjectGreenLightValidationPaths",
    "ProjectGreenLightValidationRun",
    "calibrate_greenlight_project",
    "project_calibration_dir",
    "project_validation_dir",
    "validate_greenlight_project",
]
