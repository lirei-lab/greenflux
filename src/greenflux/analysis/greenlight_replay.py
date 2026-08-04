"""Measured-replay simulation of a GreenLight installation.

Drives GreenhouseUnit from measured climate records and measured actuator positions, producing
the sample stream every validation and calibration result is built from. Extracted from
greenlight_validation.py; see greenlight_types for the result shapes.
"""

from __future__ import annotations

from dataclasses import replace
from math import radians
from statistics import mean

from greenflux.analysis.greenlight_metrics import _metrics
from greenflux.analysis.greenlight_types import (
    GreenLightCalibrationParameters,
    GreenLightHumidityControlCommand,
    GreenLightIVPDriftCheck,
    GreenLightSimulationSample,
    GreenLightValidationResult,
    _defined,
    _fraction,
    _humidity_controls_by_time,
    _required,
)
from greenflux.constants import (
    STANDARD_OUTDOOR_CO2_PPM,
    co2_mg_m3_to_ppm,
    co2_ppm_to_mg_m3,
    celsius_to_kelvin,
    kelvin_to_celsius,
)
from greenflux.equations.psychrometrics import (
    relative_humidity_from_vapour_pressure,
    water_vapour_pressure,
)
from greenflux.equipment.co2 import CO2DosingMemory
from greenflux.equipment.heating import PipeHeatingNetwork
from greenflux.equipment.sizing import capacity_per_floor_area
from greenflux.flows.mass_transfer import cover_condensation_vapour_sink_kg_m2_s
from greenflux.io.calibration_data import CalibrationClimateRecord
from greenflux.projects.builder import (
    apply_greenlight_calibration_to_project,
    build_greenhouse_unit,
    initial_greenhouse_unit_state,
)
from greenflux.projects.schema import (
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
from greenflux.simulators.scipy import ScipyIVPOptions
from greenflux.systems.greenhouse_unit import GreenhouseUnitFluxes, GreenhouseUnitInputs, GreenhouseUnitState
from greenflux.systems.greenhouse_unit_ode import simulate_greenhouse_unit_ivp


GREENLIGHT_FLOOR_AREA_M2 = 144.0
GREENLIGHT_CO2_TANK_CAPACITY_MG_S = 720.0
GREENLIGHT_CO2_CAPACITY_MG_M2_S = capacity_per_floor_area(
    GREENLIGHT_CO2_TANK_CAPACITY_MG_S,
    GREENLIGHT_FLOOR_AREA_M2,
)


def build_greenlight_project(installation: str = "HPS") -> GreenhouseProject:
    installation_key = installation.upper()
    if installation_key == "HPS":
        lighting = LightingDefinition(
            fixture_type="hps",
            installed_power_w_m2=110.0,
            par_efficiency_umol_j=1.8,
            heat_fraction=0.70,
        )
    elif installation_key == "LED":
        lighting = LightingDefinition(
            fixture_type="led",
            installed_power_w_m2=116.0,
            par_efficiency_umol_j=1.6,
            heat_fraction=0.45,
        )
    else:
        raise ValueError("installation must be HPS or LED")

    return GreenhouseProject(
        project_id=f"greenlight_{installation_key.lower()}_bleiswijk",
        name=f"GreenLight {installation_key} Bleiswijk compartment",
        site=SiteDefinition(
            name="WUR Bleiswijk",
            latitude_deg=52.03,
            longitude_deg=4.53,
            timezone="Europe/Amsterdam",
            weather_source="greenlight_led_hps",
        ),
        geometry=GreenhouseGeometryDefinition(
            floor_area_m2=GREENLIGHT_FLOOR_AREA_M2,
            gutter_height_m=5.7,
            roof_height_m=6.7,
            zone_count=1,
            cover_slope_rad=radians(23.0),
            span_count=2,
        ),
        equipment=EquipmentDefinition(
            lighting=lighting,
            screens=(
                ScreenDefinition(name="thermal_screen", screen_type="thermal"),
                ScreenDefinition(name="blackout_screen", screen_type="blackout"),
            ),
            ventilation=VentilationDefinition(roof_to_floor_area_ratio=0.12),
            co2=CO2SourceDefinition(source_type="tank", capacity_mg_m2_s=GREENLIGHT_CO2_CAPACITY_MG_M2_S, purity=1.0),
        ),
        crop=CropDefinition(crop_type="tomato", cultivar="Sunstream"),
        simulations=(
            SimulationCaseDefinition(
                name="measured_open_loop",
                stop_s=86400.0,
                dt_s=300.0,
                model="greenhouse_unit",
                forcing_source=f"greenlight:{installation_key}",
            ),
        ),
        metadata={
            "source": "GreenLight LED/HPS 2009-2010 dataset",
            "trial": "Bleiswijk tomato Sunstream",
        },
    )


def _project_with_greenlight_calibration(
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
    dehumidifier_capacity_kg_m2_s: float,
    fogging_capacity_kg_m2_s: float,
) -> GreenhouseProject:
    # Delegates to the shared source of truth in projects.builder so the replay and
    # project-run calibration transforms cannot diverge. Byte-identical to the former
    # inline implementation.
    return apply_greenlight_calibration_to_project(
        project,
        effective_envelope_u_w_m2_k=effective_envelope_u_w_m2_k,
        vent_area_multiplier=vent_area_multiplier,
        vent_discharge_coefficient=vent_discharge_coefficient,
        vent_flow_resistance_coefficient=vent_flow_resistance_coefficient,
        wind_pressure_coefficient=wind_pressure_coefficient,
        co2_capacity_multiplier=co2_capacity_multiplier,
        co2_ventilation_loss_multiplier=co2_ventilation_loss_multiplier,
        co2_local_volume_fraction=co2_local_volume_fraction,
        co2_local_exchange_rate_s=co2_local_exchange_rate_s,
        co2_local_injection_capture_fraction=co2_local_injection_capture_fraction,
        co2_sensor_global_weight=co2_sensor_global_weight,
        dynamic_condensation_enabled=dynamic_condensation_enabled,
        cover_condensation_area_fraction=cover_condensation_area_fraction,
        cover_condensation_air_temperature_weight=cover_condensation_air_temperature_weight,
        cover_condensation_time_constant_s=cover_condensation_time_constant_s,
        cover_condensation_heat_exchange_base_w_m2_k=cover_condensation_heat_exchange_base_w_m2_k,
        cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s=cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s,
        dehumidifier_capacity_kg_m2_s=dehumidifier_capacity_kg_m2_s,
        fogging_capacity_kg_m2_s=fogging_capacity_kg_m2_s,
    )


def _co2_setpoint_dose_mg_m2_s(
    *,
    gain_mg_m2_s_per_ppm: float,
    setpoint_co2_ppm: float,
    current_co2_mg_m3: float,
    capacity_mg_m2_s: float | None,
) -> float:
    """Controller-output floor on the CO2 injection INPUT (not a state-derivative clip).

    Single source of truth for the setpoint-tracking dose law shared by the explicit
    replay substep loop and the IVP input-schedule closure: a proportional dose toward
    the measured CO2 setpoint, floored at zero (never demand removal) and optionally
    clamped to the equipment capacity.
    """
    dose = gain_mg_m2_s_per_ppm * (setpoint_co2_ppm - co2_mg_m3_to_ppm(current_co2_mg_m3))
    dose = max(0.0, dose)
    if capacity_mg_m2_s is not None:
        dose = min(dose, capacity_mg_m2_s)
    return dose


def simulate_greenlight_open_loop(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str = "HPS",
    project: GreenhouseProject | None = None,
    pipe_heat_transfer_multiplier: float = 1.0,
    effective_envelope_u_w_m2_k: float | None = None,
    ventilation_opening_scale: float = 1.0,
    vent_area_multiplier: float = 1.0,
    vent_discharge_coefficient: float | None = None,
    vent_flow_resistance_coefficient: float = 0.0,
    wind_pressure_coefficient: float = 0.09,
    co2_capacity_multiplier: float = 1.0,
    co2_ventilation_loss_multiplier: float = 1.0,
    co2_injection_timing_blend: float = 0.0,
    co2_pulse_gain: float = 0.0,
    co2_pulse_time_constant_s: float = 300.0,
    co2_local_volume_fraction: float = 1.0,
    co2_local_exchange_rate_s: float = 0.0,
    co2_local_injection_capture_fraction: float = 0.0,
    co2_sensor_global_weight: float = 1.0,
    dynamic_condensation_enabled: bool = False,
    cover_condensation_area_fraction: float = 1.0,
    cover_condensation_air_temperature_weight: float = 0.35,
    cover_condensation_time_constant_s: float = 1800.0,
    cover_condensation_heat_exchange_base_w_m2_k: float = 2.8,
    cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s: float = 1.2,
    co2_injection_duty_factor: float = 1.0,
    condensation_multiplier: float = 1.0,
    humidity_control_schedule: tuple[GreenLightHumidityControlCommand, ...] = (),
    dehumidifier_capacity_kg_m2_s: float = 0.0,
    fogging_capacity_kg_m2_s: float = 0.0,
    integration_substeps: int = 4,
    co2_injection_override_mg_m2_s: tuple[float, ...] | None = None,
    co2_setpoint_gain_mg_m2_s_per_ppm: float = 0.0,
    co2_setpoint_capacity_mg_m2_s: float | None = None,
    envelope_screen_insulation_factor: float = 0.0,
    ivp_options: ScipyIVPOptions | None = None,
) -> GreenLightValidationResult:
    if len(records) < 2:
        raise ValueError("at least two records are required")
    if integration_substeps < 1:
        raise ValueError("integration_substeps must be >= 1")
    if co2_setpoint_gain_mg_m2_s_per_ppm < 0.0:
        raise ValueError("co2_setpoint_gain_mg_m2_s_per_ppm must be non-negative")
    if not 0.0 <= envelope_screen_insulation_factor <= 1.0:
        raise ValueError("envelope_screen_insulation_factor must be in [0, 1]")
    project = project or build_greenlight_project(installation)
    project = _project_with_greenlight_calibration(
        project,
        effective_envelope_u_w_m2_k=effective_envelope_u_w_m2_k,
        vent_area_multiplier=vent_area_multiplier,
        vent_discharge_coefficient=vent_discharge_coefficient,
        vent_flow_resistance_coefficient=vent_flow_resistance_coefficient,
        wind_pressure_coefficient=wind_pressure_coefficient,
        co2_capacity_multiplier=co2_capacity_multiplier,
        co2_ventilation_loss_multiplier=co2_ventilation_loss_multiplier,
        co2_local_volume_fraction=co2_local_volume_fraction,
        co2_local_exchange_rate_s=co2_local_exchange_rate_s,
        co2_local_injection_capture_fraction=co2_local_injection_capture_fraction,
        co2_sensor_global_weight=co2_sensor_global_weight,
        dynamic_condensation_enabled=dynamic_condensation_enabled,
        cover_condensation_area_fraction=cover_condensation_area_fraction,
        cover_condensation_air_temperature_weight=cover_condensation_air_temperature_weight,
        cover_condensation_time_constant_s=cover_condensation_time_constant_s,
        cover_condensation_heat_exchange_base_w_m2_k=cover_condensation_heat_exchange_base_w_m2_k,
        cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s=cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s,
        dehumidifier_capacity_kg_m2_s=dehumidifier_capacity_kg_m2_s,
        fogging_capacity_kg_m2_s=fogging_capacity_kg_m2_s,
    )
    unit = build_greenhouse_unit(project)
    # Screen-dependent envelope loss (mechanism #3). Injected after the unit is
    # built so factor 0.0 leaves the unit byte-identical; step() reads
    # self.parameters afresh each step and no __init__ precompute depends on the
    # envelope loss, so reassigning parameters here is correct.
    if envelope_screen_insulation_factor:
        unit.parameters = replace(
            unit.parameters, envelope_screen_insulation_factor=envelope_screen_insulation_factor
        )
    state = initial_greenhouse_unit_state(
        project,
        air_temperature_c=_required(records[0].indoor_temperature_c, "indoor temperature"),
        relative_humidity_percent=_required(records[0].indoor_relative_humidity_percent, "indoor RH"),
        co2_ppm=_required(records[0].indoor_co2_ppm, "indoor CO2"),
    )

    samples: list[GreenLightSimulationSample] = []
    co2_memory = CO2DosingMemory(pulse_gain=co2_pulse_gain, time_constant_s=co2_pulse_time_constant_s)
    co2_memory_control = 0.0
    # WR-04: commands are keyed by exact float ``time_s`` and looked up below via
    # ``humidity_controls_by_time.get(next_record.time_s)``. This relies on a command's
    # ``time_s`` matching a record's ``time_s`` bit-for-bit; a non-matching float or a
    # duplicate record timestamp silently yields no command for that step. It is safe in
    # this codebase because schedule commands are deduped/validated (``_humidity_controls_by_time``
    # raises on duplicate ``time_s``) and replay record timestamps are unique per period.
    # Keying is left on exact time deliberately: switching to a step-index/tolerance match
    # would change which command applies on edge cases and perturb committed validation
    # numbers.
    humidity_controls_by_time = _humidity_controls_by_time(humidity_control_schedule)
    # Setpoint-tracking CO2 dosing (default off): the dataset only carries a
    # coarse binary dosing status, not the dosing flux, so binary replay produces
    # a structurally inverted CO2 (it is governed by photosynthesis + a 400 ppm
    # ventilation sink and falls when the sun is up, opposite to the controlled
    # greenhouse). When a gain is supplied, dose toward the measured CO2 setpoint
    # instead, bounded by the equipment capacity. CO2 is then a controlled-tracking
    # state, not a blind prediction.
    setpoint_dose_cap_mg_m2_s = co2_setpoint_capacity_mg_m2_s
    if co2_setpoint_gain_mg_m2_s_per_ppm > 0.0 and setpoint_dose_cap_mg_m2_s is None:
        setpoint_dose_cap_mg_m2_s = project.equipment_inventory().co2_source.dose(1.0).co2_flow_mg_m2_s
    # Per-interval IVP accumulators (stay zero/empty on the explicit path).
    ivp_solve_statuses: list[int] = []
    ivp_vapour_clips = 0
    ivp_co2_clips = 0
    ivp_local_co2_clips = 0
    ivp_moisture_buffer_clips = 0
    # Explicit-path supersaturation diagnostic (stays 0 on the IVP path, which absorbs
    # supersaturation through the smooth saturation-relaxation sink rather than a hard
    # clip). This sums the per-step ``vapour_pressure_supersaturation_clipping_pa`` flux
    # the explicit fixed-step path had to remove — a reported *_clipping_* diagnostic
    # (NOT a new clamp), exposed so the CAL-03 audit can read the explicit arm's
    # condensation-ringing magnitude symmetrically against the IVP arm.
    explicit_supersaturation_clip_total_pa = 0.0
    for index, record in enumerate(records[:-1]):
        next_record = records[index + 1]
        dt_s = next_record.time_s - record.time_s
        if dt_s <= 0.0:
            continue
        co2_base_signal = _co2_replay_signal(
            record,
            next_record,
            co2_injection_timing_blend=co2_injection_timing_blend,
        )
        co2_memory_output = co2_memory.step(
            control=co2_base_signal,
            memory_control=co2_memory_control,
            dt_s=dt_s,
        )
        co2_memory_control = co2_memory_output.memory_control
        # Sub-step the interval so the stiff, state-dependent condensation and
        # pipe-heating terms re-evaluate against the evolving state instead of
        # being held at the start-of-interval value for the full 300 s. The
        # forcing (weather, actuator positions, CO2 dosing rate) is constant over
        # the record interval, so inputs are recomputed per sub-step but the only
        # things that move are the state-driven flows. With integration_substeps=1
        # this is identical to a single dt_s Euler step.
        # Per-interval forcing is piecewise-constant; only state-driven flows move.
        # The dose is computed from the LIVE state the integrator passes in, so the
        # CO2 setpoint controller is continuous and open-loop to the derivative —
        # set in the input schedule, never inside _greenhouse_unit_derivative_context
        # (WIRE-02, D-01). Both the explicit substep loop and the IVP closure build
        # inputs identically through this one function.
        def _interval_inputs(time_s: float, current_state: GreenhouseUnitState) -> GreenhouseUnitInputs:
            inputs = _inputs_from_record(
                project,
                record,
                current_state,
                pipe_heat_transfer_multiplier=pipe_heat_transfer_multiplier,
                ventilation_opening_scale=ventilation_opening_scale,
                co2_injection_duty_factor=co2_injection_duty_factor,
                co2_effective_signal=co2_memory_output.effective_control,
                condensation_multiplier=condensation_multiplier,
                humidity_control=humidity_controls_by_time.get(next_record.time_s),
            )
            # Experimental CO2 dosing-forcing overrides (diagnostic for the
            # measured-CO2 inversion). #2: replay a reconstructed injection flux;
            # #3: dose toward the measured CO2 setpoint with a proportional
            # controller, re-evaluated against the live state via the shared helper.
            if co2_injection_override_mg_m2_s is not None:
                inputs = replace(inputs, co2_injection_mg_m2_s=max(0.0, co2_injection_override_mg_m2_s[index]))
            elif co2_setpoint_gain_mg_m2_s_per_ppm > 0.0 and next_record.indoor_co2_ppm is not None:
                dose = _co2_setpoint_dose_mg_m2_s(
                    gain_mg_m2_s_per_ppm=co2_setpoint_gain_mg_m2_s_per_ppm,
                    setpoint_co2_ppm=next_record.indoor_co2_ppm,
                    current_co2_mg_m3=current_state.co2_mg_m3,
                    capacity_mg_m2_s=setpoint_dose_cap_mg_m2_s,
                )
                inputs = replace(inputs, co2_injection_mg_m2_s=dose)
            return inputs

        if ivp_options is not None:
            # WIRE-01 / D-02: one solve_ivp call per record interval, forcing held
            # constant per interval, full nine-state derivative. max_step_s = dt_s
            # keeps the step controller honest within the interval. Sample at the
            # interval end so the cadence (one sample per record) matches the
            # explicit path and the metrics format is identical (SC-1).
            prev_state = state
            ivp = simulate_greenhouse_unit_ivp(
                unit,
                initial_state=state,
                input_schedule=_interval_inputs,
                start_s=record.time_s,
                stop_s=next_record.time_s,
                t_eval_s=(next_record.time_s,),
                options=replace(ivp_options, max_step_s=dt_s),
            )
            state = ivp.final_state
            ivp_solve_statuses.append(ivp.ivp_result.status)
            ivp_vapour_clips += ivp.vapour_pressure_clipping_event_count
            ivp_co2_clips += ivp.co2_clipping_event_count
            ivp_local_co2_clips += ivp.local_co2_clipping_event_count
            ivp_moisture_buffer_clips += ivp.moisture_buffer_clipping_event_count
            # Recompute interval fluxes via one diagnostic unit.step (builder.py
            # pattern) so _sample_from_state is called unchanged (SC-1).
            inputs = _interval_inputs(record.time_s, prev_state)
            step = unit.step(prev_state, inputs, dt_s=dt_s, time_s=record.time_s)
        else:
            # Explicit fixed-step path (the deterministic dataset generator —
            # byte-for-byte unchanged, Pitfall 6). Sub-step the interval so the
            # stiff, state-dependent condensation and pipe-heating terms re-evaluate
            # against the evolving state. With integration_substeps=1 this is a
            # single dt_s Euler step.
            sub_dt_s = dt_s / integration_substeps
            inputs = None
            step = None
            for sub_index in range(integration_substeps):
                inputs = _interval_inputs(record.time_s + sub_index * sub_dt_s, state)
                step = unit.step(state, inputs, dt_s=sub_dt_s, time_s=record.time_s + sub_index * sub_dt_s)
                state = step.state
                explicit_supersaturation_clip_total_pa += step.fluxes.vapour_pressure_supersaturation_clipping_pa
        samples.append(
            _sample_from_state(
                next_record,
                state,
                inputs,
                step.fluxes,
                crop_lai=unit.crop_model.lai(state.crop),
            )
        )

    metrics = _metrics(samples)
    return GreenLightValidationResult(
        project=project,
        installation=installation.upper(),
        pipe_heat_transfer_multiplier=pipe_heat_transfer_multiplier,
        effective_envelope_u_w_m2_k=project.envelope.effective_cover_u_w_m2_k(floor_area_m2=project.geometry.floor_area_m2),
        ventilation_opening_scale=ventilation_opening_scale,
        vent_area_multiplier=vent_area_multiplier,
        vent_discharge_coefficient=project.equipment.ventilation.discharge_coefficient,
        vent_flow_resistance_coefficient=project.equipment.ventilation.flow_resistance_coefficient,
        co2_capacity_multiplier=project.equipment.co2.capacity_multiplier,
        co2_ventilation_loss_multiplier=project.equipment.co2.ventilation_loss_multiplier,
        co2_injection_timing_blend=co2_injection_timing_blend,
        co2_pulse_gain=co2_pulse_gain,
        co2_pulse_time_constant_s=co2_pulse_time_constant_s,
        co2_local_volume_fraction=project.equipment.co2_mixing.local_volume_fraction,
        co2_local_exchange_rate_s=project.equipment.co2_mixing.exchange_rate_s,
        co2_local_injection_capture_fraction=project.equipment.co2_mixing.injection_capture_fraction,
        co2_sensor_global_weight=project.equipment.co2_mixing.sensor_global_weight,
        dynamic_condensation_enabled=project.envelope.cover_condensation_enabled,
        cover_condensation_area_fraction=project.envelope.cover_condensation_area_fraction,
        cover_condensation_air_temperature_weight=project.envelope.cover_condensation_air_temperature_weight,
        cover_condensation_time_constant_s=project.envelope.cover_condensation_time_constant_s,
        cover_condensation_heat_exchange_base_w_m2_k=project.envelope.cover_condensation_heat_exchange_base_w_m2_k,
        cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s=project.envelope.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s,
        co2_injection_duty_factor=co2_injection_duty_factor,
        condensation_multiplier=condensation_multiplier,
        samples=tuple(samples),
        metrics=metrics,
        ivp_solve_statuses=tuple(ivp_solve_statuses),
        ivp_vapour_pressure_clipping_event_count=ivp_vapour_clips,
        ivp_co2_clipping_event_count=ivp_co2_clips,
        ivp_local_co2_clipping_event_count=ivp_local_co2_clips,
        ivp_moisture_buffer_clipping_event_count=ivp_moisture_buffer_clips,
        explicit_vapour_pressure_supersaturation_clipping_total_pa=explicit_supersaturation_clip_total_pa,
    )


#: CAL-02 documented drift threshold: the IVP arm's OOS mean RMSE must stay within
#: 115% of the explicit arm's OOS mean RMSE (per Phase 5 success criterion 1).
IVP_DRIFT_RMSE_REL_TOL = 1.15

_DRIFT_VARIABLES = ("air_temperature_c", "relative_humidity_percent", "vapour_pressure_pa", "co2_ppm")


def _greenlight_open_loop_param_kwargs(
    parameters: GreenLightCalibrationParameters,
) -> dict[str, float | bool]:
    """Map calibration parameters onto simulate_greenlight_open_loop kwargs (names match)."""

    return {field: getattr(parameters, field) for field in GreenLightCalibrationParameters.__dataclass_fields__}


def _greenlight_oos_mean_rmse(
    oos_periods: tuple[tuple[CalibrationClimateRecord, ...], ...],
    parameters: GreenLightCalibrationParameters,
    *,
    installation: str,
    project: GreenhouseProject | None,
    ivp_options: ScipyIVPOptions | None,
) -> dict[str, float]:
    """Mean reported RMSE per variable over the OOS periods for a single arm."""

    series: dict[str, list[float]] = {name: [] for name in _DRIFT_VARIABLES}
    for period in oos_periods:
        result = simulate_greenlight_open_loop(
            period,
            installation=installation,
            project=project,
            ivp_options=ivp_options,
            **_greenlight_open_loop_param_kwargs(parameters),
        )
        for name in _DRIFT_VARIABLES:
            if name in result.metrics:
                series[name].append(result.metrics[name].rmse)
    return {name: mean(values) for name, values in series.items() if values}


def greenlight_ivp_drift_check(
    records: tuple[CalibrationClimateRecord, ...],
    parameters: GreenLightCalibrationParameters,
    *,
    installation: str,
    ivp_options: ScipyIVPOptions | None,
    period_days: float = 1.0,
    stride_days: float = 8.0,
    max_periods: int = 14,
    project: GreenhouseProject | None = None,
) -> GreenLightIVPDriftCheck:
    """Compare explicit vs IVP OOS mean RMSE and gate the 115% drift threshold (CAL-02).

    ``period[0]`` is treated as in-sample and ``period[1:]`` as out-of-sample (the
    ``audit_calibration_out_of_sample`` precedent). Two replay passes run over the same
    OOS split: one explicit (``ivp_options=None``) and one with the passed ``ivp_options``.
    The comparator only reads reported ``result.metrics[var].rmse`` values — no clipping
    guards are introduced here.
    """

    from greenflux.analysis.greenlight_period_windows import split_greenlight_records_into_periods

    periods = split_greenlight_records_into_periods(
        records,
        period_days=period_days,
        stride_days=stride_days,
        max_periods=max_periods,
    )
    oos_periods = periods[1:]
    explicit_oos_rmse = _greenlight_oos_mean_rmse(
        oos_periods, parameters, installation=installation, project=project, ivp_options=None
    )
    ivp_oos_rmse = _greenlight_oos_mean_rmse(
        oos_periods, parameters, installation=installation, project=project, ivp_options=ivp_options
    )
    ratio = {
        name: (ivp_oos_rmse[name] / explicit_oos_rmse[name]) if explicit_oos_rmse[name] > 0.0 else 0.0
        for name in explicit_oos_rmse
        if name in ivp_oos_rmse
    }
    within_115pct = all(
        ivp_oos_rmse[name] <= IVP_DRIFT_RMSE_REL_TOL * explicit_oos_rmse[name]
        for name in explicit_oos_rmse
        if name in ivp_oos_rmse
    )
    return GreenLightIVPDriftCheck(
        explicit_oos_rmse=explicit_oos_rmse,
        ivp_oos_rmse=ivp_oos_rmse,
        ratio=ratio,
        within_115pct=within_115pct,
    )


def _inputs_from_record(
    project: GreenhouseProject,
    record: CalibrationClimateRecord,
    state: GreenhouseUnitState,
    *,
    pipe_heat_transfer_multiplier: float,
    ventilation_opening_scale: float,
    co2_injection_duty_factor: float,
    co2_effective_signal: float,
    condensation_multiplier: float,
    humidity_control: GreenLightHumidityControlCommand | None = None,
) -> GreenhouseUnitInputs:
    if co2_effective_signal < 0.0:
        raise ValueError("co2_effective_signal must be non-negative")
    inventory = project.equipment_inventory()
    roof_opening = _fraction(ventilation_opening_scale * mean(_defined(record.vent_lee_percent, record.vent_wind_percent)) / 100.0)
    screen_closure = _fraction(max(_defined(record.energy_screen_percent, record.blackout_screen_percent), default=0.0) / 100.0)
    lighting_fraction = _fraction((_required(record.lighting_percent, "lighting percent")) / 100.0)
    heating_power = _greenlight_pipe_heating_w_m2(
        record,
        floor_area_m2=project.geometry.floor_area_m2,
        air_temperature_k=state.air_temperature_k,
        pipe_heat_transfer_multiplier=pipe_heat_transfer_multiplier,
    )
    co2_injection = co2_injection_duty_factor * inventory.co2_source.dose(1.0).co2_flow_mg_m2_s * co2_effective_signal
    vapour_condensation = _cover_condensation_kg_m2_s(
        project,
        record,
        state,
        multiplier=condensation_multiplier,
    )
    return GreenhouseUnitInputs(
        outside_temperature_k=celsius_to_kelvin(_required(record.outside_temperature_c, "outside temperature")),
        outside_relative_humidity_percent=_required(record.outside_relative_humidity_percent, "outside RH"),
        outside_co2_mg_m3=co2_ppm_to_mg_m3(STANDARD_OUTDOOR_CO2_PPM),
        wind_speed_m_s=max(0.0, record.wind_speed_m_s or 0.0),
        global_radiation_w_m2=max(0.0, record.global_radiation_w_m2 or 0.0),
        roof_opening=roof_opening,
        screen_closure=screen_closure,
        heating_power_w_m2=heating_power,
        lighting_power_w_m2=project.equipment.lighting.installed_power_w_m2 * lighting_fraction,
        co2_injection_mg_m2_s=co2_injection,
        vapour_sink_kg_m2_s=vapour_condensation,
        cover_condensation_exposure_fraction=1.0 - screen_closure * project.envelope.screen_heat_loss_reduction,
        dehumidifier_control=humidity_control.dehumidifier_control if humidity_control is not None else 0.0,
        fogging_control=humidity_control.fogging_control if humidity_control is not None else 0.0,
    )


def _co2_replay_signal(
    record: CalibrationClimateRecord,
    next_record: CalibrationClimateRecord,
    *,
    co2_injection_timing_blend: float,
) -> float:
    if not 0.0 <= co2_injection_timing_blend <= 1.0:
        raise ValueError("co2_injection_timing_blend must be in [0, 1]")
    current_signal = 1.0 if record.co2_injection == 1.0 else 0.0
    next_signal = 1.0 if next_record.co2_injection == 1.0 else 0.0
    return (1.0 - co2_injection_timing_blend) * current_signal + co2_injection_timing_blend * next_signal


def _cover_condensation_kg_m2_s(
    project: GreenhouseProject,
    record: CalibrationClimateRecord,
    state: GreenhouseUnitState,
    *,
    multiplier: float,
) -> float:
    if multiplier <= 0.0:
        return 0.0
    return cover_condensation_vapour_sink_kg_m2_s(
        floor_area_m2=project.geometry.floor_area_m2,
        air_temperature_k=state.air_temperature_k,
        vapour_pressure_air_pa=state.vapour_pressure_pa,
        outside_temperature_c=_required(record.outside_temperature_c, "outside temperature"),
        wind_speed_m_s=record.wind_speed_m_s or 0.0,
        multiplier=multiplier,
    )


def _greenlight_pipe_heating_w_m2(
    record: CalibrationClimateRecord,
    *,
    floor_area_m2: float,
    air_temperature_k: float,
    pipe_heat_transfer_multiplier: float,
) -> float:
    heat_flux = 0.0
    if record.pipe_low_temperature_c is not None:
        rail = PipeHeatingNetwork.greenlight_pipe_rail(
            floor_area_m2=floor_area_m2,
            heat_transfer_multiplier=pipe_heat_transfer_multiplier,
        )
        heat_flux += rail.heat_output(
            pipe_temperature_k=celsius_to_kelvin(record.pipe_low_temperature_c),
            air_temperature_k=air_temperature_k,
        ).heat_flux_w_m2
    if record.pipe_grow_temperature_c is not None:
        grow = PipeHeatingNetwork.greenlight_grow_pipe(
            floor_area_m2=floor_area_m2,
            heat_transfer_multiplier=pipe_heat_transfer_multiplier,
        )
        heat_flux += grow.heat_output(
            pipe_temperature_k=celsius_to_kelvin(record.pipe_grow_temperature_c),
            air_temperature_k=air_temperature_k,
        ).heat_flux_w_m2
    return max(0.0, heat_flux)


def _sample_from_state(
    record: CalibrationClimateRecord,
    state: GreenhouseUnitState,
    inputs: GreenhouseUnitInputs,
    fluxes: GreenhouseUnitFluxes,
    *,
    crop_lai: float,
) -> GreenLightSimulationSample:
    simulated_temperature_c = kelvin_to_celsius(state.air_temperature_k)
    simulated_rh_percent = 100.0 * relative_humidity_from_vapour_pressure(simulated_temperature_c, state.vapour_pressure_pa)
    measured_temperature_c = _required(record.indoor_temperature_c, "indoor temperature")
    measured_rh_percent = _required(record.indoor_relative_humidity_percent, "indoor RH")
    measured_vapour_pressure_pa = water_vapour_pressure(measured_temperature_c, measured_rh_percent)
    return GreenLightSimulationSample(
        time_s=record.time_s,
        measured_air_temperature_c=measured_temperature_c,
        simulated_air_temperature_c=simulated_temperature_c,
        measured_relative_humidity_percent=measured_rh_percent,
        simulated_relative_humidity_percent=simulated_rh_percent,
        measured_vapour_pressure_pa=measured_vapour_pressure_pa,
        simulated_vapour_pressure_pa=state.vapour_pressure_pa,
        measured_co2_ppm=_required(record.indoor_co2_ppm, "indoor CO2"),
        simulated_co2_ppm=co2_mg_m3_to_ppm(fluxes.sensor_co2_mg_m3),
        roof_opening=inputs.roof_opening,
        screen_closure=inputs.screen_closure,
        lighting_power_w_m2=inputs.lighting_power_w_m2,
        heating_power_w_m2=inputs.heating_power_w_m2,
        measured_co2_injection_signal=1.0 if record.co2_injection == 1.0 else 0.0,
        co2_injection_mg_m2_s=inputs.co2_injection_mg_m2_s,
        vapour_condensation_kg_m2_s=(
            inputs.vapour_sink_kg_m2_s
            + fluxes.dehumidifier_vapour_removed_kg_m2_s
            + fluxes.cover_condensation_kg_m2_s
            + fluxes.screen_condensation_kg_m2_s
            + fluxes.floor_condensation_kg_m2_s
        ),
        simulated_global_co2_ppm=co2_mg_m3_to_ppm(state.co2_mg_m3),
        crop_lai=crop_lai,
        crop_buffer_g_m2=state.crop.buffer_mg_m2 / 1000.0,
        crop_leaf_g_m2=state.crop.leaf_mg_m2 / 1000.0,
        crop_stem_g_m2=state.crop.stem_mg_m2 / 1000.0,
        crop_fruit_g_m2=float(state.crop.fruit.fruit_biomass_mg_m2.sum()) / 1000.0,
        crop_harvested_g_m2=state.crop.harvested_mg_m2 / 1000.0,
        crop_transpiration_kg_m2_s=fluxes.crop_transpiration_kg_m2_s,
        crop_co2_exchange_mg_m2_s=fluxes.crop_co2_exchange_mg_m2_s,
        dehumidifier_control=inputs.dehumidifier_control,
        fogging_control=inputs.fogging_control,
        dehumidifier_vapour_removed_kg_m2_s=fluxes.dehumidifier_vapour_removed_kg_m2_s,
        fogging_vapour_added_kg_m2_s=fluxes.fogging_vapour_added_kg_m2_s,
    )


def _record_has_replay_fields(record: CalibrationClimateRecord) -> bool:
    return (
        record.outside_temperature_c is not None
        and record.outside_relative_humidity_percent is not None
        and record.indoor_temperature_c is not None
        and record.indoor_relative_humidity_percent is not None
        and record.indoor_co2_ppm is not None
        and record.lighting_percent is not None
    )
