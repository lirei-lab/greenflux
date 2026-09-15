"""Project-local simulation run helpers."""

from __future__ import annotations

import csv
import json
import os
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from greenflux.analysis.metrics import DynamicRegressionMetrics
from greenflux.analysis.resource_statistics import (
    ResourceMacroStatistics,
    assess_resource_macro_statistics,
    compare_resource_macro_statistics,
    greenhouse_unit_resource_flux_sample,
    summarize_agc_resources,
    summarize_resource_fluxes,
    write_resource_comparison_outputs,
    write_resource_statistics_outputs,
)
from greenflux.components.air import AirState
from greenflux.io.calibration_data import load_agc_resource_records
from greenflux.projects.builder import (
    CalibrationControlDataset,
    GreenhouseUnitWeatherControls,
    _apply_profile_to_project,
    _resolve_calibration_profile,
    build_greenhouse_unit,
    greenhouse_unit_weather_input_schedule,
    initial_greenhouse_unit_state,
    resolve_project_control_dataset,
    resolve_project_weather,
    simulate_project_greenhouse_unit,
)
from greenflux.projects.paths import project_results_dir, timestamp_run_id
from greenflux.projects.schema import GreenhouseProject
from greenflux.projects.store import load_project
from greenflux.simulators.core import SimulationRecord, SimulationResult
from greenflux.simulators.forward import simulate_forward
from greenflux.simulators.scipy import ScipyIVPOptions
from greenflux.constants import co2_mg_m3_to_ppm
from greenflux.equations.psychrometrics import relative_humidity_from_vapour_pressure, water_vapour_pressure
from greenflux.systems.greenhouse_unit import GreenhouseUnit, GreenhouseUnitInputs, GreenhouseUnitState, GreenhouseUnitStep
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
    resource_statistics_json: Path | None = None
    resource_statistics_report: Path | None = None
    resource_comparison_json: Path | None = None
    resource_comparison_report: Path | None = None
    quality_json: Path | None = None
    quality_report: Path | None = None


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
        use_measured_controls: bool = True,
        solver: str = "fixed",
        ivp_method: str = "RK45",
        ivp_relative_tolerance: float = 1e-6,
        ivp_absolute_tolerance: float = 1e-9,
        weather: WeatherDataset | None = None,
        initial_air_temperature_c: float = 20.0,
        initial_relative_humidity_percent: float = 70.0,
        initial_co2_ppm: float = 400.0,
        plots: bool = False,
        calibration_profile_name: str | None = None,
    ) -> ProjectRunResult:
        return run_project_greenhouse_unit_case(
            self.project_path,
            case_name=case_name,
            run_id=run_id,
            output_dir=output_dir,
            controls=controls,
            use_measured_controls=use_measured_controls,
            solver=solver,
            ivp_method=ivp_method,
            ivp_relative_tolerance=ivp_relative_tolerance,
            ivp_absolute_tolerance=ivp_absolute_tolerance,
            data_root=self.data_root,
            weather=weather,
            initial_air_temperature_c=initial_air_temperature_c,
            initial_relative_humidity_percent=initial_relative_humidity_percent,
            initial_co2_ppm=initial_co2_ppm,
            plots=plots,
            calibration_profile_name=calibration_profile_name,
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


def _project_run_initial_state(
    project: GreenhouseProject,
    *,
    air_temperature_c: float,
    relative_humidity_percent: float,
    co2_ppm: float,
    measured_controls: CalibrationControlDataset | None,
) -> GreenhouseUnitState:
    if (
        measured_controls is not None
        and air_temperature_c == 20.0
        and relative_humidity_percent == 70.0
        and co2_ppm == 400.0
    ):
        first = measured_controls.records[0]
        if (
            first.indoor_temperature_c is not None
            and first.indoor_relative_humidity_percent is not None
            and first.indoor_co2_ppm is not None
        ):
            return initial_greenhouse_unit_state(
                project,
                air_temperature_c=first.indoor_temperature_c,
                relative_humidity_percent=first.indoor_relative_humidity_percent,
                co2_ppm=first.indoor_co2_ppm,
            )
    return initial_greenhouse_unit_state(
        project,
        air_temperature_c=air_temperature_c,
        relative_humidity_percent=relative_humidity_percent,
        co2_ppm=co2_ppm,
    )


def _safe_resolve_project_control_dataset(
    project: GreenhouseProject,
    *,
    case_name: str,
    data_root: Path,
) -> CalibrationControlDataset | None:
    try:
        return resolve_project_control_dataset(project, case_name=case_name, data_root=data_root)
    except FileNotFoundError:
        return None


def run_project_greenhouse_unit_case(
    project_path: str | Path,
    *,
    case_name: str | None = None,
    run_id: str | None = None,
    output_dir: str | Path | None = None,
    controls: GreenhouseUnitWeatherControls | None = None,
    use_measured_controls: bool = True,
    solver: str = "fixed",
    ivp_method: str = "RK45",
    ivp_relative_tolerance: float = 1e-6,
    ivp_absolute_tolerance: float = 1e-9,
    data_root: str | Path = "data/raw",
    weather: WeatherDataset | None = None,
    initial_air_temperature_c: float = 20.0,
    initial_relative_humidity_percent: float = 70.0,
    initial_co2_ppm: float = 400.0,
    plots: bool = False,
    calibration_profile_name: str | None = None,
) -> ProjectRunResult:
    """Run a project case and write project-local outputs.

    ``calibration_profile_name=None`` uses the project's declared
    ``default_calibration_profile``.

    By default results are written under:

    ``projects/<project_id>/results/<case_name>/<run_id>/``
    """

    path = Path(project_path)
    project = load_project(path)
    selected_case = case_name or default_project_case(project)
    selected_run_id = run_id or timestamp_run_id()
    destination = Path(output_dir) if output_dir is not None else project_results_dir(path, case_name=selected_case, run_id=selected_run_id)
    measured_controls = _safe_resolve_project_control_dataset(
        project,
        case_name=selected_case,
        data_root=Path(data_root),
    )
    initial_state = _project_run_initial_state(
        project,
        air_temperature_c=initial_air_temperature_c,
        relative_humidity_percent=initial_relative_humidity_percent,
        co2_ppm=initial_co2_ppm,
        measured_controls=measured_controls if weather is None else None,
    )
    result = simulate_project_greenhouse_unit(
        project,
        case_name=selected_case,
        weather=weather,
        controls=controls,
        use_measured_controls=use_measured_controls,
        solver=solver,
        ivp_method=ivp_method,
        ivp_relative_tolerance=ivp_relative_tolerance,
        ivp_absolute_tolerance=ivp_absolute_tolerance,
        data_root=data_root,
        project_root=path.parent,
        initial_state=initial_state,
        calibration_profile_name=calibration_profile_name,
    )
    paths = write_project_greenhouse_unit_outputs(
        project,
        case_name=selected_case,
        run_id=selected_run_id,
        result=result,
        output_dir=destination,
        project_path=path,
        controls=controls,
        solver=solver,
        data_root=data_root,
        plots=plots,
    )
    return ProjectRunResult(
        project=project,
        case_name=selected_case,
        run_id=selected_run_id,
        paths=paths,
        result=result,
    )


def forward_result_to_simulation_result(unit, forward_result):
    """Rebuild a SimulationResult from a forward run by re-stepping each interval to recover
    the flux record. The trajectory state is the forward state; only ``step.fluxes`` come
    from the re-step (mirrors ``_greenhouse_unit_ivp_to_simulation_result``)."""

    records = forward_result.records
    # The forward initial record carries no inputs (no actuator has run yet); reuse the
    # first interval's inputs for its weather/actuator columns (piecewise-constant forcing),
    # so the timeseries writer (which reads record.inputs) has a value at t0.
    first_inputs = records[0].inputs
    if first_inputs is None and len(records) > 1:
        first_inputs = records[1].inputs
    sim_records = [
        SimulationRecord(time_s=records[0].time_s, state=records[0].state, inputs=first_inputs, step=None)
    ]
    for previous, current in zip(records, records[1:]):
        dt_s = current.time_s - previous.time_s
        diagnostic_step = unit.step(previous.state, current.inputs, dt_s=dt_s, time_s=previous.time_s)
        step = GreenhouseUnitStep(
            state=current.state,
            fluxes=diagnostic_step.fluxes,
            air=AirState(
                temperature_k=current.state.air_temperature_k,
                vapour_pressure_pa=current.state.vapour_pressure_pa,
            ),
        )
        sim_records.append(
            SimulationRecord(time_s=current.time_s, state=current.state, inputs=current.inputs, step=step)
        )
    return SimulationResult(
        records=tuple(sim_records),
        diagnostics={
            "type": "forward",
            "saturated_step_count": forward_result.saturated_step_count,
            "ventilation_saturated_step_count": forward_result.ventilation_saturated_step_count,
            "co2_saturated_step_count": forward_result.co2_saturated_step_count,
        },
    )


def resource_statistics_from_forward_ledger(
    ledger, *, record_count: int, duration_days: float, irrigation_l_m2: float = 0.0, drain_fraction: float = 0.0
) -> ResourceMacroStatistics:
    """Build a ResourceMacroStatistics from the forward consumption ledger (integrated
    totals) rather than re-integrating per-step fluxes."""

    days = duration_days if duration_days > 0.0 else 1.0
    drain_l_m2 = irrigation_l_m2 * drain_fraction
    return ResourceMacroStatistics(
        record_count=record_count,
        duration_days=duration_days,
        heat_kwh_m2=ledger.heat_delivered_kwh_m2,
        electricity_high_kwh_m2=0.0,
        electricity_low_kwh_m2=0.0,
        electricity_total_kwh_m2=ledger.fan_electricity_kwh_m2,
        co2_kg_m2=ledger.co2_dosed_kg_m2,
        irrigation_l_m2=irrigation_l_m2,
        drain_l_m2=drain_l_m2,
        drain_fraction=drain_fraction,
        heat_daily_kwh_m2=ledger.heat_delivered_kwh_m2 / days,
        electricity_daily_kwh_m2=ledger.fan_electricity_kwh_m2 / days,
        co2_daily_kg_m2=ledger.co2_dosed_kg_m2 / days,
        irrigation_daily_l_m2=irrigation_l_m2 / days,
        drain_daily_l_m2=drain_l_m2 / days,
    )


def _require_forward_control(project: GreenhouseProject):
    if project.forward_control is None:
        raise ValueError("--mode forward requires a forward_control block on the project")
    return project.forward_control


def run_project_greenhouse_unit_forward_case(
    project_path: str | Path,
    *,
    case_name: str | None = None,
    run_id: str | None = None,
    output_dir: str | Path | None = None,
    data_root: str | Path = "data/raw",
    solver: str = "ivp",
    ivp_method: str = "RK45",
    ivp_relative_tolerance: float = 1e-6,
    ivp_absolute_tolerance: float = 1e-9,
    initial_air_temperature_c: float = 20.0,
    initial_relative_humidity_percent: float = 70.0,
    initial_co2_ppm: float = 400.0,
    plots: bool = False,
    calibration_profile_name: str | None = None,
) -> ProjectRunResult:
    """Run a project case in closed-loop forward mode (heating + ventilation + CO2 actuators
    from ``project.forward_control``) over the resolved weather forcing, writing the standard
    project outputs with ledger-derived resource statistics."""

    path = Path(project_path)
    project = load_project(path)
    forward_control = _require_forward_control(project)
    selected_case = case_name or default_project_case(project)
    selected_run_id = run_id or timestamp_run_id()
    case = project.simulation_case(selected_case)
    if case.stop_s <= case.start_s:
        raise ValueError("forward run requires the case stop_s to be greater than start_s")
    destination = (
        Path(output_dir)
        if output_dir is not None
        else project_results_dir(path, case_name=selected_case, run_id=selected_run_id)
    )

    # Weather-only forcing (no measured-control overlay -> it does not fight the actuators).
    dataset = resolve_project_weather(project, case_name=selected_case, data_root=Path(data_root), project_root=path.parent)

    # Unit with the calibration profile + the fan flow from forward_control.
    profile = _resolve_calibration_profile(project, calibration_profile_name)
    # The profile is passed to the schedule as well as to the unit: its control-side
    # cover-condensation sink is a physical term, not a replay-only artifact, and a forward
    # run without it has no passive dehumidification path at all.
    schedule = greenhouse_unit_weather_input_schedule(
        dataset,
        controls=GreenhouseUnitWeatherControls(),
        project=project,
        calibration_profile=profile,
    )
    unit_project = project if profile is None else _apply_profile_to_project(project, profile)
    unit = build_greenhouse_unit(unit_project)
    resolved = forward_control.resolve(project)
    unit = GreenhouseUnit(
        parameters=replace(unit.parameters, forced_ventilation_flow_m3_s=resolved.forced_ventilation_flow_m3_s),
        crop_model=unit.crop_model,
        solar_model=unit.solar_model,
    )

    initial_state = _project_run_initial_state(
        project,
        air_temperature_c=initial_air_temperature_c,
        relative_humidity_percent=initial_relative_humidity_percent,
        co2_ppm=initial_co2_ppm,
        measured_controls=None,
    )

    ivp_options = ScipyIVPOptions(
        method=ivp_method,
        relative_tolerance=ivp_relative_tolerance,
        absolute_tolerance=ivp_absolute_tolerance,
    )
    forward_result = simulate_forward(
        unit,
        input_schedule=schedule,
        setpoint=resolved.heating_setpoint,
        heating_actuator=resolved.heating_actuator,
        ventilation_actuator=resolved.ventilation_actuator,
        ventilation_setpoint=resolved.ventilation_setpoint,
        humidity_setpoint=resolved.humidity_setpoint,
        co2_actuator=resolved.co2_actuator,
        co2_setpoint=resolved.co2_setpoint,
        initial_state=initial_state,
        start_s=case.start_s,
        stop_s=case.stop_s,
        dt_s=case.dt_s,
        solver=solver,
        ivp_options=ivp_options if solver == "ivp" else None,
        control_dt_s=resolved.control_dt_s,
    )

    sim_result = forward_result_to_simulation_result(unit, forward_result)
    duration_days = max(0.0, (case.stop_s - case.start_s) / 86400.0)
    stats = resource_statistics_from_forward_ledger(
        # interval count (matches the replay flux-sample convention: records minus the seed)
        forward_result.ledger, record_count=len(sim_result.records) - 1, duration_days=duration_days
    )

    paths = write_project_greenhouse_unit_outputs(
        project,
        case_name=selected_case,
        run_id=selected_run_id,
        result=sim_result,
        output_dir=destination,
        project_path=path,
        controls=None,
        solver=solver,
        data_root=data_root,
        plots=plots,
        resource_statistics=stats,
        extra_summary={"forward_consumption_ledger": asdict(forward_result.ledger)},
    )
    return ProjectRunResult(
        project=project,
        case_name=selected_case,
        run_id=selected_run_id,
        paths=paths,
        result=sim_result,
    )


def write_project_greenhouse_unit_outputs(
    project: GreenhouseProject,
    *,
    case_name: str,
    run_id: str,
    result: SimulationResult[GreenhouseUnitState, GreenhouseUnitInputs, GreenhouseUnitStep],
    output_dir: str | Path,
    project_path: str | Path,
    controls: GreenhouseUnitWeatherControls | None = None,
    solver: str = "fixed",
    data_root: str | Path = "data/raw",
    plots: bool = False,
    resource_statistics: ResourceMacroStatistics | None = None,
    extra_summary: dict | None = None,
) -> ProjectRunPaths:
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    timeseries_csv = destination / "timeseries.csv"
    summary_json = destination / "summary.json"
    _write_greenhouse_unit_timeseries(
        result,
        timeseries_csv,
        thermal_mass_node_enabled=project.crop.thermal_mass_node_enabled,
        moisture_buffer_node_enabled=project.crop.moisture_buffer_node_enabled,
    )
    resource_paths = _write_project_resource_outputs(
        project,
        case_name=case_name,
        result=result,
        output_dir=destination / "resources",
        controls=controls,
        data_root=Path(data_root),
        simulated=resource_statistics,
    )
    quality_paths = _write_project_quality_outputs(
        project,
        case_name=case_name,
        result=result,
        output_dir=destination / "quality",
        data_root=Path(data_root),
    )
    output_paths = {**resource_paths, **quality_paths}
    figures = write_project_greenhouse_unit_figures(result, destination) if plots else ()
    summary = _greenhouse_unit_summary(
        project,
        case_name=case_name,
        run_id=run_id,
        result=result,
        figures=figures,
        resource_paths=output_paths,
        solver=solver,
    )
    if extra_summary:
        summary.update(extra_summary)
    summary_json.write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return ProjectRunPaths(
        project_path=Path(project_path),
        output_dir=destination,
        timeseries_csv=timeseries_csv,
        summary_json=summary_json,
        figures=figures,
        resource_statistics_json=resource_paths.get("resource_statistics_json"),
        resource_statistics_report=resource_paths.get("resource_statistics_report"),
        resource_comparison_json=resource_paths.get("resource_comparison_json"),
        resource_comparison_report=resource_paths.get("resource_comparison_report"),
        quality_json=quality_paths.get("quality_json"),
        quality_report=quality_paths.get("quality_report"),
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
    sensor_co2_mg_m3 = [
        record.step.fluxes.sensor_co2_mg_m3 if record.step is not None else record.state.co2_mg_m3 for record in records
    ]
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
    axes[2].plot(hours, co2_mg_m3, label="global", color="tab:green")
    axes[2].plot(hours, sensor_co2_mg_m3, label="sensor", color="tab:olive", alpha=0.75)
    axes[2].set_ylabel("CO2 [mg m-3]")
    axes[2].set_xlabel("Time [h]")
    axes[2].legend(loc="best")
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


def _write_project_resource_outputs(
    project: GreenhouseProject,
    *,
    case_name: str,
    result: SimulationResult[GreenhouseUnitState, GreenhouseUnitInputs, GreenhouseUnitStep],
    output_dir: Path,
    controls: GreenhouseUnitWeatherControls | None,
    data_root: Path,
    simulated: ResourceMacroStatistics | None = None,
) -> dict[str, Path]:
    # The forward path supplies ledger-derived statistics directly (``simulated``); the
    # replay path integrates them from per-step fluxes.
    forward_supplied = simulated is not None
    if simulated is None:
        samples = _greenhouse_unit_resource_samples(project, result=result, controls=controls)
        simulated = summarize_resource_fluxes(samples)
    assessment_json, assessment_report = write_resource_statistics_outputs(
        simulated,
        assessment=assess_resource_macro_statistics(simulated),
        output_dir=output_dir,
    )
    paths = {
        "resource_statistics_json": assessment_json,
        "resource_statistics_report": assessment_report,
    }
    measured_records = None if forward_supplied else _load_measured_resource_records(project, case_name=case_name, data_root=data_root)
    if measured_records:
        measured = summarize_agc_resources(measured_records)
        comparison = compare_resource_macro_statistics(measured, simulated)
        comparison_json, comparison_report = write_resource_comparison_outputs(comparison, output_dir)
        paths["resource_comparison_json"] = comparison_json
        paths["resource_comparison_report"] = comparison_report
    return paths


def _write_project_quality_outputs(
    project: GreenhouseProject,
    *,
    case_name: str,
    result: SimulationResult[GreenhouseUnitState, GreenhouseUnitInputs, GreenhouseUnitStep],
    output_dir: Path,
    data_root: Path,
) -> dict[str, Path]:
    measured = _safe_resolve_project_control_dataset(project, case_name=case_name, data_root=data_root)
    if measured is None:
        return {}
    metrics = _project_quality_metrics(result, measured)
    if not metrics:
        return {}
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "quality_metrics.json"
    report_path = output_dir / "quality_metrics.md"
    payload = {name: asdict(metric) for name, metric in metrics.items()}
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    report_path.write_text(_project_quality_report(metrics), encoding="utf-8")
    return {
        "quality_json": json_path,
        "quality_report": report_path,
    }


def _project_quality_metrics(
    result: SimulationResult[GreenhouseUnitState, GreenhouseUnitInputs, GreenhouseUnitStep],
    measured,
) -> dict[str, DynamicRegressionMetrics]:
    series: dict[str, list[tuple[float, float, float]]] = {
        "air_temperature_c": [],
        "relative_humidity_percent": [],
        "vapour_pressure_pa": [],
        "co2_ppm": [],
    }
    for simulation_record in result.records:
        observed = measured.record_at(simulation_record.time_s)
        state = simulation_record.state
        simulated_temperature_c = state.air_temperature_k - 273.15
        try:
            simulated_rh = 100.0 * relative_humidity_from_vapour_pressure(simulated_temperature_c, state.vapour_pressure_pa)
        except ValueError:
            simulated_rh = None
        simulated_co2_mg_m3 = (
            simulation_record.step.fluxes.sensor_co2_mg_m3
            if simulation_record.step is not None
            else state.co2_mg_m3
        )
        if observed.indoor_temperature_c is not None:
            series["air_temperature_c"].append(
                (simulation_record.time_s, observed.indoor_temperature_c, simulated_temperature_c)
            )
        if observed.indoor_relative_humidity_percent is not None and simulated_rh is not None:
            series["relative_humidity_percent"].append(
                (simulation_record.time_s, observed.indoor_relative_humidity_percent, simulated_rh)
            )
        if observed.indoor_temperature_c is not None and observed.indoor_relative_humidity_percent is not None:
            observed_vapour = water_vapour_pressure(
                observed.indoor_temperature_c,
                observed.indoor_relative_humidity_percent,
            )
            series["vapour_pressure_pa"].append((simulation_record.time_s, observed_vapour, state.vapour_pressure_pa))
        if observed.indoor_co2_ppm is not None:
            series["co2_ppm"].append(
                (simulation_record.time_s, observed.indoor_co2_ppm, co2_mg_m3_to_ppm(simulated_co2_mg_m3))
            )
    metrics: dict[str, DynamicRegressionMetrics] = {}
    for name, values in series.items():
        if len(values) < 2:
            continue
        metrics[name] = DynamicRegressionMetrics.from_time_series(
            (item[0] for item in values),
            (item[1] for item in values),
            (item[2] for item in values),
            window_s=86400.0,
        )
    return metrics


def _project_quality_report(metrics: dict[str, DynamicRegressionMetrics]) -> str:
    lines = [
        "# Project Simulation Quality",
        "",
        "| Variable | Samples | RMSE | MAE | Bias | Increment RMSE | Drift per hour |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, metric in metrics.items():
        lines.append(
            f"| `{name}` | {metric.level.count} | {metric.level.rmse:.4g} | "
            f"{metric.level.mae:.4g} | {metric.level.bias:.4g} | "
            f"{metric.increments.rmse:.4g} | {metric.drift.drift_per_hour:.4g} |"
        )
    lines.append("")
    lines.append("Increment metrics compare one-step changes, which are often more useful than full-horizon level error for dynamic states.")
    lines.append("")
    return "\n".join(lines)


def _greenhouse_unit_resource_samples(
    project: GreenhouseProject,
    *,
    result: SimulationResult[GreenhouseUnitState, GreenhouseUnitInputs, GreenhouseUnitStep],
    controls: GreenhouseUnitWeatherControls | None,
):
    selected_controls = controls or GreenhouseUnitWeatherControls()
    dripper = project.equipment.irrigation.to_dripper_line()
    samples = []
    for previous, record in zip(result.records, result.records[1:]):
        if record.step is None:
            continue
        dt_s = record.time_s - previous.time_s
        if dt_s <= 0.0:
            continue
        irrigation = dripper.irrigate(
            duration_s=dt_s,
            control=selected_controls.irrigation_control,
            drain_target_fraction=selected_controls.drain_target_fraction,
        )
        irrigation_rate = irrigation.water_kg_m2 / dt_s
        drain_rate = irrigation_rate * selected_controls.drain_target_fraction
        samples.append(
            greenhouse_unit_resource_flux_sample(
                time_s=previous.time_s,
                dt_s=dt_s,
                fluxes=record.step.fluxes,
                irrigation_kg_m2_s=irrigation_rate,
                drain_kg_m2_s=drain_rate,
            )
        )
    return tuple(samples)


def _load_measured_resource_records(
    project: GreenhouseProject,
    *,
    case_name: str,
    data_root: Path,
):
    case = project.simulation_case(case_name)
    if not case.forcing_source:
        return ()
    parts = case.forcing_source.split(":", 1)
    family = parts[0].strip().lower()
    if family not in {"agc", "agc_2019"}:
        return ()
    team = parts[1].strip() if len(parts) == 2 and parts[1].strip() else "Reference"
    root = data_root / "agc_2019"
    resources_path = root / team / "Resources.csv"
    if not resources_path.exists():
        return ()
    return tuple(
        record
        for record in load_agc_resource_records(root, team=team)
        if case.start_s <= record.time_s < case.stop_s
    )


def _write_greenhouse_unit_timeseries(
    result: SimulationResult[GreenhouseUnitState, GreenhouseUnitInputs, GreenhouseUnitStep],
    path: Path,
    *,
    thermal_mass_node_enabled: bool = True,
    moisture_buffer_node_enabled: bool = True,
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
                "local_co2_mg_m3",
                "sensor_co2_mg_m3",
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
                "vapour_pressure_clipping_pa",
                "vapour_pressure_supersaturation_clipping_pa",
                "co2_clipping_mg_m3",
                "thermal_mass_temperature_k",
                "moisture_buffer_vapour_pressure_pa",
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
                    fluxes.local_co2_mg_m3 if fluxes is not None else state.local_co2_mg_m3 or "",
                    fluxes.sensor_co2_mg_m3 if fluxes is not None else "",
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
                    fluxes.vapour_pressure_clipping_pa if fluxes is not None else "",
                    fluxes.vapour_pressure_supersaturation_clipping_pa if fluxes is not None else "",
                    fluxes.co2_clipping_mg_m3 if fluxes is not None else "",
                    # WR-02 / D-06: blank when the node is disabled, for BOTH solvers.
                    # The fixed path returns None when disabled; the IVP pack/unpack
                    # seeds/returns concrete air-value floats even when disabled, so the
                    # node-enabled config (not the state field being None) is the
                    # solver-agnostic gate that keeps the CSV schema solver-independent.
                    state.thermal_mass_temperature_k
                    if (thermal_mass_node_enabled and state.thermal_mass_temperature_k is not None)
                    else "",
                    state.moisture_buffer_vapour_pressure_pa
                    if (moisture_buffer_node_enabled and state.moisture_buffer_vapour_pressure_pa is not None)
                    else "",
                )
            )


def _greenhouse_unit_summary(
    project: GreenhouseProject,
    *,
    case_name: str,
    run_id: str,
    result: SimulationResult[GreenhouseUnitState, GreenhouseUnitInputs, GreenhouseUnitStep],
    figures: tuple[Path, ...] = (),
    resource_paths: dict[str, Path] | None = None,
    solver: str = "fixed",
) -> dict[str, object]:
    final = result.final_state
    resources = resource_paths or {}
    numerical_diagnostics = _greenhouse_unit_numerical_diagnostics(result)
    solver_diagnostics = dict(result.diagnostics.get("solver_diagnostics", {}))
    return {
        "project_id": project.project_id,
        "project_name": project.name,
        "case_name": case_name,
        "run_id": run_id,
        "solver": solver,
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
        "numerical_diagnostics": numerical_diagnostics,
        "solver_diagnostics": solver_diagnostics,
        "figures": [path.name for path in figures],
        "resources": {name: str(path.relative_to(path.parent.parent)) for name, path in resources.items()},
    }


def _greenhouse_unit_numerical_diagnostics(
    result: SimulationResult[GreenhouseUnitState, GreenhouseUnitInputs, GreenhouseUnitStep],
) -> dict[str, float | int]:
    vapour = [
        record.step.fluxes.vapour_pressure_clipping_pa
        for record in result.records
        if record.step is not None
    ]
    supersaturation = [
        record.step.fluxes.vapour_pressure_supersaturation_clipping_pa
        for record in result.records
        if record.step is not None
    ]
    co2 = [
        record.step.fluxes.co2_clipping_mg_m3
        for record in result.records
        if record.step is not None
    ]
    vapour_pressure_clipping_event_count = sum(1 for value in vapour if value > 0.0)
    supersaturation_clipping_event_count = sum(1 for value in supersaturation if value > 0.0)
    co2_clipping_event_count = sum(1 for value in co2 if value > 0.0)

    # WIRE-04: the four bare-named keys carry integer clip-event COUNTS (A1: "explicit
    # numeric values; zero counts valid" -> event counts). Zero is valid, absent is a
    # WIRE-04 failure. The _pa/_mg_m3 suffix names the physical quantity whose clip
    # events are counted, not the value's unit.
    #
    # D-03: on the IVP path the per-interval accumulator counts are threaded into
    # result.diagnostics["clip_event_counts"] (builder._greenhouse_unit_ivp_to_simulation_result).
    # Prefer them over the recomputed diagnostic unit.step fluxes (which under-report).
    # On the fixed path no clip_event_counts sub-dict is present -> derive from fluxes.
    clip_event_counts = result.diagnostics.get("clip_event_counts")
    if clip_event_counts is not None:
        vapour_pressure_clipping_pa = int(clip_event_counts["vapour_pressure"])
        co2_clipping_mg_m3 = int(clip_event_counts["co2"])
        moisture_buffer_clipping_pa = int(clip_event_counts["moisture_buffer"])
        # WR-01 / D-05: source the supersaturation bare key from the IVP accumulator
        # too (structurally ~0 — the smooth relaxation sink absorbs supersaturation on
        # the IVP path, so there is no hard clip to count). NEVER the recomputed
        # diagnostic unit.step Euler re-clip, which over-reports on humid windows the
        # events the adaptive solve never produced.
        supersaturation_clipping_pa = int(clip_event_counts["supersaturation"])
    else:
        vapour_pressure_clipping_pa = vapour_pressure_clipping_event_count
        co2_clipping_mg_m3 = co2_clipping_event_count
        # The fixed path has no moisture-buffer clip source -> explicit numeric zero
        # (never absent). D-05 / DERIV-05.
        moisture_buffer_clipping_pa = 0
        # Fixed path: the honest hard-clip count is the per-step Euler re-clip flux count.
        supersaturation_clipping_pa = supersaturation_clipping_event_count

    return {
        "step_count": len(vapour),
        "vapour_pressure_clipping_event_count": vapour_pressure_clipping_event_count,
        "vapour_pressure_clipping_total_pa": sum(vapour),
        "vapour_pressure_clipping_max_pa": max(vapour, default=0.0),
        "vapour_pressure_supersaturation_clipping_event_count": supersaturation_clipping_event_count,
        "vapour_pressure_supersaturation_clipping_total_pa": sum(supersaturation),
        "vapour_pressure_supersaturation_clipping_max_pa": max(supersaturation, default=0.0),
        "co2_clipping_event_count": co2_clipping_event_count,
        "co2_clipping_total_mg_m3": sum(co2),
        "co2_clipping_max_mg_m3": max(co2, default=0.0),
        # Four bare-named WIRE-04 keys (always present; integer event counts).
        "vapour_pressure_clipping_pa": vapour_pressure_clipping_pa,
        # D-05 / WR-01: honest hard-clip count (~0 on IVP; the smooth sink absorbs it).
        # Never the relaxation-sink integral, and never the fixed-step Euler re-clip on
        # the IVP path. Sourced from the IVP accumulator (clip_event_counts) on the IVP
        # path and from the fixed-step fluxes on the fixed path. Same semantics on both.
        "vapour_pressure_supersaturation_clipping_pa": supersaturation_clipping_pa,
        "co2_clipping_mg_m3": co2_clipping_mg_m3,
        "moisture_buffer_clipping_pa": moisture_buffer_clipping_pa,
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
