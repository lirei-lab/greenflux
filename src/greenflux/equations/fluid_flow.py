"""Simplified incompressible water-flow components."""

from __future__ import annotations

from dataclasses import dataclass
from math import pi

from greenflux.equations.functions import (
    Discretization,
    PressureDrop,
    pressure_drop_correlation_hp,
    pressure_drop_correlation_lp,
)


WATER_DENSITY_KG_M3 = 1000.0
WATER_CP_J_KG_K = 4180.0
WATER_REFERENCE_TEMPERATURE_K = 273.15


@dataclass(frozen=True)
class PressureDropResult:
    mass_flow_kg_s: float
    pressure_drop_pa: float


def pressure_drop(
    *,
    mass_flow_kg_s: float | None = None,
    pressure_drop_pa: float | None = None,
    pressure_drop_type: PressureDrop = PressureDrop.USER_DEFINED,
    mass_flow_max_kg_s: float = 0.1,
    pressure_drop_max_pa: float = 20e5,
) -> PressureDropResult:
    """Port of the static pressure-drop relation in ``Pdrop.mo``."""

    if pressure_drop_type == PressureDrop.ORC_NEXT_HP:
        if mass_flow_kg_s is None:
            raise ValueError("mass_flow_kg_s is required for ORC_NEXT_HP")
        return PressureDropResult(mass_flow_kg_s, pressure_drop_correlation_hp(mass_flow_kg_s))
    if pressure_drop_type == PressureDrop.ORC_NEXT_LP:
        if mass_flow_kg_s is None:
            raise ValueError("mass_flow_kg_s is required for ORC_NEXT_LP")
        return PressureDropResult(mass_flow_kg_s, pressure_drop_correlation_lp(mass_flow_kg_s))

    if mass_flow_kg_s is None and pressure_drop_pa is None:
        raise ValueError("mass_flow_kg_s or pressure_drop_pa is required")
    if pressure_drop_pa is None:
        pressure_drop_pa = mass_flow_kg_s / mass_flow_max_kg_s * pressure_drop_max_pa
    if mass_flow_kg_s is None:
        mass_flow_kg_s = mass_flow_max_kg_s * pressure_drop_pa / pressure_drop_max_pa
    return PressureDropResult(mass_flow_kg_s, pressure_drop_pa)


@dataclass(frozen=True)
class PumpResult:
    mass_flow_kg_s: float
    power_w: float
    outlet_specific_enthalpy_j_kg: float


def pump_mdot(
    *,
    inlet_pressure_pa: float,
    outlet_pressure_pa: float,
    inlet_specific_enthalpy_j_kg: float,
    mass_flow_kg_s: float = 1.0,
    efficiency: float = 1.0,
    density_kg_m3: float = WATER_DENSITY_KG_M3,
    neglect_delta_h: bool = True,
) -> PumpResult:
    """Prescribed-mass-flow pump matching ``Pump_Mdot.mo`` signs."""

    if efficiency <= 0:
        raise ValueError("efficiency must be positive")
    if density_kg_m3 <= 0:
        raise ValueError("density_kg_m3 must be positive")
    delta_p = outlet_pressure_pa - inlet_pressure_pa
    power_w = mass_flow_kg_s * delta_p / density_kg_m3 / efficiency
    delta_h = 0.0 if neglect_delta_h else delta_p / density_kg_m3 / efficiency
    return PumpResult(
        mass_flow_kg_s=mass_flow_kg_s,
        power_w=power_w,
        outlet_specific_enthalpy_j_kg=inlet_specific_enthalpy_j_kg + delta_h,
    )


def water_specific_enthalpy_from_temperature(temperature_k: float, *, reference_temperature_k: float = WATER_REFERENCE_TEMPERATURE_K) -> float:
    return WATER_CP_J_KG_K * (temperature_k - reference_temperature_k)


@dataclass(frozen=True)
class SourceMdotResult:
    port_mass_flow_kg_s: float
    outflow_specific_enthalpy_j_kg: float
    pressure_pa: float
    temperature_k: float | None = None


def source_mdot(
    *,
    mass_flow_kg_s: float = 0.0,
    pressure_pa: float = 101_325.0,
    use_temperature: bool = True,
    temperature_k: float = 298.15,
    specific_enthalpy_j_kg: float = 0.0,
) -> SourceMdotResult:
    """Boundary source equivalent to ``Reservoirs.SourceMdot``.

    Modelica sign convention: ``flangeB.m_flow = -in_Mdot``.
    """

    if use_temperature:
        enthalpy = water_specific_enthalpy_from_temperature(temperature_k)
        out_temperature = temperature_k
    else:
        enthalpy = specific_enthalpy_j_kg
        out_temperature = None
    return SourceMdotResult(
        port_mass_flow_kg_s=-mass_flow_kg_s,
        outflow_specific_enthalpy_j_kg=enthalpy,
        pressure_pa=pressure_pa,
        temperature_k=out_temperature,
    )


@dataclass(frozen=True)
class SinkPResult:
    port_pressure_pa: float
    outflow_specific_enthalpy_j_kg: float


def sink_p(*, pressure_pa: float = 101_325.0, specific_enthalpy_j_kg: float = 100_000.0) -> SinkPResult:
    """Boundary pressure sink equivalent to ``Reservoirs.SinkP``."""

    return SinkPResult(
        port_pressure_pa=pressure_pa,
        outflow_specific_enthalpy_j_kg=specific_enthalpy_j_kg,
    )


@dataclass(frozen=True)
class FluidCellParameters:
    volume_m3: float
    area_m2: float
    heat_transfer_w_m2_k: float
    density_kg_m3: float = WATER_DENSITY_KG_M3
    specific_heat_j_kg_k: float = WATER_CP_J_KG_K
    discretization: Discretization = Discretization.UPWIND

    @property
    def heat_capacity_j_k(self) -> float:
        return self.volume_m3 * self.density_kg_m3 * self.specific_heat_j_kg_k


@dataclass(frozen=True)
class FluidCellState:
    temperature_k: float


@dataclass(frozen=True)
class FluidCellResult:
    state: FluidCellState
    outlet_temperature_k: float
    heat_flow_w: float


def step_fluid_cell(
    state: FluidCellState,
    parameters: FluidCellParameters,
    *,
    dt_s: float,
    inlet_temperature_k: float,
    wall_temperature_k: float,
    mass_flow_kg_s: float,
) -> FluidCellResult:
    """Explicit energy step for ``Cell1DimInc`` with an upwind node relation."""

    if dt_s <= 0:
        raise ValueError("dt_s must be positive")
    if parameters.heat_capacity_j_k <= 0:
        raise ValueError("cell heat capacity must be positive")

    if parameters.discretization in {
        Discretization.UPWIND,
        Discretization.UPWIND_ALLOW_FLOW_REVERSAL,
        Discretization.UPWIND_SMOOTH,
    }:
        outlet_temperature = state.temperature_k if mass_flow_kg_s >= 0 else inlet_temperature_k
        supply_temperature = inlet_temperature_k if mass_flow_kg_s >= 0 else state.temperature_k
    else:
        supply_temperature = inlet_temperature_k
        outlet_temperature = 2.0 * state.temperature_k - supply_temperature

    heat_flow_w = parameters.area_m2 * parameters.heat_transfer_w_m2_k * (
        wall_temperature_k - state.temperature_k
    )
    advective_w = mass_flow_kg_s * parameters.specific_heat_j_kg_k * (
        supply_temperature - outlet_temperature
    )
    temperature_next = state.temperature_k + dt_s * (advective_w + heat_flow_w) / parameters.heat_capacity_j_k
    return FluidCellResult(
        state=FluidCellState(temperature_k=temperature_next),
        outlet_temperature_k=outlet_temperature,
        heat_flow_w=heat_flow_w,
    )


@dataclass(frozen=True)
class Flow1DParameters:
    cell_count: int
    total_volume_m3: float
    total_area_m2: float
    heat_transfer_w_m2_k: float
    density_kg_m3: float = WATER_DENSITY_KG_M3
    specific_heat_j_kg_k: float = WATER_CP_J_KG_K


@dataclass(frozen=True)
class Flow1DState:
    cell_temperatures_k: tuple[float, ...]


@dataclass(frozen=True)
class Flow1DResult:
    state: Flow1DState
    outlet_temperature_k: float
    heat_flow_w: float


def step_flow_1d(
    state: Flow1DState,
    parameters: Flow1DParameters,
    *,
    dt_s: float,
    inlet_temperature_k: float,
    wall_temperatures_k: tuple[float, ...] | list[float],
    mass_flow_kg_s: float,
) -> Flow1DResult:
    """Series connection of incompressible fluid cells."""

    if parameters.cell_count <= 0:
        raise ValueError("cell_count must be positive")
    if len(state.cell_temperatures_k) != parameters.cell_count:
        raise ValueError("state length must match cell_count")
    if len(wall_temperatures_k) != parameters.cell_count:
        raise ValueError("wall temperature length must match cell_count")

    cell_parameters = FluidCellParameters(
        volume_m3=parameters.total_volume_m3 / parameters.cell_count,
        area_m2=parameters.total_area_m2 / parameters.cell_count,
        heat_transfer_w_m2_k=parameters.heat_transfer_w_m2_k,
        density_kg_m3=parameters.density_kg_m3,
        specific_heat_j_kg_k=parameters.specific_heat_j_kg_k,
    )
    inlet = inlet_temperature_k
    next_temperatures: list[float] = []
    total_heat_flow = 0.0
    for temperature, wall_temperature in zip(state.cell_temperatures_k, wall_temperatures_k):
        result = step_fluid_cell(
            FluidCellState(temperature),
            cell_parameters,
            dt_s=dt_s,
            inlet_temperature_k=inlet,
            wall_temperature_k=wall_temperature,
            mass_flow_kg_s=mass_flow_kg_s,
        )
        next_temperatures.append(result.state.temperature_k)
        total_heat_flow += result.heat_flow_w
        inlet = result.state.temperature_k
    return Flow1DResult(
        state=Flow1DState(tuple(next_temperatures)),
        outlet_temperature_k=inlet,
        heat_flow_w=total_heat_flow,
    )


@dataclass(frozen=True)
class HeatingPipeParameters:
    pipe_diameter_m: float
    pipe_length_m: float
    floor_area_m2: float
    parallel_loops: int = 1
    free_pipe: bool = True

    @property
    def pipe_floor_area_m2_m2(self) -> float:
        return self.parallel_loops * pi * self.pipe_diameter_m * self.pipe_length_m / self.floor_area_m2

    @property
    def view_factor(self) -> float:
        coefficient = 0.5 if self.free_pipe else 0.49
        return self.pipe_floor_area_m2_m2 * coefficient


def heating_pipe_geometry(
    parameters: HeatingPipeParameters,
) -> tuple[float, float]:
    """Return ``A_PipeFloor`` and ``FF`` from ``HeatingPipe.mo``."""

    if parameters.pipe_diameter_m <= 0 or parameters.pipe_length_m <= 0 or parameters.floor_area_m2 <= 0:
        raise ValueError("pipe geometry must be positive")
    if parameters.parallel_loops <= 0:
        raise ValueError("parallel_loops must be positive")
    return parameters.pipe_floor_area_m2_m2, parameters.view_factor
