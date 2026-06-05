"""Thermal storage models for water and other incompressible fluids."""

from __future__ import annotations

from dataclasses import dataclass

from greenflux.equations.fluid_flow import WATER_CP_J_KG_K, WATER_DENSITY_KG_M3


@dataclass(frozen=True)
class StratifiedTankParameters:
    cell_count: int = 15
    volume_m3: float = 0.3
    ambient_area_m2: float = 2.0
    ambient_u_w_m2_k: float = 1.0
    resistance_power_w: float = 3000.0
    max_temperature_k: float = 273.15 + 90.0
    density_kg_m3: float = WATER_DENSITY_KG_M3
    specific_heat_j_kg_k: float = WATER_CP_J_KG_K

    @property
    def cell_heat_capacity_j_k(self) -> float:
        if self.cell_count <= 0:
            raise ValueError("cell_count must be positive")
        return self.volume_m3 / self.cell_count * self.density_kg_m3 * self.specific_heat_j_kg_k


@dataclass(frozen=True)
class StratifiedTankState:
    cell_temperatures_k: tuple[float, ...]

    @classmethod
    def linear(
        cls,
        *,
        cell_count: int,
        bottom_temperature_k: float,
        top_temperature_k: float,
    ) -> "StratifiedTankState":
        if cell_count <= 0:
            raise ValueError("cell_count must be positive")
        if cell_count == 1:
            return cls((top_temperature_k,))
        step = (top_temperature_k - bottom_temperature_k) / (cell_count - 1)
        return cls(tuple(bottom_temperature_k + index * step for index in range(cell_count)))


def step_stratified_tank(
    state: StratifiedTankState,
    parameters: StratifiedTankParameters,
    *,
    dt_s: float,
    ambient_temperature_k: float,
    resistance_on: bool = False,
    external_heat_w: tuple[float, ...] | None = None,
) -> StratifiedTankState:
    """Cell-wise tank energy balance with ambient loss and resistance heater."""

    if dt_s <= 0:
        raise ValueError("dt_s must be positive")
    if len(state.cell_temperatures_k) != parameters.cell_count:
        raise ValueError("state length must match cell_count")
    external_heat_w = external_heat_w or tuple(0.0 for _ in range(parameters.cell_count))
    if len(external_heat_w) != parameters.cell_count:
        raise ValueError("external_heat_w length must match cell_count")

    heat_capacity = parameters.cell_heat_capacity_j_k
    area_per_cell = parameters.ambient_area_m2 / parameters.cell_count
    resistance_per_cell = parameters.resistance_power_w / parameters.cell_count if resistance_on else 0.0
    next_temperatures = []
    for temperature, external in zip(state.cell_temperatures_k, external_heat_w):
        loss_w = parameters.ambient_u_w_m2_k * area_per_cell * (temperature - ambient_temperature_k)
        temperature_next = temperature + dt_s * (external + resistance_per_cell - loss_w) / heat_capacity
        if temperature_next > parameters.max_temperature_k:
            raise ValueError("maximum temperature reached in the tank")
        next_temperatures.append(max(0.0, temperature_next))
    return StratifiedTankState(tuple(next_temperatures))


__all__ = [
    "StratifiedTankParameters",
    "StratifiedTankState",
    "step_stratified_tank",
]
