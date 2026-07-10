"""Vector ODE helpers for greenhouse-unit climate states."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from greenflux.constants import co2_mg_m3_to_ppm, kelvin_to_celsius
from greenflux.crop.fruit_development import FruitDevelopmentRates, FruitDevelopmentState
from greenflux.crop.state import TomatoCropRates, TomatoStagedCropState
from greenflux.equipment.co2 import CO2LocalMixing
from greenflux.equipment.humidity import CondensationSurface
from greenflux.flows.canopy_transpiration import canopy_transpiration
from greenflux.flows.heat_and_vapour import ventilation_heat_and_vapour
from greenflux.flows.mass_transfer import co2_ventilation2_flow, vapour_condensation_flow
from greenflux.equations.fluid_heat_transfer import linear_exchange
from greenflux.equations.psychrometrics import (
    saturated_vapour_pressure,
    saturation_relaxation_flux,
    water_vapour_pressure,
)
from greenflux.simulators.scipy import ScipyIVPOptions, ScipyIVPResult, simulate_ivp
from greenflux.systems.greenhouse_unit import (
    GreenhouseUnit,
    GreenhouseUnitInputs,
    GreenhouseUnitState,
    solve_canopy_equilibrium,
)


GREENHOUSE_UNIT_CLIMATE_STATE_NAMES = (
    "air_temperature_k",
    "vapour_pressure_pa",
    "co2_mg_m3",
    "local_co2_mg_m3",
    "cover_temperature_k",
    "screen_temperature_k",
    "floor_temperature_k",
    "thermal_mass_temperature_k",
    "moisture_buffer_vapour_pressure_pa",
)

GreenhouseUnitClimateInputSchedule = Callable[[float, GreenhouseUnitState], GreenhouseUnitInputs]


@dataclass(frozen=True)
class GreenhouseUnitClimateDerivatives:
    """Derivative vector plus named tendencies for the climate subsystem."""

    air_temperature_k_s: float
    vapour_pressure_pa_s: float
    co2_mg_m3_s: float
    local_co2_mg_m3_s: float
    cover_temperature_k_s: float
    screen_temperature_k_s: float
    floor_temperature_k_s: float
    thermal_mass_temperature_k_s: float
    moisture_buffer_vapour_pressure_pa_s: float

    @property
    def values(self) -> tuple[float, ...]:
        return (
            self.air_temperature_k_s,
            self.vapour_pressure_pa_s,
            self.co2_mg_m3_s,
            self.local_co2_mg_m3_s,
            self.cover_temperature_k_s,
            self.screen_temperature_k_s,
            self.floor_temperature_k_s,
            self.thermal_mass_temperature_k_s,
            self.moisture_buffer_vapour_pressure_pa_s,
        )


@dataclass(frozen=True)
class GreenhouseUnitClimateIVPResult:
    """Adaptive climate integration result for a greenhouse unit."""

    ivp_result: ScipyIVPResult
    states: tuple[GreenhouseUnitState, ...]
    # Per-state non-negativity clip-event counts: how many reported output points
    # the unpack_* floor fired on for each floored state (vapour/co2/local_co2/
    # moisture_buffer). Zero on calibrated smooth windows (DERIV-05). Surfaced for
    # WIRE-04 (Phase 4).
    vapour_pressure_clipping_event_count: int = 0
    co2_clipping_event_count: int = 0
    local_co2_clipping_event_count: int = 0
    moisture_buffer_clipping_event_count: int = 0

    @property
    def time_s(self) -> tuple[float, ...]:
        return self.ivp_result.time_s

    @property
    def final_state(self) -> GreenhouseUnitState:
        return self.states[-1]


@dataclass(frozen=True)
class GreenhouseUnitStateDerivatives:
    """Full greenhouse-unit derivative vector.

    The vector includes the fast climate states and the staged tomato crop
    states. Non-negative clipping remains an advancement concern; callers should
    use physically plausible windows and inspect fixed-step clipping diagnostics
    when validating reliability.
    """

    values: tuple[float, ...]


@dataclass(frozen=True)
class GreenhouseUnitIVPResult:
    """Adaptive full-state integration result for a greenhouse unit."""

    ivp_result: ScipyIVPResult
    states: tuple[GreenhouseUnitState, ...]
    state_names: tuple[str, ...]
    # Per-state non-negativity clip-event counts (see GreenhouseUnitClimateIVPResult).
    vapour_pressure_clipping_event_count: int = 0
    co2_clipping_event_count: int = 0
    local_co2_clipping_event_count: int = 0
    moisture_buffer_clipping_event_count: int = 0

    @property
    def time_s(self) -> tuple[float, ...]:
        return self.ivp_result.time_s

    @property
    def final_state(self) -> GreenhouseUnitState:
        return self.states[-1]


@dataclass(frozen=True)
class _GreenhouseUnitDerivativeContext:
    climate: GreenhouseUnitClimateDerivatives
    crop_rates: TomatoCropRates
    fruit_rates: FruitDevelopmentRates


def _surface_equilibrium_temperature_k(
    surface: CondensationSurface,
    *,
    air_temperature_k: float,
    outside_temperature_k: float,
) -> float:
    return (
        surface.air_temperature_weight * air_temperature_k
        + (1.0 - surface.air_temperature_weight) * outside_temperature_k
    )


def _surface_temperature_from_state(
    value: float | None,
    surface: CondensationSurface,
    *,
    air_temperature_k: float,
    outside_temperature_k: float,
) -> float:
    if value is not None:
        return value
    return _surface_equilibrium_temperature_k(
        surface,
        air_temperature_k=air_temperature_k,
        outside_temperature_k=outside_temperature_k,
    )


def _surface_temperature_derivative(
    surface_temperature_k: float,
    surface: CondensationSurface,
    *,
    air_temperature_k: float,
    outside_temperature_k: float,
) -> float:
    equilibrium_k = _surface_equilibrium_temperature_k(
        surface,
        air_temperature_k=air_temperature_k,
        outside_temperature_k=outside_temperature_k,
    )
    return (equilibrium_k - surface_temperature_k) / surface.time_constant_s


def _surface_condensation_kg_m2_s(
    surface_temperature_k: float,
    surface: CondensationSurface,
    *,
    vapour_pressure_air_pa: float,
    wind_speed_m_s: float,
    floor_area_m2: float,
    exposure_fraction: float,
) -> float:
    if not surface.enabled or surface.area_fraction == 0.0 or exposure_fraction == 0.0:
        return 0.0
    surface_vapour_pa = saturated_vapour_pressure(kelvin_to_celsius(surface_temperature_k))
    heat_exchange = (
        surface.heat_exchange_base_w_m2_k
        + surface.wind_heat_exchange_gain_w_m2_k_per_m_s * wind_speed_m_s
    )
    flow_kg_s = vapour_condensation_flow(
        floor_area_m2=floor_area_m2 * surface.area_fraction * exposure_fraction,
        vapour_pressure_air_pa=vapour_pressure_air_pa,
        vapour_pressure_surface_pa=surface_vapour_pa,
        heat_exchange_coefficient_w_m2_k=heat_exchange,
    )
    removed = max(0.0, flow_kg_s / floor_area_m2)
    if surface.max_vapour_removed_kg_m2_s is not None:
        removed = min(removed, surface.max_vapour_removed_kg_m2_s)
    return removed


def pack_greenhouse_unit_climate_state(
    unit: GreenhouseUnit,
    state: GreenhouseUnitState,
    inputs: GreenhouseUnitInputs,
) -> tuple[float, ...]:
    """Pack climate states into a stable vector for adaptive ODE solvers."""

    p = unit.parameters
    return (
        state.air_temperature_k,
        state.vapour_pressure_pa,
        state.co2_mg_m3,
        state.local_co2_mg_m3 if state.local_co2_mg_m3 is not None else state.co2_mg_m3,
        _surface_temperature_from_state(
            state.cover_temperature_k,
            p.cover_condensation,
            air_temperature_k=state.air_temperature_k,
            outside_temperature_k=inputs.outside_temperature_k,
        ),
        _surface_temperature_from_state(
            state.screen_temperature_k,
            p.screen_condensation,
            air_temperature_k=state.air_temperature_k,
            outside_temperature_k=inputs.outside_temperature_k,
        ),
        _surface_temperature_from_state(
            state.floor_temperature_k,
            p.floor_condensation,
            air_temperature_k=state.air_temperature_k,
            outside_temperature_k=inputs.outside_temperature_k,
        ),
        # Seed the two node states from the air values when unset (mirrors the
        # explicit None-defaults), guaranteeing parity at t0 and a well-defined
        # non-zero tendency once the nodes are enabled.
        state.thermal_mass_temperature_k
        if state.thermal_mass_temperature_k is not None
        else state.air_temperature_k,
        state.moisture_buffer_vapour_pressure_pa
        if state.moisture_buffer_vapour_pressure_pa is not None
        else state.vapour_pressure_pa,
    )


def unpack_greenhouse_unit_climate_state(
    vector: Sequence[float],
    *,
    template_state: GreenhouseUnitState,
) -> GreenhouseUnitState:
    """Unpack a climate vector while preserving the crop state."""

    values = tuple(float(value) for value in vector)
    if len(values) != len(GREENHOUSE_UNIT_CLIMATE_STATE_NAMES):
        raise ValueError(f"climate vector must contain {len(GREENHOUSE_UNIT_CLIMATE_STATE_NAMES)} values")
    return GreenhouseUnitState(
        air_temperature_k=values[0],
        vapour_pressure_pa=max(0.0, values[1]),
        co2_mg_m3=max(0.0, values[2]),
        crop=template_state.crop,
        local_co2_mg_m3=max(0.0, values[3]),
        cover_temperature_k=values[4],
        screen_temperature_k=values[5],
        floor_temperature_k=values[6],
        # Index 7 (thermal_mass_temperature_k) is a temperature and stays unfloored,
        # like the other temperature fields. Index 8 (moisture_buffer_vapour_pressure_pa)
        # is a vapour pressure — physically non-negative — so it is floored at the
        # reported output point, mirroring the concentration/vapour indices 1-3. The
        # floor fires only at output; the event is counted post-hoc by
        # _climate_clip_event_counts (no clamp inside the derivative — DERIV-05 / D-04).
        thermal_mass_temperature_k=values[7],
        moisture_buffer_vapour_pressure_pa=max(0.0, values[8]),
    )


def greenhouse_unit_state_names(unit: GreenhouseUnit) -> tuple[str, ...]:
    """Return full vector names for a greenhouse unit and its crop dimension."""

    n_dev = unit.crop_model.fruit_parameters.n_dev
    return (
        *GREENHOUSE_UNIT_CLIMATE_STATE_NAMES,
        "crop_buffer_mg_m2",
        "crop_leaf_mg_m2",
        "crop_stem_mg_m2",
        "crop_harvested_mg_m2",
        "crop_temperature_sum_c_d",
        "crop_temperature_24h_c",
        "crop_potential_stage_one_mg",
        *(f"crop_fruit_count_m2_{index:02d}" for index in range(n_dev)),
        *(f"crop_fruit_biomass_mg_m2_{index:02d}" for index in range(n_dev)),
    )


def pack_greenhouse_unit_state(
    unit: GreenhouseUnit,
    state: GreenhouseUnitState,
    inputs: GreenhouseUnitInputs,
) -> tuple[float, ...]:
    """Pack the climate and staged-crop states into a full ODE vector."""

    return (
        *pack_greenhouse_unit_climate_state(unit, state, inputs),
        state.crop.buffer_mg_m2,
        state.crop.leaf_mg_m2,
        state.crop.stem_mg_m2,
        state.crop.harvested_mg_m2,
        state.crop.temperature_sum_c_d,
        state.crop.temperature_24h_c,
        state.crop.fruit.potential_stage_one_mg,
        *(float(value) for value in state.crop.fruit.fruit_count_m2),
        *(float(value) for value in state.crop.fruit.fruit_biomass_mg_m2),
    )


def unpack_greenhouse_unit_state(
    unit: GreenhouseUnit,
    vector: Sequence[float],
    *,
    template_state: GreenhouseUnitState,
) -> GreenhouseUnitState:
    """Unpack a full greenhouse-unit ODE vector."""

    values = tuple(float(value) for value in vector)
    n_dev = unit.crop_model.fruit_parameters.n_dev
    expected = len(greenhouse_unit_state_names(unit))
    if len(values) != expected:
        raise ValueError(f"greenhouse unit state vector must contain {expected} values")
    climate_state = unpack_greenhouse_unit_climate_state(
        values[: len(GREENHOUSE_UNIT_CLIMATE_STATE_NAMES)],
        template_state=template_state,
    )
    offset = len(GREENHOUSE_UNIT_CLIMATE_STATE_NAMES)
    fruit_count_start = offset + 7
    fruit_biomass_start = fruit_count_start + n_dev
    fruit_biomass_stop = fruit_biomass_start + n_dev
    fruit = FruitDevelopmentState(
        fruit_count_m2=np.maximum(
            0.0,
            np.asarray(values[fruit_count_start:fruit_biomass_start], dtype=float),
        ),
        fruit_biomass_mg_m2=np.maximum(
            0.0,
            np.asarray(values[fruit_biomass_start:fruit_biomass_stop], dtype=float),
        ),
        potential_stage_one_mg=max(0.0, values[offset + 6]),
    )
    return GreenhouseUnitState(
        air_temperature_k=climate_state.air_temperature_k,
        vapour_pressure_pa=climate_state.vapour_pressure_pa,
        co2_mg_m3=climate_state.co2_mg_m3,
        local_co2_mg_m3=climate_state.local_co2_mg_m3,
        cover_temperature_k=climate_state.cover_temperature_k,
        screen_temperature_k=climate_state.screen_temperature_k,
        floor_temperature_k=climate_state.floor_temperature_k,
        thermal_mass_temperature_k=climate_state.thermal_mass_temperature_k,
        moisture_buffer_vapour_pressure_pa=climate_state.moisture_buffer_vapour_pressure_pa,
        crop=TomatoStagedCropState(
            buffer_mg_m2=max(0.0, values[offset]),
            leaf_mg_m2=max(0.0, values[offset + 1]),
            stem_mg_m2=max(0.0, values[offset + 2]),
            fruit=fruit,
            harvested_mg_m2=max(0.0, values[offset + 3]),
            temperature_sum_c_d=values[offset + 4],
            temperature_24h_c=values[offset + 5],
        ),
    )


def greenhouse_unit_climate_derivatives(
    unit: GreenhouseUnit,
    state: GreenhouseUnitState,
    inputs: GreenhouseUnitInputs,
    *,
    time_s: float = 0.0,
) -> GreenhouseUnitClimateDerivatives:
    """Compute ODE derivatives for fast climate states.

    The crop state is treated as an external, slowly varying state. This is the
    first adaptive-solver contract for climate calibration windows; full
    crop-cycle adaptive integration should add crop-state packing explicitly.
    """

    return _greenhouse_unit_derivative_context(unit, state, inputs, time_s=time_s).climate


def _greenhouse_unit_derivative_context(
    unit: GreenhouseUnit,
    state: GreenhouseUnitState,
    inputs: GreenhouseUnitInputs,
    *,
    time_s: float = 0.0,
) -> _GreenhouseUnitDerivativeContext:
    if not 0.0 <= inputs.crop_water_stress <= 1.0:
        raise ValueError("crop_water_stress must be in [0, 1]")
    p = unit.parameters
    air = unit.air_parameters()
    outside_vp = water_vapour_pressure(
        kelvin_to_celsius(inputs.outside_temperature_k),
        inputs.outside_relative_humidity_percent,
    )
    lai = unit.crop_model.lai(state.crop)
    solar = unit.solar_model.compute(
        inputs.global_radiation_w_m2,
        leaf_area_index=lai,
        thermal_screen_closure=inputs.screen_closure,
    )
    par_umol_m2_s = solar.canopy_par_umol_m2_s + inputs.lighting_power_w_m2 * p.lighting_par_umol_j
    crop_rates, fruit_rates = unit.crop_model.rates(
        state.crop,
        par_umol_m2_s=par_umol_m2_s,
        co2_umol_mol=co2_mg_m3_to_ppm(state.co2_mg_m3),
        temperature_c=kelvin_to_celsius(state.air_temperature_k),
        time_s=time_s,
        water_stress=inputs.crop_water_stress,
    )
    ventilation = ventilation_heat_and_vapour(
        floor_area_m2=p.floor_area_m2,
        forced_ventilation=True,
        forced_flow_m3_s=p.forced_ventilation_flow_m3_s,
        forced_control=inputs.forced_ventilation_control,
        temperature_a_k=state.air_temperature_k,
        temperature_b_k=inputs.outside_temperature_k,
        vapour_pressure_a_pa=state.vapour_pressure_pa,
        vapour_pressure_b_pa=outside_vp,
        wind_speed_m_s=inputs.wind_speed_m_s,
        roof_opening=inputs.roof_opening,
        screen_closure=inputs.screen_closure,
        thermal_screen=inputs.screen_closure > 0.0,
        discharge_coefficient=p.roof_vent.discharge_coefficient,
        wind_pressure_coefficient=p.roof_vent.wind_pressure_coefficient,
        roof_to_floor_area_ratio=p.roof_vent.roof_to_floor_area_ratio,
        vent_height_m=p.roof_vent.vent_height_m,
        leakage_coefficient=p.roof_vent.leakage_coefficient,
        flow_resistance_coefficient=p.roof_vent.flow_resistance_coefficient,
        screen_flow_resistance_coefficient=p.roof_vent.screen_flow_resistance_coefficient,
    )
    # Screen-dependent envelope loss — must mirror GreenhouseUnit.step exactly
    # (fixed↔IVP physics parity). factor 0 reproduces the screen-independent loss.
    screen_insulated_u_w_m2_k = p.envelope_u_w_m2_k * (
        1.0 - p.envelope_screen_insulation_factor * inputs.screen_closure
    )
    envelope_loss_w_m2 = (
        sum(
            loss.heat_loss_w_m2
            for loss in p.envelope_assembly.boundary_heat_losses(
                inside_temperature_k=state.air_temperature_k,
                outside_temperature_k=inputs.outside_temperature_k,
            )
        )
        if p.envelope_assembly is not None
        else screen_insulated_u_w_m2_k * (state.air_temperature_k - inputs.outside_temperature_k)
    )
    canopy_irradiance_w_m2 = max(0.0, solar.canopy_global_w_m2 + inputs.lighting_power_w_m2)
    if p.canopy_node_enabled:
        canopy = solve_canopy_equilibrium(
            floor_area_m2=p.floor_area_m2,
            air_temperature_k=state.air_temperature_k,
            vapour_pressure_air_pa=state.vapour_pressure_pa,
            leaf_area_index=lai,
            canopy_radiation_w_m2=max(0.0, solar.canopy_global_w_m2),
            canopy_irradiance_w_m2=canopy_irradiance_w_m2,
            co2_ppm=max(0.0, co2_mg_m3_to_ppm(state.co2_mg_m3)),
            water_stress=inputs.crop_water_stress,
            heat_exchange_w_m2_k=p.canopy_air_heat_exchange_w_m2_k_per_lai * lai,
        )
        crop_transpiration = canopy.transpiration
        canopy_air_term_w_m2 = canopy.canopy_air_heat_w_m2
    else:
        crop_transpiration = canopy_transpiration(
            floor_area_m2=p.floor_area_m2,
            vapour_pressure_canopy_pa=saturated_vapour_pressure(kelvin_to_celsius(state.air_temperature_k)),
            vapour_pressure_air_pa=state.vapour_pressure_pa,
            leaf_area_index=lai,
            canopy_irradiance_w_m2=canopy_irradiance_w_m2,
            co2_ppm=max(0.0, co2_mg_m3_to_ppm(state.co2_mg_m3)),
            canopy_temperature_k=state.air_temperature_k,
            water_stress=inputs.crop_water_stress,
        )
        canopy_air_term_w_m2 = -p.transpiration_sensible_fraction * crop_transpiration.e_w_m2
    lighting_heat_w_m2 = inputs.lighting_power_w_m2 * p.lighting_heat_fraction
    dehumidifier = (
        p.dehumidifier.output(control=inputs.dehumidifier_control)
        if p.dehumidifier is not None
        else None
    )
    fogging = p.fogging_system.output(inputs.fogging_control) if p.fogging_system is not None else None
    if p.thermal_mass_node_enabled:
        thermal_mass_temperature_k = (
            state.thermal_mass_temperature_k
            if state.thermal_mass_temperature_k is not None
            else state.air_temperature_k
        )
        # Same shared primitive the explicit path calls (Plan 02) so the two paths cannot drift.
        thermal_mass_air_heat_w_m2 = linear_exchange(coefficient=p.thermal_mass_air_heat_exchange_w_m2_k, driver=thermal_mass_temperature_k, local=state.air_temperature_k)
        # Solar absorption is a SOURCE into the mass (carried here for parity, not part of the shared helper).
        thermal_mass_net_w_m2 = (
            -thermal_mass_air_heat_w_m2
            + p.thermal_mass_solar_absorption_fraction * solar.floor_global_w_m2
        )
        thermal_mass_temperature_k_s = thermal_mass_net_w_m2 / p.thermal_mass_heat_capacity_j_m2_k
    else:
        thermal_mass_air_heat_w_m2 = 0.0
        thermal_mass_temperature_k_s = 0.0
    sensible_w = p.floor_area_m2 * (
        inputs.heating_power_w_m2
        + lighting_heat_w_m2
        + (dehumidifier.sensible_heat_w_m2 if dehumidifier is not None else 0.0)
        + (fogging.latent_power_w_m2 if fogging is not None else 0.0)
        + solar.air_global_w_m2
        - envelope_loss_w_m2
        + canopy_air_term_w_m2
        + thermal_mass_air_heat_w_m2
    ) - ventilation.heat_flow_w
    air_temperature_k_s = sensible_w / air.heat_capacity_j_k

    cover_temperature_k = _surface_temperature_from_state(
        state.cover_temperature_k,
        p.cover_condensation,
        air_temperature_k=state.air_temperature_k,
        outside_temperature_k=inputs.outside_temperature_k,
    )
    screen_temperature_k = _surface_temperature_from_state(
        state.screen_temperature_k,
        p.screen_condensation,
        air_temperature_k=state.air_temperature_k,
        outside_temperature_k=inputs.outside_temperature_k,
    )
    floor_temperature_k = _surface_temperature_from_state(
        state.floor_temperature_k,
        p.floor_condensation,
        air_temperature_k=state.air_temperature_k,
        outside_temperature_k=inputs.outside_temperature_k,
    )
    screen_exposure = (
        inputs.screen_condensation_exposure_fraction
        if inputs.screen_condensation_exposure_fraction is not None
        else inputs.screen_closure
    )
    total_vapour_sink_kg_m2_s = (
        inputs.vapour_sink_kg_m2_s
        + (dehumidifier.vapour_removed_kg_m2_s if dehumidifier is not None else 0.0)
        + _surface_condensation_kg_m2_s(
            cover_temperature_k,
            p.cover_condensation,
            vapour_pressure_air_pa=state.vapour_pressure_pa,
            wind_speed_m_s=inputs.wind_speed_m_s,
            floor_area_m2=p.floor_area_m2,
            exposure_fraction=inputs.cover_condensation_exposure_fraction,
        )
        + _surface_condensation_kg_m2_s(
            screen_temperature_k,
            p.screen_condensation,
            vapour_pressure_air_pa=state.vapour_pressure_pa,
            wind_speed_m_s=inputs.wind_speed_m_s,
            floor_area_m2=p.floor_area_m2,
            exposure_fraction=screen_exposure,
        )
        + _surface_condensation_kg_m2_s(
            floor_temperature_k,
            p.floor_condensation,
            vapour_pressure_air_pa=state.vapour_pressure_pa,
            wind_speed_m_s=inputs.wind_speed_m_s,
            floor_area_m2=p.floor_area_m2,
            exposure_fraction=inputs.floor_condensation_exposure_fraction,
        )
    )
    if p.moisture_buffer_node_enabled:
        moisture_buffer_vapour_pressure_pa = (
            state.moisture_buffer_vapour_pressure_pa
            if state.moisture_buffer_vapour_pressure_pa is not None
            else state.vapour_pressure_pa
        )
        # Vapour flux from the buffer to the air: positive humidifies the air (shared primitive).
        moisture_buffer_air_flux_kg_m2_s = linear_exchange(coefficient=p.moisture_buffer_air_exchange_kg_m2_s_pa, driver=moisture_buffer_vapour_pressure_pa, local=state.vapour_pressure_pa)
        moisture_buffer_vapour_pressure_pa_s = -moisture_buffer_air_flux_kg_m2_s / p.moisture_buffer_capacity_kg_m2_pa
    else:
        moisture_buffer_air_flux_kg_m2_s = 0.0
        moisture_buffer_vapour_pressure_pa_s = 0.0
    vapour_net_kg_s = (
        p.floor_area_m2
        * (
            inputs.vapour_source_kg_m2_s
            + (fogging.vapour_added_kg_m2_s if fogging is not None else 0.0)
            + crop_transpiration.e_kg_m2_s
            - total_vapour_sink_kg_m2_s
            + moisture_buffer_air_flux_kg_m2_s
        )
        - ventilation.vapour_mass_flow_kg_s
    )
    vapour_pressure_pa_s = vapour_net_kg_s * p.vapour_capacity_pa_s_kg / p.floor_area_m2
    # Smooth, C0-continuous condensation sink replacing the explicit path's hard
    # min(vp, svp): subtract a positive removal rate above saturation so the
    # adaptive step controller does not stall on the saturation crossing (DERIV-03).
    # Uses the SAME saturated_vapour_pressure source as the explicit path for parity.
    saturation_vapour_pressure_pa = saturated_vapour_pressure(kelvin_to_celsius(state.air_temperature_k))
    vapour_pressure_pa_s -= saturation_relaxation_flux(state.vapour_pressure_pa, saturation_vapour_pressure_pa, p.tau_sat_s)

    co2_ventilation_exchange = ventilation.total_air_exchange_rate_m3_m2_s * p.co2_ventilation_exchange_multiplier
    co2_vent_mg_m2_s = co2_ventilation2_flow(
        f_vent=co2_ventilation_exchange,
        concentration_a_mg_m3=state.co2_mg_m3,
        concentration_b_mg_m3=inputs.outside_co2_mg_m3,
    )
    co2_mg_m3_s = (inputs.co2_injection_mg_m2_s - co2_vent_mg_m2_s - crop_rates.co2_exchange_mg_m2_s) / p.co2_capacity_m

    local_mixing = (
        p.co2_local_mixing
        if inputs.co2_sensor_global_weight is None
        else CO2LocalMixing(
            local_volume_fraction=p.co2_local_mixing.local_volume_fraction,
            exchange_rate_s=p.co2_local_mixing.exchange_rate_s,
            injection_capture_fraction=p.co2_local_mixing.injection_capture_fraction,
            sensor_global_weight=inputs.co2_sensor_global_weight,
        )
    )
    local_co2_mg_m3 = state.local_co2_mg_m3 if state.local_co2_mg_m3 is not None else state.co2_mg_m3
    local_capacity_m = p.co2_capacity_m * local_mixing.local_volume_fraction
    local_co2_mg_m3_s = (
        local_mixing.injection_capture_fraction
        * inputs.co2_injection_mg_m2_s
        * inputs.local_co2_injection_fraction
        / local_capacity_m
        + local_mixing.exchange_rate_s * (state.co2_mg_m3 - local_co2_mg_m3)
    )

    return _GreenhouseUnitDerivativeContext(
        climate=GreenhouseUnitClimateDerivatives(
            air_temperature_k_s=air_temperature_k_s,
            vapour_pressure_pa_s=vapour_pressure_pa_s,
            co2_mg_m3_s=co2_mg_m3_s,
            local_co2_mg_m3_s=local_co2_mg_m3_s,
            cover_temperature_k_s=_surface_temperature_derivative(
                cover_temperature_k,
                p.cover_condensation,
                air_temperature_k=state.air_temperature_k,
                outside_temperature_k=inputs.outside_temperature_k,
            ),
            screen_temperature_k_s=_surface_temperature_derivative(
                screen_temperature_k,
                p.screen_condensation,
                air_temperature_k=state.air_temperature_k,
                outside_temperature_k=inputs.outside_temperature_k,
            ),
            floor_temperature_k_s=_surface_temperature_derivative(
                floor_temperature_k,
                p.floor_condensation,
                air_temperature_k=state.air_temperature_k,
                outside_temperature_k=inputs.outside_temperature_k,
            ),
            thermal_mass_temperature_k_s=thermal_mass_temperature_k_s,
            moisture_buffer_vapour_pressure_pa_s=moisture_buffer_vapour_pressure_pa_s,
        ),
        crop_rates=crop_rates,
        fruit_rates=fruit_rates,
    )


def greenhouse_unit_state_derivatives(
    unit: GreenhouseUnit,
    state: GreenhouseUnitState,
    inputs: GreenhouseUnitInputs,
    *,
    time_s: float = 0.0,
) -> GreenhouseUnitStateDerivatives:
    """Compute derivatives for climate plus staged tomato crop states."""

    context = _greenhouse_unit_derivative_context(unit, state, inputs, time_s=time_s)
    climate = context.climate
    crop_rates = context.crop_rates
    fruit_rates = context.fruit_rates
    buffer_mg_m2_s = (
        crop_rates.net_photosynthesis_mg_m2_s
        - crop_rates.fruit_growth_mg_m2_s
        - crop_rates.leaf_growth_mg_m2_s
        - crop_rates.stem_growth_mg_m2_s
        - crop_rates.growth_respiration_mg_m2_s
    )
    leaf_mg_m2_s = (
        crop_rates.leaf_growth_mg_m2_s
        - crop_rates.leaf_maintenance_mg_m2_s
        - crop_rates.leaf_pruning_mg_m2_s
    )
    leaf_max = unit.crop_model.parameters.lai_max / unit.crop_model.parameters.specific_leaf_area_m2_mg
    if state.crop.leaf_mg_m2 >= leaf_max and leaf_mg_m2_s > 0.0:
        leaf_mg_m2_s = 0.0
    stem_mg_m2_s = crop_rates.stem_growth_mg_m2_s - crop_rates.stem_maintenance_mg_m2_s
    temperature_c = kelvin_to_celsius(state.air_temperature_k)
    potential_stage_one_mg_s = fruit_rates.potential_growth_mg_fruit_d[0] / 86400.0

    n_dev = unit.crop_model.fruit_parameters.n_dev
    count_s = np.zeros(n_dev, dtype=float)
    biomass_s = np.zeros(n_dev, dtype=float)
    count_s[0] = fruit_rates.fruit_set_m2_s - fruit_rates.stage_count_output_m2_s[0]
    biomass_s[0] = (
        fruit_rates.stage_carbon_input_mg_m2_s[0]
        - fruit_rates.stage_carbon_output_mg_m2_s[0]
        - fruit_rates.maintenance_mg_m2_s[0]
    )
    for index in range(1, n_dev):
        count_s[index] = (
            fruit_rates.stage_count_output_m2_s[index - 1]
            - fruit_rates.stage_count_output_m2_s[index]
        )
        biomass_s[index] = (
            fruit_rates.stage_carbon_input_mg_m2_s[index]
            + fruit_rates.stage_carbon_output_mg_m2_s[index - 1]
            - fruit_rates.stage_carbon_output_mg_m2_s[index]
            - fruit_rates.maintenance_mg_m2_s[index]
        )

    return GreenhouseUnitStateDerivatives(
        values=(
            *climate.values,
            buffer_mg_m2_s,
            leaf_mg_m2_s,
            stem_mg_m2_s,
            crop_rates.harvest_mg_m2_s,
            max(0.0, temperature_c) / 86400.0,
            (temperature_c - state.crop.temperature_24h_c) / 86400.0,
            potential_stage_one_mg_s,
            *(float(value) for value in count_s),
            *(float(value) for value in biomass_s),
        )
    )


def _climate_clip_event_counts(raw_states: np.ndarray) -> tuple[int, int, int, int]:
    """Count non-negativity floor events per floored climate state at output points.

    The ``unpack_*`` floor fires on the three concentration/vapour indices —
    ``vapour_pressure_pa`` (1), ``co2_mg_m3`` (2), ``local_co2_mg_m3`` (3) — plus the
    moisture-buffer node ``moisture_buffer_vapour_pressure_pa`` (8), a vapour pressure
    that is physically non-negative (D-04). A clip occurred at a reported point when the
    raw integrated value for that index is below zero before the floor. Recomputing from
    the raw ``solve_ivp`` output keeps ``unpack_*`` pure — no clamp inside the derivative
    and no module-level mutable state (DERIV-05). Index 7 (``thermal_mass_temperature_k``,
    a temperature) is NOT floored and is not counted. Returns
    ``(vapour, co2, local_co2, moisture_buffer)`` counts; all zero on calibrated smooth windows.
    """

    return (
        int(np.count_nonzero(raw_states[1] < 0.0)),
        int(np.count_nonzero(raw_states[2] < 0.0)),
        int(np.count_nonzero(raw_states[3] < 0.0)),
        int(np.count_nonzero(raw_states[8] < 0.0)),
    )


def simulate_greenhouse_unit_climate_ivp(
    unit: GreenhouseUnit,
    *,
    initial_state: GreenhouseUnitState,
    input_schedule: GreenhouseUnitClimateInputSchedule,
    start_s: float,
    stop_s: float,
    t_eval_s: Sequence[float],
    options: ScipyIVPOptions = ScipyIVPOptions(),
) -> GreenhouseUnitClimateIVPResult:
    """Run adaptive IVP integration for the greenhouse climate subsystem."""

    initial_inputs = input_schedule(start_s, initial_state)
    initial_vector = pack_greenhouse_unit_climate_state(unit, initial_state, initial_inputs)

    def derivative(time_s: float, vector: Sequence[float]) -> tuple[float, ...]:
        state = unpack_greenhouse_unit_climate_state(vector, template_state=initial_state)
        inputs = input_schedule(time_s, state)
        return greenhouse_unit_climate_derivatives(unit, state, inputs, time_s=time_s).values

    ivp_result = simulate_ivp(
        derivative,
        initial_state=initial_vector,
        start_s=start_s,
        stop_s=stop_s,
        t_eval_s=t_eval_s,
        options=options,
    )
    states = tuple(
        unpack_greenhouse_unit_climate_state(ivp_result.states[:, index], template_state=initial_state)
        for index in range(ivp_result.states.shape[1])
    )
    vapour_clips, co2_clips, local_co2_clips, moisture_buffer_clips = _climate_clip_event_counts(
        ivp_result.states
    )
    return GreenhouseUnitClimateIVPResult(
        ivp_result=ivp_result,
        states=states,
        vapour_pressure_clipping_event_count=vapour_clips,
        co2_clipping_event_count=co2_clips,
        local_co2_clipping_event_count=local_co2_clips,
        moisture_buffer_clipping_event_count=moisture_buffer_clips,
    )


def simulate_greenhouse_unit_ivp(
    unit: GreenhouseUnit,
    *,
    initial_state: GreenhouseUnitState,
    input_schedule: GreenhouseUnitClimateInputSchedule,
    start_s: float,
    stop_s: float,
    t_eval_s: Sequence[float],
    options: ScipyIVPOptions = ScipyIVPOptions(),
) -> GreenhouseUnitIVPResult:
    """Run adaptive IVP integration for climate plus staged crop states."""

    initial_inputs = input_schedule(start_s, initial_state)
    initial_vector = pack_greenhouse_unit_state(unit, initial_state, initial_inputs)

    def derivative(time_s: float, vector: Sequence[float]) -> tuple[float, ...]:
        state = unpack_greenhouse_unit_state(unit, vector, template_state=initial_state)
        inputs = input_schedule(time_s, state)
        return greenhouse_unit_state_derivatives(unit, state, inputs, time_s=time_s).values

    ivp_result = simulate_ivp(
        derivative,
        initial_state=initial_vector,
        start_s=start_s,
        stop_s=stop_s,
        t_eval_s=t_eval_s,
        options=options,
    )
    states = tuple(
        unpack_greenhouse_unit_state(unit, ivp_result.states[:, index], template_state=initial_state)
        for index in range(ivp_result.states.shape[1])
    )
    vapour_clips, co2_clips, local_co2_clips, moisture_buffer_clips = _climate_clip_event_counts(
        ivp_result.states
    )
    return GreenhouseUnitIVPResult(
        ivp_result=ivp_result,
        states=states,
        state_names=greenhouse_unit_state_names(unit),
        vapour_pressure_clipping_event_count=vapour_clips,
        co2_clipping_event_count=co2_clips,
        local_co2_clipping_event_count=local_co2_clips,
        moisture_buffer_clipping_event_count=moisture_buffer_clips,
    )


__all__ = [
    "GREENHOUSE_UNIT_CLIMATE_STATE_NAMES",
    "GreenhouseUnitClimateDerivatives",
    "GreenhouseUnitClimateIVPResult",
    "GreenhouseUnitClimateInputSchedule",
    "GreenhouseUnitIVPResult",
    "GreenhouseUnitStateDerivatives",
    "greenhouse_unit_climate_derivatives",
    "greenhouse_unit_state_derivatives",
    "greenhouse_unit_state_names",
    "pack_greenhouse_unit_climate_state",
    "pack_greenhouse_unit_state",
    "simulate_greenhouse_unit_climate_ivp",
    "simulate_greenhouse_unit_ivp",
    "unpack_greenhouse_unit_climate_state",
    "unpack_greenhouse_unit_state",
]
