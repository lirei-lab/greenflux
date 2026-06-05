"""Build executable models from project definitions."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from greenflux.crop.model import StagedTomatoCropModel
from greenflux.equations.psychrometrics import water_vapour_pressure
from greenflux.io.calibration_data import CalibrationClimateRecord, load_agc_climate_records, load_greenlight_raw_records
from greenflux.projects.schema import GreenhouseProject, SimulationCaseDefinition
from greenflux.simulators.core import SimulationResult, simulate_fixed_step
from greenflux.systems.greenhouse_1 import Greenhouse1Parameters
from greenflux.systems.greenhouse_unit import GreenhouseUnit, GreenhouseUnitInputs, GreenhouseUnitParameters, GreenhouseUnitState, GreenhouseUnitStep
from greenflux.weather.pvlib_io import load_weather_file
from greenflux.weather.schema import WeatherDataset, WeatherRecord


@dataclass(frozen=True)
class ProjectModelBundle:
    project: GreenhouseProject
    case: SimulationCaseDefinition
    unit_parameters: GreenhouseUnitParameters
    greenhouse_1_parameters: Greenhouse1Parameters
    output_dir: Path


@dataclass(frozen=True)
class GreenhouseUnitWeatherControls:
    outside_co2_mg_m3: float = 700.0
    roof_opening: float = 0.0
    screen_closure: float = 0.0
    heating_power_w_m2: float = 0.0
    lighting_power_w_m2: float = 0.0


def build_greenhouse_unit(project: GreenhouseProject) -> GreenhouseUnit:
    project.validate()
    crop_model = StagedTomatoCropModel(parameters=project.crop.parameters, fruit_parameters=project.crop.fruit_development)
    return GreenhouseUnit(parameters=project.to_greenhouse_unit_parameters(), crop_model=crop_model)


def initial_greenhouse_unit_state(
    project: GreenhouseProject,
    *,
    air_temperature_c: float = 20.0,
    relative_humidity_percent: float = 70.0,
    co2_ppm: float = 400.0,
) -> GreenhouseUnitState:
    project.validate()
    crop_model = StagedTomatoCropModel(parameters=project.crop.parameters, fruit_parameters=project.crop.fruit_development)
    return GreenhouseUnitState(
        air_temperature_k=air_temperature_c + 273.15,
        vapour_pressure_pa=water_vapour_pressure(air_temperature_c, relative_humidity_percent),
        co2_mg_m3=co2_ppm * 1.94,
        crop=crop_model.initial_state(),
    )


def resolve_project_weather(
    project: GreenhouseProject,
    *,
    case_name: str | None = None,
    data_root: str | Path = "data/raw",
    project_root: str | Path = ".",
) -> WeatherDataset:
    """Resolve a project's declared real-weather source into a dataset."""

    project.validate()
    case = project.simulation_case(case_name) if case_name is not None else None
    source = case.forcing_source if case is not None else None
    if source:
        resolved = _resolve_forcing_source(source, data_root=Path(data_root))
        if resolved is not None:
            return _subset_for_case(resolved, case)
    if project.site.weather_file is not None:
        weather_file = project.site.weather_file
        path = Path(weather_file.path)
        if not path.is_absolute():
            path = Path(project_root) / path
        dataset = load_weather_file(path, file_type=weather_file.file_type, coerce_year=weather_file.coerce_year)
        return _subset_for_case(dataset, case)
    raise ValueError("project does not define a resolvable weather_file or forcing_source")


def greenhouse_unit_weather_input_schedule(
    weather: WeatherDataset,
    *,
    controls: GreenhouseUnitWeatherControls | None = None,
):
    """Build a hold-previous input schedule from measured weather records."""

    weather_controls = controls or GreenhouseUnitWeatherControls()

    def schedule(time_s: float, _state: GreenhouseUnitState) -> GreenhouseUnitInputs:
        record = weather.record_at(time_s)
        return record.to_greenhouse_unit_inputs(
            outside_co2_mg_m3=weather_controls.outside_co2_mg_m3,
            roof_opening=weather_controls.roof_opening,
            screen_closure=weather_controls.screen_closure,
            heating_power_w_m2=weather_controls.heating_power_w_m2,
            lighting_power_w_m2=weather_controls.lighting_power_w_m2,
        )

    return schedule


def simulate_project_greenhouse_unit(
    project: GreenhouseProject,
    *,
    case_name: str,
    weather: WeatherDataset | None = None,
    controls: GreenhouseUnitWeatherControls | None = None,
    data_root: str | Path = "data/raw",
    project_root: str | Path = ".",
    initial_state: GreenhouseUnitState | None = None,
) -> SimulationResult[GreenhouseUnitState, GreenhouseUnitInputs, GreenhouseUnitStep]:
    """Run a project case against real resolved weather forcing."""

    case = project.simulation_case(case_name)
    dataset = weather or resolve_project_weather(
        project,
        case_name=case_name,
        data_root=data_root,
        project_root=project_root,
    )
    state = initial_state or initial_greenhouse_unit_state(project)
    unit = build_greenhouse_unit(project)
    return simulate_fixed_step(
        unit,
        initial_state=state,
        input_schedule=greenhouse_unit_weather_input_schedule(dataset, controls=controls),
        start_s=case.start_s,
        stop_s=case.stop_s,
        dt_s=case.dt_s,
    )


def build_project_model_bundle(
    project: GreenhouseProject,
    *,
    case_name: str,
    output_root: str | Path = "outputs/projects",
) -> ProjectModelBundle:
    project.validate()
    case = project.simulation_case(case_name)
    case.validate()
    output_dir = Path(output_root) / project.project_id / case.name
    return ProjectModelBundle(
        project=project,
        case=case,
        unit_parameters=project.to_greenhouse_unit_parameters(),
        greenhouse_1_parameters=project.to_greenhouse_1_parameters(),
        output_dir=output_dir,
    )


def _resolve_forcing_source(source: str, *, data_root: Path) -> WeatherDataset | None:
    parts = source.split(":", 1)
    family = parts[0].strip().lower()
    detail = parts[1].strip() if len(parts) == 2 else ""
    if family == "greenlight":
        installation = detail or "HPS"
        records = load_greenlight_raw_records(data_root / "greenlight_led_hps", installation=installation)
        return _weather_from_calibration_records(records, source_format="greenlight_raw")
    if family in {"agc", "agc_2019"}:
        team = detail or "Reference"
        records = load_agc_climate_records(data_root / "agc_2019", team=team)
        return _weather_from_calibration_records(records, source_format="agc_2019")
    return None


def _weather_from_calibration_records(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    source_format: str,
) -> WeatherDataset:
    weather_records = tuple(
        WeatherRecord(
            time_s=record.time_s,
            timestamp=record.timestamp,
            source=record.source,
            temperature_c=record.outside_temperature_c,
            relative_humidity_percent=record.outside_relative_humidity_percent,
            global_horizontal_w_m2=record.global_radiation_w_m2,
            wind_speed_m_s=record.wind_speed_m_s,
            rain_mm=record.rain,
        )
        for record in records
        if record.outside_temperature_c is not None and record.outside_relative_humidity_percent is not None
    )
    return WeatherDataset(records=weather_records, source_path=source_format)


def _subset_for_case(dataset: WeatherDataset, case: SimulationCaseDefinition | None) -> WeatherDataset:
    if case is None:
        return dataset
    return dataset.subset(start_s=case.start_s, stop_s=case.stop_s)


__all__ = [
    "GreenhouseUnitWeatherControls",
    "ProjectModelBundle",
    "build_greenhouse_unit",
    "build_project_model_bundle",
    "greenhouse_unit_weather_input_schedule",
    "initial_greenhouse_unit_state",
    "resolve_project_weather",
    "simulate_project_greenhouse_unit",
]
