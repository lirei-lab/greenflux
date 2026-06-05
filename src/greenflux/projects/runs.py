"""Project-local simulation run helpers."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from greenflux.projects.builder import (
    GreenhouseUnitWeatherControls,
    initial_greenhouse_unit_state,
    simulate_project_greenhouse_unit,
)
from greenflux.projects.schema import GreenhouseProject
from greenflux.projects.store import load_project
from greenflux.simulators import SimulationResult
from greenflux.systems.greenhouse_unit import GreenhouseUnitInputs, GreenhouseUnitState, GreenhouseUnitStep
from greenflux.weather import WeatherDataset

if TYPE_CHECKING:
    from greenflux.io.calibration_data import CalibrationClimateRecord
    from greenflux.projects.calibration import ProjectGreenLightCalibrationRun, ProjectGreenLightValidationRun


@dataclass(frozen=True)
class ProjectRunPaths:
    project_path: Path
    output_dir: Path
    timeseries_csv: Path
    summary_json: Path


@dataclass(frozen=True)
class ProjectRunResult:
    project: GreenhouseProject
    case_name: str
    run_id: str
    paths: ProjectRunPaths
    result: SimulationResult[GreenhouseUnitState, GreenhouseUnitInputs, GreenhouseUnitStep]


@dataclass(frozen=True)
class ProjectWorkspace:
    """SDK-friendly handle for one project directory."""

    project_path: Path
    data_root: Path = Path("data/raw")

    @classmethod
    def from_project_file(cls, project_path: str | Path, *, data_root: str | Path = "data/raw") -> "ProjectWorkspace":
        return cls(project_path=Path(project_path), data_root=Path(data_root))

    @classmethod
    def from_project_dir(cls, project_dir: str | Path, *, data_root: str | Path = "data/raw") -> "ProjectWorkspace":
        return cls(project_path=Path(project_dir) / "project.json", data_root=Path(data_root))

    @property
    def project_dir(self) -> Path:
        return self.project_path.parent

    @property
    def results_dir(self) -> Path:
        return self.project_dir / "results"

    @property
    def scripts_dir(self) -> Path:
        return self.project_dir / "scripts"

    @property
    def readme_path(self) -> Path:
        return self.project_dir / "README.md"

    @property
    def project(self) -> GreenhouseProject:
        return load_project(self.project_path)

    def default_case(self) -> str:
        return default_project_case(self.project)

    def case_results_dir(self, *, case_name: str | None = None, run_id: str | None = None) -> Path:
        return project_results_dir(self.project_path, case_name=case_name or self.default_case(), run_id=run_id)

    def run_greenhouse_unit_case(
        self,
        *,
        case_name: str | None = None,
        run_id: str | None = None,
        output_dir: str | Path | None = None,
        controls: GreenhouseUnitWeatherControls | None = None,
        weather: WeatherDataset | None = None,
        initial_air_temperature_c: float = 20.0,
        initial_relative_humidity_percent: float = 70.0,
        initial_co2_ppm: float = 400.0,
    ) -> ProjectRunResult:
        return run_project_greenhouse_unit_case(
            self.project_path,
            case_name=case_name,
            run_id=run_id,
            output_dir=output_dir,
            controls=controls,
            data_root=self.data_root,
            weather=weather,
            initial_air_temperature_c=initial_air_temperature_c,
            initial_relative_humidity_percent=initial_relative_humidity_percent,
            initial_co2_ppm=initial_co2_ppm,
        )

    def calibrate_greenlight_replay(
        self,
        *,
        installation: str,
        run_id: str | None = None,
        output_dir: str | Path | None = None,
        data_root: str | Path = "data/raw/greenlight_led_hps",
        limit: int | None = 289,
        strategy: str = "environment",
        use_scipy: bool = True,
        scipy_max_evaluations: int = 300,
        records: tuple[CalibrationClimateRecord, ...] | None = None,
    ) -> ProjectGreenLightCalibrationRun:
        from greenflux.projects.calibration import calibrate_greenlight_project

        return calibrate_greenlight_project(
            self.project_path,
            installation=installation,
            run_id=run_id,
            output_dir=output_dir,
            data_root=data_root,
            limit=limit,
            strategy=strategy,
            use_scipy=use_scipy,
            scipy_max_evaluations=scipy_max_evaluations,
            records=records,
        )

    def validate_greenlight_open_loop(
        self,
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
        from greenflux.projects.calibration import validate_greenlight_project

        return validate_greenlight_project(
            self.project_path,
            installation=installation,
            run_id=run_id,
            output_dir=output_dir,
            data_root=data_root,
            hours=hours,
            calibration_hours=calibration_hours,
            pipe_heat_transfer_multiplier=pipe_heat_transfer_multiplier,
            effective_envelope_u_w_m2_k=effective_envelope_u_w_m2_k,
            ventilation_opening_scale=ventilation_opening_scale,
            co2_injection_duty_factor=co2_injection_duty_factor,
            condensation_multiplier=condensation_multiplier,
            records=records,
        )


def default_project_case(project: GreenhouseProject) -> str:
    """Return the first simulation case declared by a project."""

    if not project.simulations:
        raise ValueError(f"project {project.project_id!r} does not define simulation cases")
    return project.simulations[0].name


def project_results_dir(project_path: str | Path, *, case_name: str, run_id: str | None = None) -> Path:
    """Return the canonical project-local results directory."""

    path = Path(project_path)
    return path.parent / "results" / case_name / (run_id or timestamp_run_id())


def timestamp_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def run_project_greenhouse_unit_case(
    project_path: str | Path,
    *,
    case_name: str | None = None,
    run_id: str | None = None,
    output_dir: str | Path | None = None,
    controls: GreenhouseUnitWeatherControls | None = None,
    data_root: str | Path = "data/raw",
    weather: WeatherDataset | None = None,
    initial_air_temperature_c: float = 20.0,
    initial_relative_humidity_percent: float = 70.0,
    initial_co2_ppm: float = 400.0,
) -> ProjectRunResult:
    """Run a project case and write project-local outputs.

    By default results are written under:

    ``projects/<project_id>/results/<case_name>/<run_id>/``
    """

    path = Path(project_path)
    project = load_project(path)
    selected_case = case_name or default_project_case(project)
    selected_run_id = run_id or timestamp_run_id()
    destination = Path(output_dir) if output_dir is not None else project_results_dir(path, case_name=selected_case, run_id=selected_run_id)
    initial_state = initial_greenhouse_unit_state(
        project,
        air_temperature_c=initial_air_temperature_c,
        relative_humidity_percent=initial_relative_humidity_percent,
        co2_ppm=initial_co2_ppm,
    )
    result = simulate_project_greenhouse_unit(
        project,
        case_name=selected_case,
        weather=weather,
        controls=controls,
        data_root=data_root,
        project_root=path.parent,
        initial_state=initial_state,
    )
    paths = write_project_greenhouse_unit_outputs(
        project,
        case_name=selected_case,
        run_id=selected_run_id,
        result=result,
        output_dir=destination,
        project_path=path,
    )
    return ProjectRunResult(
        project=project,
        case_name=selected_case,
        run_id=selected_run_id,
        paths=paths,
        result=result,
    )


def write_project_greenhouse_unit_outputs(
    project: GreenhouseProject,
    *,
    case_name: str,
    run_id: str,
    result: SimulationResult[GreenhouseUnitState, GreenhouseUnitInputs, GreenhouseUnitStep],
    output_dir: str | Path,
    project_path: str | Path,
) -> ProjectRunPaths:
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    timeseries_csv = destination / "timeseries.csv"
    summary_json = destination / "summary.json"
    _write_greenhouse_unit_timeseries(result, timeseries_csv)
    summary_json.write_text(
        json.dumps(_greenhouse_unit_summary(project, case_name=case_name, run_id=run_id, result=result), indent=2, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    return ProjectRunPaths(
        project_path=Path(project_path),
        output_dir=destination,
        timeseries_csv=timeseries_csv,
        summary_json=summary_json,
    )


def _write_greenhouse_unit_timeseries(
    result: SimulationResult[GreenhouseUnitState, GreenhouseUnitInputs, GreenhouseUnitStep],
    path: Path,
) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            (
                "time_s",
                "outside_temperature_c",
                "outside_rh_percent",
                "global_radiation_w_m2",
                "wind_speed_m_s",
                "roof_opening",
                "screen_closure",
                "air_temperature_c",
                "vapour_pressure_pa",
                "co2_mg_m3",
                "crop_buffer_mg_m2",
                "crop_leaf_mg_m2",
                "crop_stem_mg_m2",
                "crop_harvested_mg_m2",
                "solar_canopy_w_m2",
                "crop_transpiration_kg_m2_s",
                "crop_co2_exchange_mg_m2_s",
                "co2_ventilation_mg_m2_s",
                "ventilation_exchange_m3_m2_s",
                "envelope_loss_w_m2",
            )
        )
        for record in result.records:
            inputs = record.inputs
            state = record.state
            fluxes = record.step.fluxes if record.step is not None else None
            writer.writerow(
                (
                    record.time_s,
                    inputs.outside_temperature_k - 273.15,
                    inputs.outside_relative_humidity_percent,
                    inputs.global_radiation_w_m2,
                    inputs.wind_speed_m_s,
                    inputs.roof_opening,
                    inputs.screen_closure,
                    state.air_temperature_k - 273.15,
                    state.vapour_pressure_pa,
                    state.co2_mg_m3,
                    state.crop.buffer_mg_m2,
                    state.crop.leaf_mg_m2,
                    state.crop.stem_mg_m2,
                    state.crop.harvested_mg_m2,
                    fluxes.solar_canopy_w_m2 if fluxes is not None else "",
                    fluxes.crop_transpiration_kg_m2_s if fluxes is not None else "",
                    fluxes.crop_co2_exchange_mg_m2_s if fluxes is not None else "",
                    fluxes.co2_ventilation_mg_m2_s if fluxes is not None else "",
                    fluxes.ventilation_exchange_m3_m2_s if fluxes is not None else "",
                    fluxes.envelope_loss_w_m2 if fluxes is not None else "",
                )
            )


def _greenhouse_unit_summary(
    project: GreenhouseProject,
    *,
    case_name: str,
    run_id: str,
    result: SimulationResult[GreenhouseUnitState, GreenhouseUnitInputs, GreenhouseUnitStep],
) -> dict[str, object]:
    final = result.final_state
    return {
        "project_id": project.project_id,
        "project_name": project.name,
        "case_name": case_name,
        "run_id": run_id,
        "record_count": len(result.records),
        "start_s": result.records[0].time_s,
        "stop_s": result.records[-1].time_s,
        "final_air_temperature_c": final.air_temperature_k - 273.15,
        "final_vapour_pressure_pa": final.vapour_pressure_pa,
        "final_co2_mg_m3": final.co2_mg_m3,
        "final_crop_buffer_mg_m2": final.crop.buffer_mg_m2,
        "final_crop_leaf_mg_m2": final.crop.leaf_mg_m2,
        "final_crop_stem_mg_m2": final.crop.stem_mg_m2,
        "final_crop_harvested_mg_m2": final.crop.harvested_mg_m2,
    }


__all__ = [
    "ProjectRunPaths",
    "ProjectRunResult",
    "ProjectWorkspace",
    "default_project_case",
    "project_results_dir",
    "run_project_greenhouse_unit_case",
    "timestamp_run_id",
    "write_project_greenhouse_unit_outputs",
]
