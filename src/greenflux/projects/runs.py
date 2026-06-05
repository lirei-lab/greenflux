"""Project-local simulation run helpers."""

from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from greenflux.projects.builder import (
    GreenhouseUnitWeatherControls,
    initial_greenhouse_unit_state,
    simulate_project_greenhouse_unit,
)
from greenflux.projects.paths import project_results_dir, timestamp_run_id
from greenflux.projects.schema import GreenhouseProject
from greenflux.projects.store import load_project
from greenflux.simulators.core import SimulationResult
from greenflux.systems.greenhouse_unit import GreenhouseUnitInputs, GreenhouseUnitState, GreenhouseUnitStep
from greenflux.weather.schema import WeatherDataset

if TYPE_CHECKING:
    from greenflux.io.calibration_data import CalibrationClimateRecord
    from greenflux.projects.calibration import ProjectGreenLightCalibrationRun, ProjectGreenLightValidationRun


@dataclass(frozen=True)
class ProjectRunPaths:
    project_path: Path
    output_dir: Path
    timeseries_csv: Path
    summary_json: Path
    figures: tuple[Path, ...] = ()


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
        plots: bool = False,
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
            plots=plots,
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
    plots: bool = False,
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
        plots=plots,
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
    plots: bool = False,
) -> ProjectRunPaths:
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    timeseries_csv = destination / "timeseries.csv"
    summary_json = destination / "summary.json"
    _write_greenhouse_unit_timeseries(result, timeseries_csv)
    figures = write_project_greenhouse_unit_figures(result, destination) if plots else ()
    summary_json.write_text(
        json.dumps(
            _greenhouse_unit_summary(project, case_name=case_name, run_id=run_id, result=result, figures=figures),
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    return ProjectRunPaths(
        project_path=Path(project_path),
        output_dir=destination,
        timeseries_csv=timeseries_csv,
        summary_json=summary_json,
        figures=figures,
    )


def write_project_greenhouse_unit_figures(
    result: SimulationResult[GreenhouseUnitState, GreenhouseUnitInputs, GreenhouseUnitStep],
    output_dir: str | Path,
) -> tuple[Path, ...]:
    """Write standard project-run PNG figures when matplotlib is available."""

    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    try:
        os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib-greenflux")
        import matplotlib

        matplotlib.use("Agg")
        from matplotlib import pyplot as plt
    except ImportError:
        return ()

    records = result.records
    if not records:
        return ()
    hours = [record.time_s / 3600.0 for record in records]
    air_temperature_c = [record.state.air_temperature_k - 273.15 for record in records]
    outside_temperature_c = [record.inputs.outside_temperature_k - 273.15 for record in records]
    vapour_pressure_pa = [record.state.vapour_pressure_pa for record in records]
    co2_mg_m3 = [record.state.co2_mg_m3 for record in records]
    roof_opening = [record.inputs.roof_opening for record in records]
    screen_closure = [record.inputs.screen_closure for record in records]
    heating_power_w_m2 = [record.inputs.heating_power_w_m2 for record in records]
    lighting_power_w_m2 = [record.inputs.lighting_power_w_m2 for record in records]
    crop_leaf_g_m2 = [record.state.crop.leaf_mg_m2 / 1000.0 for record in records]
    crop_stem_g_m2 = [record.state.crop.stem_mg_m2 / 1000.0 for record in records]
    crop_buffer_g_m2 = [record.state.crop.buffer_mg_m2 / 1000.0 for record in records]
    crop_harvested_g_m2 = [record.state.crop.harvested_mg_m2 / 1000.0 for record in records]
    crop_transpiration = [
        record.step.fluxes.crop_transpiration_kg_m2_s if record.step is not None else 0.0 for record in records
    ]
    crop_co2_exchange = [
        record.step.fluxes.crop_co2_exchange_mg_m2_s if record.step is not None else 0.0 for record in records
    ]
    envelope_loss = [record.step.fluxes.envelope_loss_w_m2 if record.step is not None else 0.0 for record in records]

    written: list[Path] = []
    climate_path = destination / "climate.png"
    fig, axes = plt.subplots(3, 1, figsize=(11, 8), sharex=True)
    axes[0].plot(hours, air_temperature_c, label="air", color="tab:red")
    axes[0].plot(hours, outside_temperature_c, label="outside", color="tab:blue", alpha=0.8)
    axes[0].set_ylabel("Temperature [C]")
    axes[0].legend(loc="best")
    axes[1].plot(hours, vapour_pressure_pa, color="tab:cyan")
    axes[1].set_ylabel("Vapour pressure [Pa]")
    axes[2].plot(hours, co2_mg_m3, color="tab:green")
    axes[2].set_ylabel("CO2 [mg m-3]")
    axes[2].set_xlabel("Time [h]")
    fig.tight_layout()
    fig.savefig(climate_path, dpi=150)
    plt.close(fig)
    written.append(climate_path)

    actuation_path = destination / "actuation.png"
    fig, axes = plt.subplots(2, 1, figsize=(11, 6), sharex=True)
    axes[0].plot(hours, roof_opening, label="roof opening", color="tab:blue")
    axes[0].plot(hours, screen_closure, label="screen closure", color="tab:purple")
    axes[0].set_ylabel("Fraction [-]")
    axes[0].legend(loc="best")
    axes[1].plot(hours, heating_power_w_m2, label="heating", color="tab:red")
    axes[1].plot(hours, lighting_power_w_m2, label="lighting", color="tab:orange")
    axes[1].set_ylabel("Power [W m-2]")
    axes[1].set_xlabel("Time [h]")
    axes[1].legend(loc="best")
    fig.tight_layout()
    fig.savefig(actuation_path, dpi=150)
    plt.close(fig)
    written.append(actuation_path)

    crop_path = destination / "crop.png"
    fig, axes = plt.subplots(2, 1, figsize=(11, 7), sharex=True)
    axes[0].plot(hours, crop_leaf_g_m2, label="leaf", color="tab:green")
    axes[0].plot(hours, crop_stem_g_m2, label="stem", color="tab:brown")
    axes[0].plot(hours, crop_buffer_g_m2, label="buffer", color="tab:blue")
    axes[0].plot(hours, crop_harvested_g_m2, label="harvested", color="tab:purple")
    axes[0].set_ylabel("Crop mass [g m-2]")
    axes[0].legend(loc="best")
    axes[1].plot(hours, crop_transpiration, label="transpiration", color="tab:cyan")
    axes[1].plot(hours, crop_co2_exchange, label="CO2 exchange", color="tab:green")
    axes[1].plot(hours, envelope_loss, label="envelope loss", color="tab:red", alpha=0.8)
    axes[1].set_ylabel("Flux")
    axes[1].set_xlabel("Time [h]")
    axes[1].legend(loc="best")
    fig.tight_layout()
    fig.savefig(crop_path, dpi=150)
    plt.close(fig)
    written.append(crop_path)
    return tuple(written)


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
    figures: tuple[Path, ...] = (),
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
        "figures": [path.name for path in figures],
    }


__all__ = [
    "ProjectRunPaths",
    "ProjectRunResult",
    "ProjectWorkspace",
    "default_project_case",
    "run_project_greenhouse_unit_case",
    "write_project_greenhouse_unit_figures",
    "write_project_greenhouse_unit_outputs",
]
