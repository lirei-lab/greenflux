"""Build executable models from project definitions."""

from __future__ import annotations

from dataclasses import dataclass, replace
from statistics import mean
from pathlib import Path

from greenflux.components.air import AirState
from greenflux.constants import co2_ppm_to_mg_m3, celsius_to_kelvin, kelvin_to_celsius
from greenflux.crop.model import StagedTomatoCropModel
from greenflux.equations.psychrometrics import water_vapour_pressure
from greenflux.flows.mass_transfer import cover_condensation_vapour_sink_kg_m2_s
from greenflux.io.calibration_data import CalibrationClimateRecord, load_agc_climate_records, load_greenlight_raw_records
from greenflux.projects.schema import CO2MixingDefinition, GreenhouseCalibrationProfile, GreenhouseProject, SimulationCaseDefinition
from greenflux.simulators.core import SimulationRecord, SimulationResult, simulate_fixed_step
from greenflux.simulators.scipy import ScipyIVPOptions
from greenflux.systems.greenhouse_1 import Greenhouse1Parameters
from greenflux.systems.greenhouse_unit import GreenhouseUnit, GreenhouseUnitInputs, GreenhouseUnitParameters, GreenhouseUnitState, GreenhouseUnitStep
from greenflux.systems.greenhouse_unit_ode import GreenhouseUnitIVPResult, simulate_greenhouse_unit_ivp
from greenflux.weather.pvlib_io import load_weather_file
from greenflux.weather.schema import WeatherDataset, WeatherRecord


PROJECT_GREENHOUSE_SOLVERS = ("fixed", "ivp")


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
    co2_injection_mg_m2_s: float = 0.0
    crop_water_stress: float = 1.0
    dehumidifier_control: float = 0.0
    fogging_control: float = 0.0
    irrigation_control: float = 0.0
    drain_target_fraction: float = 0.0

    def __post_init__(self) -> None:
        if self.co2_injection_mg_m2_s < 0.0:
            raise ValueError("co2_injection_mg_m2_s must be non-negative")
        if not 0.0 <= self.crop_water_stress <= 1.0:
            raise ValueError("crop_water_stress must be in [0, 1]")
        if not 0.0 <= self.dehumidifier_control <= 1.0:
            raise ValueError("dehumidifier_control must be in [0, 1]")
        if not 0.0 <= self.fogging_control <= 1.0:
            raise ValueError("fogging_control must be in [0, 1]")
        if not 0.0 <= self.irrigation_control <= 1.0:
            raise ValueError("irrigation_control must be in [0, 1]")
        if not 0.0 <= self.drain_target_fraction <= 1.0:
            raise ValueError("drain_target_fraction must be in [0, 1]")


@dataclass(frozen=True)
class CalibrationControlDataset:
    """Measured actuator/control records aligned with a project forcing source."""

    records: tuple[CalibrationClimateRecord, ...]
    source_path: str

    def __post_init__(self) -> None:
        if not self.records:
            raise ValueError("control dataset must contain at least one record")

    def record_at(self, time_s: float) -> CalibrationClimateRecord:
        selected = self.records[0]
        for record in self.records:
            if record.time_s > time_s:
                break
            selected = record
        return selected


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
        air_temperature_k=celsius_to_kelvin(air_temperature_c),
        vapour_pressure_pa=water_vapour_pressure(air_temperature_c, relative_humidity_percent),
        co2_mg_m3=co2_ppm_to_mg_m3(co2_ppm),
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
    project: GreenhouseProject | None = None,
    measured_controls: CalibrationControlDataset | None = None,
    calibration_profile: GreenhouseCalibrationProfile | None = None,
):
    """Build a hold-previous input schedule from measured weather records."""

    weather_controls = controls or GreenhouseUnitWeatherControls()

    def schedule(time_s: float, state: GreenhouseUnitState) -> GreenhouseUnitInputs:
        record = weather.record_at(time_s)
        base = record.to_greenhouse_unit_inputs(
            outside_co2_mg_m3=weather_controls.outside_co2_mg_m3,
            roof_opening=weather_controls.roof_opening,
            screen_closure=weather_controls.screen_closure,
            heating_power_w_m2=weather_controls.heating_power_w_m2,
            lighting_power_w_m2=weather_controls.lighting_power_w_m2,
            co2_injection_mg_m2_s=weather_controls.co2_injection_mg_m2_s,
            crop_water_stress=weather_controls.crop_water_stress,
            dehumidifier_control=weather_controls.dehumidifier_control,
            fogging_control=weather_controls.fogging_control,
        )
        if project is None:
            return base
        if measured_controls is None:
            # No measured-control record to drive the calibrated sink, so apply it from
            # the weather record instead. Without this branch every non-replay caller
            # (studies, forward runs) silently drops condensation_multiplier, i.e. runs a
            # winter greenhouse with no passive dehumidification at all.
            return _with_cover_condensation_sink(base, project, state, calibration_profile)
        return _apply_measured_controls(
            project,
            base,
            measured_controls.record_at(time_s),
            state,
            controls=weather_controls,
            calibration_profile=calibration_profile,
        )

    return schedule


def simulate_project_greenhouse_unit(
    project: GreenhouseProject,
    *,
    case_name: str,
    weather: WeatherDataset | None = None,
    controls: GreenhouseUnitWeatherControls | None = None,
    use_measured_controls: bool = True,
    solver: str = "fixed",
    ivp_method: str = "RK45",
    ivp_relative_tolerance: float = 1e-6,
    ivp_absolute_tolerance: float = 1e-9,
    data_root: str | Path = "data/raw",
    project_root: str | Path = ".",
    initial_state: GreenhouseUnitState | None = None,
    calibration_profile_name: str | None = None,
) -> SimulationResult[GreenhouseUnitState, GreenhouseUnitInputs, GreenhouseUnitStep]:
    """Run a project case against real resolved weather forcing.

    ``calibration_profile_name=None`` applies the project's declared
    ``default_calibration_profile``.
    """

    if solver not in PROJECT_GREENHOUSE_SOLVERS:
        raise ValueError(f"solver must be one of {', '.join(PROJECT_GREENHOUSE_SOLVERS)}")
    case = project.simulation_case(case_name)
    dataset = weather or resolve_project_weather(
        project,
        case_name=case_name,
        data_root=data_root,
        project_root=project_root,
    )
    control_dataset = None if weather is not None or not use_measured_controls else resolve_project_control_dataset(
        project,
        case_name=case_name,
        data_root=data_root,
    )
    state = initial_state or initial_greenhouse_unit_state(project)
    calibration_profile = _resolve_calibration_profile(project, calibration_profile_name)
    # Apply the selected profile's definition-level calibration to the project the
    # unit is built from, so project-run honours the same envelope/ventilation/CO2
    # calibration as the validated replay (the profile previously reached only the
    # input schedule). Both the unit build and the input schedule use the calibrated
    # project so their venting/geometry agree. See docs/internal/model_structural_review.md.
    unit_project = project if calibration_profile is None else _apply_profile_to_project(project, calibration_profile)
    unit = build_greenhouse_unit(unit_project)
    if calibration_profile is not None:
        # envelope_screen_insulation_factor is a unit parameter, not a project-
        # definition field, so it is applied post-build (byte-stable at 0.0).
        unit.parameters = replace(
            unit.parameters,
            envelope_screen_insulation_factor=calibration_profile.envelope_screen_insulation_factor,
        )
    input_schedule = greenhouse_unit_weather_input_schedule(
        dataset,
        controls=controls,
        project=unit_project,
        measured_controls=control_dataset,
        calibration_profile=calibration_profile,
    )
    if solver == "fixed":
        return simulate_fixed_step(
            unit,
            initial_state=state,
            input_schedule=input_schedule,
            start_s=case.start_s,
            stop_s=case.stop_s,
            dt_s=case.dt_s,
        )
    options = ScipyIVPOptions(
        method=ivp_method,
        relative_tolerance=ivp_relative_tolerance,
        absolute_tolerance=ivp_absolute_tolerance,
        max_step_s=case.dt_s,
    )
    ivp = simulate_greenhouse_unit_ivp(
        unit,
        initial_state=state,
        input_schedule=input_schedule,
        start_s=case.start_s,
        stop_s=case.stop_s,
        t_eval_s=_case_time_grid(case),
        options=options,
    )
    return _greenhouse_unit_ivp_to_simulation_result(
        unit,
        ivp.states,
        input_schedule=input_schedule,
        times_s=ivp.time_s,
        diagnostics={
            "solver_diagnostics": _greenhouse_unit_ivp_solver_diagnostics(ivp, options=options),
            # D-03: the real per-interval clip-event counts from the IVP accumulator
            # (not the recomputed diagnostic unit.step). Routed into the summary's
            # four bare numerical_diagnostics keys (WIRE-04).
            "clip_event_counts": {
                "vapour_pressure": ivp.vapour_pressure_clipping_event_count,
                "co2": ivp.co2_clipping_event_count,
                "local_co2": ivp.local_co2_clipping_event_count,
                "moisture_buffer": ivp.moisture_buffer_clipping_event_count,
                # D-05 / WR-01: honest IVP supersaturation HARD-clip count. The IVP
                # path absorbs supersaturation through the smooth saturation-relaxation
                # sink (DERIV-03), never a hard clip, so unpack_* has no supersaturation
                # floor — the structural count is zero. Threaded explicitly so the bare
                # numerical_diagnostics key reads from the IVP accumulator (like the
                # other three keys) instead of the fixed-step Euler re-clip flux.
                "supersaturation": 0,
            },
        },
    )


def _case_time_grid(case: SimulationCaseDefinition) -> tuple[float, ...]:
    if case.dt_s <= 0.0:
        raise ValueError("case dt_s must be positive")
    times = [case.start_s]
    time_s = case.start_s
    while time_s < case.stop_s:
        time_s = min(case.stop_s, time_s + case.dt_s)
        times.append(time_s)
    return tuple(times)


def _greenhouse_unit_ivp_to_simulation_result(
    unit: GreenhouseUnit,
    states: tuple[GreenhouseUnitState, ...],
    *,
    input_schedule,
    times_s: tuple[float, ...],
    diagnostics: dict[str, object] | None = None,
) -> SimulationResult[GreenhouseUnitState, GreenhouseUnitInputs, GreenhouseUnitStep]:
    if len(states) != len(times_s):
        raise ValueError("states and times_s must have the same length")
    if not states:
        raise ValueError("IVP result must contain at least one state")
    first_inputs = input_schedule(times_s[0], states[0])
    records: list[SimulationRecord[GreenhouseUnitState, GreenhouseUnitInputs, GreenhouseUnitStep]] = [
        SimulationRecord(time_s=times_s[0], state=states[0], inputs=first_inputs, step=None)
    ]
    for previous_time_s, time_s, previous_state, state in zip(times_s, times_s[1:], states, states[1:], strict=False):
        dt_s = time_s - previous_time_s
        if dt_s <= 0.0:
            raise ValueError("IVP result times must be strictly increasing")
        inputs = input_schedule(previous_time_s, previous_state)
        diagnostic_step = unit.step(previous_state, inputs, dt_s=dt_s, time_s=previous_time_s)
        step = GreenhouseUnitStep(
            state=state,
            fluxes=diagnostic_step.fluxes,
            air=AirState(temperature_k=state.air_temperature_k, vapour_pressure_pa=state.vapour_pressure_pa),
        )
        records.append(SimulationRecord(time_s=time_s, state=state, inputs=inputs, step=step))
    return SimulationResult(records=tuple(records), diagnostics=diagnostics or {})


def _greenhouse_unit_ivp_solver_diagnostics(
    ivp: GreenhouseUnitIVPResult,
    *,
    options: ScipyIVPOptions,
) -> dict[str, object]:
    event_times = tuple(tuple(float(value) for value in event) for event in ivp.ivp_result.event_times)
    return {
        "type": "scipy_solve_ivp",
        "method": options.method,
        "relative_tolerance": options.relative_tolerance,
        "absolute_tolerance": options.absolute_tolerance,
        "max_step_s": options.max_step_s,
        "success": ivp.ivp_result.success,
        "status": ivp.ivp_result.status,
        "message": ivp.ivp_result.message,
        "evaluation_count": ivp.ivp_result.evaluation_count,
        "jacobian_evaluation_count": ivp.ivp_result.jacobian_evaluation_count,
        "lu_decomposition_count": ivp.ivp_result.lu_decomposition_count,
        "event_count": sum(len(event) for event in event_times),
        "event_times_s": [list(event) for event in event_times],
    }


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


def resolve_project_control_dataset(
    project: GreenhouseProject,
    *,
    case_name: str | None = None,
    data_root: str | Path = "data/raw",
) -> CalibrationControlDataset | None:
    """Resolve measured actuator/control records for supported forcing sources."""

    case = project.simulation_case(case_name) if case_name is not None else None
    source = case.forcing_source if case is not None else None
    if not source:
        return None
    parts = source.split(":", 1)
    family = parts[0].strip().lower()
    detail = parts[1].strip() if len(parts) == 2 else ""
    root = Path(data_root)
    if family == "greenlight":
        installation = detail or "HPS"
        records = load_greenlight_raw_records(root / "greenlight_led_hps", installation=installation)
        return _subset_control_dataset(CalibrationControlDataset(records=records, source_path=f"greenlight:{installation}"), case)
    if family in {"agc", "agc_2019"}:
        team = detail or "Reference"
        records = load_agc_climate_records(root / "agc_2019", team=team)
        return _subset_control_dataset(CalibrationControlDataset(records=records, source_path=f"agc_2019:{team}"), case)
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


def _subset_control_dataset(
    dataset: CalibrationControlDataset,
    case: SimulationCaseDefinition | None,
) -> CalibrationControlDataset:
    if case is None:
        return dataset
    records = tuple(record for record in dataset.records if case.start_s <= record.time_s <= case.stop_s)
    return CalibrationControlDataset(records=records, source_path=dataset.source_path) if records else dataset


def _subset_for_case(dataset: WeatherDataset, case: SimulationCaseDefinition | None) -> WeatherDataset:
    if case is None:
        return dataset
    return dataset.subset(start_s=case.start_s, stop_s=case.stop_s)


def _with_cover_condensation_sink(
    base: GreenhouseUnitInputs,
    project: GreenhouseProject,
    state: GreenhouseUnitState,
    calibration_profile: GreenhouseCalibrationProfile | None,
) -> GreenhouseUnitInputs:
    """Add the calibrated cover-condensation vapour sink to a weather-only input record.

    The replay path applies the same term from the measured-control record inside
    ``_apply_measured_controls``; this is the weather-driven equivalent, so the two paths
    stay a single physical model rather than diverging on which term they carry.
    """

    profile = calibration_profile or GreenhouseCalibrationProfile()
    sink = cover_condensation_vapour_sink_kg_m2_s(
        floor_area_m2=project.geometry.floor_area_m2,
        air_temperature_k=state.air_temperature_k,
        vapour_pressure_air_pa=state.vapour_pressure_pa,
        outside_temperature_c=kelvin_to_celsius(base.outside_temperature_k),
        wind_speed_m_s=base.wind_speed_m_s,
        multiplier=profile.condensation_multiplier,
    )
    # A closed screen shades the cover, so it condenses over a smaller exposed area. The
    # measured-control path already derives this; without it here a study or forward run that
    # closes a screen condenses on a fully exposed cover. Live: the HPS profile enables the
    # dynamic condensation surfaces, which read this fraction.
    return replace(
        base,
        vapour_sink_kg_m2_s=base.vapour_sink_kg_m2_s + sink,
        cover_condensation_exposure_fraction=(
            1.0 - base.screen_closure * project.envelope.screen_heat_loss_reduction
        ),
    )


def _apply_measured_controls(
    project: GreenhouseProject,
    base: GreenhouseUnitInputs,
    record: CalibrationClimateRecord,
    state: GreenhouseUnitState,
    *,
    controls: GreenhouseUnitWeatherControls,
    calibration_profile: GreenhouseCalibrationProfile | None,
) -> GreenhouseUnitInputs:
    profile = calibration_profile or GreenhouseCalibrationProfile()
    roof_opening = controls.roof_opening
    measured_roof = _mean_defined(record.vent_lee_percent, record.vent_wind_percent)
    if measured_roof is not None:
        roof_opening = _fraction(profile.ventilation_opening_scale * measured_roof / 100.0)
    screen_closure = controls.screen_closure
    measured_screen = _max_defined(record.energy_screen_percent, record.blackout_screen_percent)
    if measured_screen is not None:
        screen_closure = _fraction(measured_screen / 100.0)
    lighting_power = controls.lighting_power_w_m2
    if record.lighting_percent is not None:
        lighting_power = project.equipment.lighting.installed_power_w_m2 * _fraction(record.lighting_percent / 100.0)
    heating_power = controls.heating_power_w_m2
    pipe_heat = _pipe_heating_proxy_w_m2(
        record,
        state,
        floor_area_m2=project.geometry.floor_area_m2,
        multiplier=profile.pipe_heat_transfer_multiplier,
    )
    if pipe_heat is not None:
        heating_power = pipe_heat
    co2_injection = controls.co2_injection_mg_m2_s
    co2_signal = _co2_signal(record.co2_injection)
    if co2_signal is not None:
        co2_injection = (
            profile.co2_injection_duty_factor
            * project.equipment.effective_co2_injection_capacity_mg_m2_s
            * co2_signal
        )
    # Calibrated cover-condensation vapour sink — the same shared helper the validated
    # replay path applies, so project-run reproduces the profile's humidity/latent
    # behaviour instead of silently dropping condensation_multiplier. Skipped only when
    # the record has no outside temperature (project-run is lenient about missing data).
    vapour_sink = base.vapour_sink_kg_m2_s
    if record.outside_temperature_c is not None:
        vapour_sink += cover_condensation_vapour_sink_kg_m2_s(
            floor_area_m2=project.geometry.floor_area_m2,
            air_temperature_k=state.air_temperature_k,
            vapour_pressure_air_pa=state.vapour_pressure_pa,
            outside_temperature_c=record.outside_temperature_c,
            wind_speed_m_s=record.wind_speed_m_s or 0.0,
            multiplier=profile.condensation_multiplier,
        )
    return GreenhouseUnitInputs(
        outside_temperature_k=base.outside_temperature_k,
        outside_relative_humidity_percent=base.outside_relative_humidity_percent,
        outside_co2_mg_m3=base.outside_co2_mg_m3,
        wind_speed_m_s=base.wind_speed_m_s,
        global_radiation_w_m2=base.global_radiation_w_m2,
        sky_temperature_k=base.sky_temperature_k,
        roof_opening=roof_opening,
        screen_closure=screen_closure,
        heating_power_w_m2=heating_power,
        lighting_power_w_m2=lighting_power,
        co2_injection_mg_m2_s=co2_injection,
        crop_water_stress=base.crop_water_stress,
        vapour_source_kg_m2_s=base.vapour_source_kg_m2_s,
        vapour_sink_kg_m2_s=vapour_sink,
        cover_condensation_exposure_fraction=1.0 - screen_closure * project.envelope.screen_heat_loss_reduction,
        screen_condensation_exposure_fraction=base.screen_condensation_exposure_fraction,
        floor_condensation_exposure_fraction=base.floor_condensation_exposure_fraction,
        dehumidifier_control=base.dehumidifier_control,
        fogging_control=base.fogging_control,
    )


def _default_calibration_profile(project: GreenhouseProject) -> GreenhouseCalibrationProfile | None:
    try:
        return project.calibration_profile()
    except KeyError:
        return None


def _resolve_calibration_profile(
    project: GreenhouseProject, name: str | None
) -> GreenhouseCalibrationProfile | None:
    """Resolve a named calibration profile.

    ``None`` selects the project's declared ``default_calibration_profile``
    (itself defaulting to ``"measured_replay"``), so an unqualified run picks up
    whichever profile the project promotes as its default. The lenient name
    ``"measured_replay"`` preserves the missing -> ``None`` behaviour. Any other
    explicitly-requested name that is absent raises a loud ``ValueError`` listing
    the available profile names rather than silently falling back to ``None``.
    """

    if name is None:
        name = project.default_calibration_profile
    if name == "measured_replay":
        return _default_calibration_profile(project)
    try:
        return project.calibration_profile(name)
    except KeyError:
        available = ", ".join(profile.name for profile in project.calibration_profiles)
        raise ValueError(
            f"unknown calibration profile {name!r}; available: {available}"
        ) from None


def apply_greenlight_calibration_to_project(
    project: GreenhouseProject,
    *,
    effective_envelope_u_w_m2_k: float | None,
    vent_area_multiplier: float,
    vent_discharge_coefficient: float | None,
    vent_flow_resistance_coefficient: float,
    wind_pressure_coefficient: float,
    co2_capacity_multiplier: float,
    co2_ventilation_loss_multiplier: float,
    co2_local_volume_fraction: float,
    co2_local_exchange_rate_s: float,
    co2_local_injection_capture_fraction: float,
    co2_sensor_global_weight: float,
    dynamic_condensation_enabled: bool,
    cover_condensation_area_fraction: float,
    cover_condensation_air_temperature_weight: float,
    cover_condensation_time_constant_s: float,
    cover_condensation_heat_exchange_base_w_m2_k: float,
    cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s: float,
    dehumidifier_capacity_kg_m2_s: float | None = None,
    fogging_capacity_kg_m2_s: float | None = None,
) -> GreenhouseProject:
    """Single source of truth for applying a GreenLight calibration's DEFINITION-level
    fields to a project: envelope cover-condensation + cover U, ventilation
    area/discharge/resistance/wind, CO2 capacity/loss + local mixing, and (optionally)
    dehumidifier/fogging capacities.

    Both the validated replay path (``analysis.greenlight_validation`` — feeds the
    byte-stable dataset) and project-run (``_apply_profile_to_project``) delegate here so
    the calibrated unit geometry cannot diverge between them. The scalar CONTROL fields
    (``pipe_heat_transfer_multiplier``, ``ventilation_opening_scale``,
    ``co2_injection_duty_factor``, ``envelope_screen_insulation_factor``) are applied
    elsewhere (per-step input schedule / post-build unit parameters), not here.

    ``dehumidifier_capacity_kg_m2_s`` / ``fogging_capacity_kg_m2_s`` are optional: ``None``
    leaves the project's existing humidity capacities untouched (the profile-driven
    project-run path has no such field; the open-loop replay supplies them explicitly).
    """

    if vent_area_multiplier <= 0.0:
        raise ValueError("vent_area_multiplier must be positive")
    if vent_flow_resistance_coefficient < 0.0:
        raise ValueError("vent_flow_resistance_coefficient must be non-negative")
    if co2_capacity_multiplier < 0.0:
        raise ValueError("co2_capacity_multiplier must be non-negative")
    if co2_ventilation_loss_multiplier < 0.0:
        raise ValueError("co2_ventilation_loss_multiplier must be non-negative")
    if dehumidifier_capacity_kg_m2_s is not None and dehumidifier_capacity_kg_m2_s < 0.0:
        raise ValueError("dehumidifier_capacity_kg_m2_s must be non-negative")
    if fogging_capacity_kg_m2_s is not None and fogging_capacity_kg_m2_s < 0.0:
        raise ValueError("fogging_capacity_kg_m2_s must be non-negative")
    co2_mixing = CO2MixingDefinition(
        local_volume_fraction=co2_local_volume_fraction,
        exchange_rate_s=co2_local_exchange_rate_s,
        injection_capture_fraction=co2_local_injection_capture_fraction,
        sensor_global_weight=co2_sensor_global_weight,
    )
    co2_mixing.validate()
    calibrated_envelope = replace(
        project.envelope,
        cover_condensation_enabled=dynamic_condensation_enabled,
        cover_condensation_area_fraction=cover_condensation_area_fraction,
        cover_condensation_air_temperature_weight=cover_condensation_air_temperature_weight,
        cover_condensation_time_constant_s=cover_condensation_time_constant_s,
        cover_condensation_heat_exchange_base_w_m2_k=cover_condensation_heat_exchange_base_w_m2_k,
        cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s=cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s,
    )
    calibrated_envelope.validate()
    ventilation = project.equipment.ventilation
    calibrated_roof_ratio = ventilation.effective_roof_to_floor_area_ratio(
        floor_area_m2=project.geometry.floor_area_m2,
    ) * vent_area_multiplier
    humidity = project.equipment.humidity
    if dehumidifier_capacity_kg_m2_s is not None or fogging_capacity_kg_m2_s is not None:
        humidity = replace(
            humidity,
            dehumidifier_capacity_kg_m2_s=(
                humidity.dehumidifier_capacity_kg_m2_s
                if dehumidifier_capacity_kg_m2_s is None
                else dehumidifier_capacity_kg_m2_s
            ),
            fogging_capacity_kg_m2_s=(
                humidity.fogging_capacity_kg_m2_s
                if fogging_capacity_kg_m2_s is None
                else fogging_capacity_kg_m2_s
            ),
        )
    calibrated_project = replace(
        project,
        envelope=calibrated_envelope,
        equipment=replace(
            project.equipment,
            ventilation=replace(
                ventilation,
                roof_to_floor_area_ratio=calibrated_roof_ratio,
                roof_vent_area_m2=None,
                discharge_coefficient=(
                    ventilation.discharge_coefficient
                    if vent_discharge_coefficient is None
                    else vent_discharge_coefficient
                ),
                flow_resistance_coefficient=vent_flow_resistance_coefficient,
                wind_pressure_coefficient=wind_pressure_coefficient,
            ),
            co2=replace(
                project.equipment.co2,
                capacity_multiplier=co2_capacity_multiplier,
                ventilation_loss_multiplier=co2_ventilation_loss_multiplier,
            ),
            co2_mixing=co2_mixing,
            humidity=humidity,
        ),
    )
    if effective_envelope_u_w_m2_k is None:
        return calibrated_project
    return replace(
        calibrated_project,
        envelope=replace(
            calibrated_envelope,
            cover_u_w_m2_k=effective_envelope_u_w_m2_k,
            boundaries=(),
        ),
    )


def _apply_profile_to_project(
    project: GreenhouseProject, profile: GreenhouseCalibrationProfile
) -> GreenhouseProject:
    """Apply a calibration profile's definition-level fields to the project.

    Mirrors ``analysis.greenlight_validation._project_with_greenlight_calibration``
    so project-run's built unit honours the same calibration the validated replay
    uses: envelope cover-condensation + cover U, ventilation area/discharge/
    resistance, and CO2 capacity/loss/mixing. The scalar CONTROL fields
    (``pipe_heat_transfer_multiplier``, ``ventilation_opening_scale``,
    ``co2_injection_duty_factor``) are applied separately by the input schedule,
    and ``envelope_screen_insulation_factor`` is a unit parameter applied after
    the unit is built — those are intentionally not repeated here.

    Note: ``vent_area_multiplier`` scales the roof-vent ratio, so the exported project
    definition must carry the GEOMETRIC ratio (0.12 for the GreenLight compartments),
    never a calibrated product. It briefly did carry the product, which multiplied a
    second time here: the replay path resolved 0.683 instead of the intended 0.286, and
    ``measured_replay_physical`` could not express its physical vent area at all. This is
    the only multiplicative field in this function; every other one is an idempotent
    ``replace()``, which is why the double application went unnoticed.

    Delegates to :func:`apply_greenlight_calibration_to_project` (the shared source of
    truth). The profile carries no dehumidifier/fogging capacity, so those are left as
    the project defines them.
    """

    return apply_greenlight_calibration_to_project(
        project,
        effective_envelope_u_w_m2_k=profile.effective_envelope_u_w_m2_k,
        vent_area_multiplier=profile.vent_area_multiplier,
        vent_discharge_coefficient=profile.vent_discharge_coefficient,
        vent_flow_resistance_coefficient=profile.vent_flow_resistance_coefficient,
        wind_pressure_coefficient=profile.wind_pressure_coefficient,
        co2_capacity_multiplier=profile.co2_capacity_multiplier,
        co2_ventilation_loss_multiplier=profile.co2_ventilation_loss_multiplier,
        co2_local_volume_fraction=profile.co2_local_volume_fraction,
        co2_local_exchange_rate_s=profile.co2_local_exchange_rate_s,
        co2_local_injection_capture_fraction=profile.co2_local_injection_capture_fraction,
        co2_sensor_global_weight=profile.co2_sensor_global_weight,
        dynamic_condensation_enabled=profile.dynamic_condensation_enabled,
        cover_condensation_area_fraction=profile.cover_condensation_area_fraction,
        cover_condensation_air_temperature_weight=profile.cover_condensation_air_temperature_weight,
        cover_condensation_time_constant_s=profile.cover_condensation_time_constant_s,
        cover_condensation_heat_exchange_base_w_m2_k=profile.cover_condensation_heat_exchange_base_w_m2_k,
        cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s=profile.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s,
    )


def _pipe_heating_proxy_w_m2(
    record: CalibrationClimateRecord,
    state: GreenhouseUnitState,
    *,
    floor_area_m2: float,
    multiplier: float,
) -> float | None:
    if record.pipe_grow_temperature_c is None and record.pipe_low_temperature_c is None:
        return None
    from greenflux.equipment.heating import PipeHeatingNetwork

    heat_flux = 0.0
    if record.pipe_low_temperature_c is not None:
        heat_flux += PipeHeatingNetwork.greenlight_pipe_rail(
            floor_area_m2=floor_area_m2,
            heat_transfer_multiplier=multiplier,
        ).heat_output(
            pipe_temperature_k=celsius_to_kelvin(record.pipe_low_temperature_c),
            air_temperature_k=state.air_temperature_k,
        ).heat_flux_w_m2
    if record.pipe_grow_temperature_c is not None:
        heat_flux += PipeHeatingNetwork.greenlight_grow_pipe(
            floor_area_m2=floor_area_m2,
            heat_transfer_multiplier=multiplier,
        ).heat_output(
            pipe_temperature_k=celsius_to_kelvin(record.pipe_grow_temperature_c),
            air_temperature_k=state.air_temperature_k,
        ).heat_flux_w_m2
    return max(0.0, heat_flux)


def _co2_signal(value: float | None) -> float | None:
    if value is None:
        return None
    if value == 2.0:
        return 0.0
    return _fraction(value)


def _mean_defined(*values: float | None) -> float | None:
    defined = tuple(value for value in values if value is not None)
    return mean(defined) if defined else None


def _max_defined(*values: float | None) -> float | None:
    defined = tuple(value for value in values if value is not None)
    return max(defined) if defined else None


def _fraction(value: float) -> float:
    return max(0.0, min(1.0, value))


__all__ = [
    "GreenhouseUnitWeatherControls",
    "ProjectModelBundle",
    "CalibrationControlDataset",
    "build_greenhouse_unit",
    "build_project_model_bundle",
    "greenhouse_unit_weather_input_schedule",
    "initial_greenhouse_unit_state",
    "resolve_project_control_dataset",
    "resolve_project_weather",
    "simulate_project_greenhouse_unit",
]
