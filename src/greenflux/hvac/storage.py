"""HVAC heat-storage helpers ported from HeatStorageWaterHeater Modelica models."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from greenflux.equations.fluid_flow import WATER_CP_J_KG_K, WATER_DENSITY_KG_M3


def _require_positive(name: str, value: float) -> None:
    if value <= 0:
        raise ValueError(f"{name} must be positive")


def _as_tuple(name: str, values: Sequence[float], count: int) -> tuple[float, ...]:
    result = tuple(float(value) for value in values)
    if len(result) != count:
        raise ValueError(f"{name} length must match cell_count")
    return result


@dataclass(frozen=True)
class MetalWallParameters:
    """Discretized metal wall parameters from ``MetalWall.mo``."""

    cell_count: int = 10
    external_area_m2: float = 1.0
    internal_area_m2: float = 1.0
    wall_mass_kg: float = 1.0
    specific_heat_j_kg_k: float = 500.0

    def __post_init__(self) -> None:
        if self.cell_count < 1:
            raise ValueError("cell_count must be positive")
        _require_positive("external_area_m2", self.external_area_m2)
        _require_positive("internal_area_m2", self.internal_area_m2)
        _require_positive("wall_mass_kg", self.wall_mass_kg)
        _require_positive("specific_heat_j_kg_k", self.specific_heat_j_kg_k)

    @property
    def external_area_per_cell_m2(self) -> float:
        return self.external_area_m2 / self.cell_count

    @property
    def internal_area_per_cell_m2(self) -> float:
        return self.internal_area_m2 / self.cell_count

    @property
    def heat_capacity_per_cell_j_k(self) -> float:
        return self.wall_mass_kg / self.cell_count * self.specific_heat_j_kg_k


@dataclass(frozen=True)
class MetalWallState:
    temperatures_k: tuple[float, ...]

    @classmethod
    def linear(cls, *, cell_count: int, first_temperature_k: float, last_temperature_k: float) -> "MetalWallState":
        if cell_count < 1:
            raise ValueError("cell_count must be positive")
        if cell_count == 1:
            return cls((float(first_temperature_k),))
        step = (last_temperature_k - first_temperature_k) / (cell_count - 1)
        return cls(tuple(first_temperature_k + index * step for index in range(cell_count)))


@dataclass(frozen=True)
class MetalWallResult:
    state: MetalWallState
    internal_heat_flow_w: float
    external_heat_flow_w: float
    temperature_rates_k_s: tuple[float, ...]

    @property
    def net_heat_flow_w(self) -> float:
        return self.internal_heat_flow_w + self.external_heat_flow_w


def step_metal_wall(
    state: MetalWallState,
    parameters: MetalWallParameters,
    *,
    dt_s: float,
    internal_heat_flux_w_m2: Sequence[float],
    external_heat_flux_w_m2: Sequence[float],
) -> MetalWallResult:
    """Advance ``MetalWall.mo`` one explicit step.

    Heat fluxes are positive when entering the wall. The returned total heat
    flows match ``Aint * sum(phi_int) / N`` and ``Aext * sum(phi_ext) / N``.
    """

    _require_positive("dt_s", dt_s)
    temperatures = _as_tuple("state temperatures", state.temperatures_k, parameters.cell_count)
    internal_flux = _as_tuple("internal_heat_flux_w_m2", internal_heat_flux_w_m2, parameters.cell_count)
    external_flux = _as_tuple("external_heat_flux_w_m2", external_heat_flux_w_m2, parameters.cell_count)

    heat_capacity = parameters.heat_capacity_per_cell_j_k
    internal_area = parameters.internal_area_per_cell_m2
    external_area = parameters.external_area_per_cell_m2
    rates = tuple(
        (internal_area * q_int + external_area * q_ext) / heat_capacity
        for q_int, q_ext in zip(internal_flux, external_flux)
    )
    return MetalWallResult(
        state=MetalWallState(tuple(temperature + dt_s * rate for temperature, rate in zip(temperatures, rates))),
        internal_heat_flow_w=parameters.internal_area_m2 * sum(internal_flux) / parameters.cell_count,
        external_heat_flow_w=parameters.external_area_m2 * sum(external_flux) / parameters.cell_count,
        temperature_rates_k_s=rates,
    )


@dataclass(frozen=True)
class Cell1DimInc2PortsParameters:
    """Single incompressible fluid cell with wall, HX and direct heat ports."""

    volume_m3: float
    lateral_area_m2: float
    nominal_mass_flow_kg_s: float
    heat_transfer_w_m2_k: float
    hx_heat_transfer_w_m2_k: float = 0.0
    hx_area_m2: float = 0.0
    density_kg_m3: float = WATER_DENSITY_KG_M3
    specific_heat_j_kg_k: float = WATER_CP_J_KG_K
    allow_flow_reversal: bool = False

    def __post_init__(self) -> None:
        _require_positive("volume_m3", self.volume_m3)
        _require_positive("lateral_area_m2", self.lateral_area_m2)
        _require_positive("nominal_mass_flow_kg_s", self.nominal_mass_flow_kg_s)
        _require_positive("density_kg_m3", self.density_kg_m3)
        _require_positive("specific_heat_j_kg_k", self.specific_heat_j_kg_k)
        if self.heat_transfer_w_m2_k < 0:
            raise ValueError("heat_transfer_w_m2_k must be non-negative")
        if self.hx_heat_transfer_w_m2_k < 0:
            raise ValueError("hx_heat_transfer_w_m2_k must be non-negative")
        if self.hx_area_m2 < 0:
            raise ValueError("hx_area_m2 must be non-negative")

    @property
    def heat_capacity_j_k(self) -> float:
        return self.volume_m3 * self.density_kg_m3 * self.specific_heat_j_kg_k

    @property
    def mass_kg(self) -> float:
        return self.volume_m3 * self.density_kg_m3


@dataclass(frozen=True)
class Cell1DimInc2PortsState:
    temperature_k: float


@dataclass(frozen=True)
class Cell1DimInc2PortsResult:
    state: Cell1DimInc2PortsState
    supply_temperature_k: float
    exhaust_temperature_k: float
    wall_heat_flow_w: float
    hx_heat_flow_w: float
    direct_heat_flow_w: float
    advective_heat_flow_w: float
    energy_rate_w: float
    mass_kg: float


def step_cell_1dim_inc_2ports(
    state: Cell1DimInc2PortsState,
    parameters: Cell1DimInc2PortsParameters,
    *,
    dt_s: float,
    inlet_temperature_k: float,
    wall_temperature_k: float,
    mass_flow_kg_s: float,
    hx_temperature_k: float | None = None,
    direct_heat_flow_w: float = 0.0,
    reverse_inlet_temperature_k: float | None = None,
) -> Cell1DimInc2PortsResult:
    """Advance ``Cell1DimInc_2ports.mo`` one explicit step."""

    _require_positive("dt_s", dt_s)
    if mass_flow_kg_s < 0 and not parameters.allow_flow_reversal:
        raise ValueError("negative mass_flow_kg_s requires allow_flow_reversal")

    if mass_flow_kg_s >= 0:
        supply_temperature = inlet_temperature_k
        exhaust_temperature = state.temperature_k
    else:
        supply_temperature = state.temperature_k
        exhaust_temperature = (
            state.temperature_k if reverse_inlet_temperature_k is None else reverse_inlet_temperature_k
        )

    wall_heat_flow = parameters.lateral_area_m2 * parameters.heat_transfer_w_m2_k * (
        wall_temperature_k - state.temperature_k
    )
    hx_heat_flow = 0.0
    if hx_temperature_k is not None and parameters.hx_area_m2 > 0:
        hx_heat_flow = parameters.hx_area_m2 * parameters.hx_heat_transfer_w_m2_k * (
            hx_temperature_k - state.temperature_k
        )
    advective_heat_flow = mass_flow_kg_s * parameters.specific_heat_j_kg_k * (
        supply_temperature - exhaust_temperature
    )
    energy_rate = advective_heat_flow + wall_heat_flow + hx_heat_flow + direct_heat_flow_w
    temperature_next = state.temperature_k + dt_s * energy_rate / parameters.heat_capacity_j_k
    return Cell1DimInc2PortsResult(
        state=Cell1DimInc2PortsState(temperature_next),
        supply_temperature_k=supply_temperature,
        exhaust_temperature_k=exhaust_temperature,
        wall_heat_flow_w=wall_heat_flow,
        hx_heat_flow_w=hx_heat_flow,
        direct_heat_flow_w=direct_heat_flow_w,
        advective_heat_flow_w=advective_heat_flow,
        energy_rate_w=energy_rate,
        mass_kg=parameters.mass_kg,
    )


@dataclass(frozen=True)
class Flow1DimIncParameters:
    """Series connection of incompressible cells from ``Flow1DimInc.mo``."""

    cell_count: int = 10
    parallel_tubes: int = 1
    total_volume_m3: float = 0.03781
    total_area_m2: float = 16.18
    nominal_mass_flow_kg_s: float = 0.2588
    heat_transfer_w_m2_k: float = 1.0
    density_kg_m3: float = WATER_DENSITY_KG_M3
    specific_heat_j_kg_k: float = WATER_CP_J_KG_K

    def __post_init__(self) -> None:
        if self.cell_count < 1:
            raise ValueError("cell_count must be positive")
        if self.parallel_tubes < 1:
            raise ValueError("parallel_tubes must be positive")
        _require_positive("total_volume_m3", self.total_volume_m3)
        _require_positive("total_area_m2", self.total_area_m2)
        _require_positive("nominal_mass_flow_kg_s", self.nominal_mass_flow_kg_s)
        _require_positive("density_kg_m3", self.density_kg_m3)
        _require_positive("specific_heat_j_kg_k", self.specific_heat_j_kg_k)
        if self.heat_transfer_w_m2_k < 0:
            raise ValueError("heat_transfer_w_m2_k must be non-negative")

    @property
    def cell_parameters(self) -> Cell1DimInc2PortsParameters:
        return Cell1DimInc2PortsParameters(
            volume_m3=self.total_volume_m3 / self.cell_count,
            lateral_area_m2=self.total_area_m2 / self.cell_count,
            nominal_mass_flow_kg_s=self.nominal_mass_flow_kg_s,
            heat_transfer_w_m2_k=self.heat_transfer_w_m2_k,
            density_kg_m3=self.density_kg_m3,
            specific_heat_j_kg_k=self.specific_heat_j_kg_k,
        )

    @property
    def heat_capacity_per_cell_j_k(self) -> float:
        return self.cell_parameters.heat_capacity_j_k


@dataclass(frozen=True)
class Flow1DimIncState:
    cell_temperatures_k: tuple[float, ...]

    @classmethod
    def linear(cls, *, cell_count: int, inlet_temperature_k: float, outlet_temperature_k: float) -> "Flow1DimIncState":
        if cell_count < 1:
            raise ValueError("cell_count must be positive")
        if cell_count == 1:
            return cls((float(outlet_temperature_k),))
        step = (outlet_temperature_k - inlet_temperature_k) / (cell_count - 1)
        return cls(tuple(inlet_temperature_k + index * step for index in range(cell_count)))


@dataclass(frozen=True)
class Flow1DimIncResult:
    state: Flow1DimIncState
    outlet_temperature_k: float
    node_temperatures_k: tuple[float, ...]
    wall_heat_flow_w: float
    advective_heat_flow_w: float
    energy_rate_w: float
    mass_kg: float
    cell_results: tuple[Cell1DimInc2PortsResult, ...]


def step_flow_1dim_inc(
    state: Flow1DimIncState,
    parameters: Flow1DimIncParameters,
    *,
    dt_s: float,
    inlet_temperature_k: float,
    wall_temperatures_k: Sequence[float],
    mass_flow_kg_s: float,
) -> Flow1DimIncResult:
    """Advance the finite-volume tube one explicit step.

    Internal node temperatures use the current upstream cell temperatures, so
    advective terms cancel across connected cells just as in the Modelica chain.
    """

    _require_positive("dt_s", dt_s)
    temperatures = _as_tuple("state cell_temperatures_k", state.cell_temperatures_k, parameters.cell_count)
    walls = _as_tuple("wall_temperatures_k", wall_temperatures_k, parameters.cell_count)

    inlet = float(inlet_temperature_k)
    node_temperatures = [inlet]
    next_temperatures: list[float] = []
    cell_results: list[Cell1DimInc2PortsResult] = []
    cell_parameters = parameters.cell_parameters
    for temperature, wall_temperature in zip(temperatures, walls):
        result = step_cell_1dim_inc_2ports(
            Cell1DimInc2PortsState(temperature),
            cell_parameters,
            dt_s=dt_s,
            inlet_temperature_k=inlet,
            wall_temperature_k=wall_temperature,
            mass_flow_kg_s=mass_flow_kg_s,
        )
        cell_results.append(result)
        next_temperatures.append(result.state.temperature_k)
        inlet = result.exhaust_temperature_k
        node_temperatures.append(inlet)

    wall_heat_flow = parameters.parallel_tubes * sum(result.wall_heat_flow_w for result in cell_results)
    advective_heat_flow = parameters.parallel_tubes * sum(result.advective_heat_flow_w for result in cell_results)
    energy_rate = parameters.parallel_tubes * sum(result.energy_rate_w for result in cell_results)
    mass_kg = parameters.parallel_tubes * sum(result.mass_kg for result in cell_results)
    return Flow1DimIncResult(
        state=Flow1DimIncState(tuple(next_temperatures)),
        outlet_temperature_k=node_temperatures[-1],
        node_temperatures_k=tuple(node_temperatures),
        wall_heat_flow_w=wall_heat_flow,
        advective_heat_flow_w=advective_heat_flow,
        energy_rate_w=energy_rate,
        mass_kg=mass_kg,
        cell_results=tuple(cell_results),
    )
