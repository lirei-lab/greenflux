"""Detailed HVAC helper models ported from greenhouse Modelica components."""

from __future__ import annotations

from dataclasses import dataclass

from greenflux.equations.fluid_flow import WATER_CP_J_KG_K, WATER_DENSITY_KG_M3


@dataclass(frozen=True)
class ConsoClimHeatPumpParameters:
    cop_nominal: float = 3.9505
    condenser_heat_nominal_w: float = 10.02
    evaporator_supply_nominal_k: float = 7.0
    condenser_exhaust_nominal_k: float = 35.0
    c0: float = 0.949
    c1: float = -8.05
    c2: float = 111.09
    d0: float = 0.968
    d1: float = 0.0226
    d2: float = -0.0063
    k1: float = 0.0
    k2: float = 0.67
    cycling_a: float = 0.7701
    cycling_b: float = 0.2299
    variable_compressor_speed: bool = False


@dataclass(frozen=True)
class ConsoClimHeatPumpResult:
    compressor_power_w: float
    condenser_heat_w: float
    evaporator_heat_w: float
    cop: float
    full_load_power_w: float
    full_load_heat_w: float
    part_load_ratio: float


def consoclim_heat_pump(
    *,
    power_set_w: float,
    evaporator_supply_temperature_k: float,
    condenser_exhaust_temperature_k: float,
    on: bool = True,
    parameters: ConsoClimHeatPumpParameters = ConsoClimHeatPumpParameters(),
) -> ConsoClimHeatPumpResult:
    """Algebraic ConsoClim performance map from ``HeatPump_ConsoClim.mo``."""

    if not on or power_set_w <= 0:
        return ConsoClimHeatPumpResult(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    if parameters.cop_nominal <= 0:
        raise ValueError("cop_nominal must be positive")

    delta_t = (
        evaporator_supply_temperature_k / condenser_exhaust_temperature_k
        - parameters.evaporator_supply_nominal_k / parameters.condenser_exhaust_nominal_k
    )
    eirft = parameters.c0 + parameters.c1 * delta_t + parameters.c2 * delta_t**2
    if eirft <= 0:
        raise ValueError("EIRFT must be positive")
    cop_full_load = parameters.cop_nominal / eirft
    capft = (
        parameters.d0
        + parameters.d1 * (evaporator_supply_temperature_k - parameters.evaporator_supply_nominal_k)
        + parameters.d2 * (condenser_exhaust_temperature_k - parameters.condenser_exhaust_nominal_k)
    )
    full_load_heat = max(0.0, capft * parameters.condenser_heat_nominal_w)
    if full_load_heat <= 0:
        return ConsoClimHeatPumpResult(0.0, 0.0, 0.0, 0.0, 0.0, full_load_heat, 0.0)
    full_load_power = full_load_heat / cop_full_load

    power = min(power_set_w, full_load_power)
    if parameters.variable_compressor_speed:
        plr_30 = 0.3
        eirfplr_30 = parameters.k1 + (parameters.k2 - parameters.k1) * plr_30 + (1 - parameters.k2) * plr_30**2
        power_30 = parameters.condenser_heat_nominal_w / parameters.cop_nominal * eirft * capft * eirfplr_30
        heat_30 = plr_30 * full_load_heat
        cop_30 = heat_30 / power_30 if power_30 > 0 else cop_full_load
        if power >= power_30:
            eirfplr = power / full_load_power
            heat = (
                0.017575812
                + 1.36394 * eirfplr
                - 0.531124 * eirfplr**2
                + 0.1495 * eirfplr**3
            ) * full_load_heat
        else:
            heat = max(0.0, (power * cop_30 - parameters.cycling_b * full_load_heat * 0.3) / parameters.cycling_a)
    else:
        heat = max(0.0, (power * cop_full_load - parameters.cycling_b * full_load_heat) / parameters.cycling_a)

    cop = heat / power if power > 0 else 0.0
    return ConsoClimHeatPumpResult(
        compressor_power_w=power,
        condenser_heat_w=heat,
        evaporator_heat_w=max(0.0, heat - power),
        cop=cop,
        full_load_power_w=full_load_power,
        full_load_heat_w=full_load_heat,
        part_load_ratio=min(1.0, heat / full_load_heat) if full_load_heat > 0 else 0.0,
    )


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
