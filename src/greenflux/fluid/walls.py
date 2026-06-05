"""Discretized wall models for fluid-connected equipment."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from greenflux.fluid._validation import as_tuple, require_positive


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
        require_positive("external_area_m2", self.external_area_m2)
        require_positive("internal_area_m2", self.internal_area_m2)
        require_positive("wall_mass_kg", self.wall_mass_kg)
        require_positive("specific_heat_j_kg_k", self.specific_heat_j_kg_k)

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

    require_positive("dt_s", dt_s)
    temperatures = as_tuple("state temperatures", state.temperatures_k, parameters.cell_count)
    internal_flux = as_tuple("internal_heat_flux_w_m2", internal_heat_flux_w_m2, parameters.cell_count)
    external_flux = as_tuple("external_heat_flux_w_m2", external_heat_flux_w_m2, parameters.cell_count)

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


__all__ = [
    "MetalWallParameters",
    "MetalWallResult",
    "MetalWallState",
    "step_metal_wall",
]
