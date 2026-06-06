"""Core greenhouse physics components."""

from __future__ import annotations

from dataclasses import dataclass

from greenflux.constants import (
    ATMOSPHERIC_PRESSURE_PA,
    DRY_AIR_GAS_CONSTANT_J_KG_K,
    KELVIN_OFFSET_C,
    WATER_VAPOUR_GAS_CONSTANT_J_KG_K,
)
from greenflux.equations.psychrometrics import relative_humidity_from_vapour_pressure


@dataclass(frozen=True, kw_only=True)
class GreenhouseAirParameters:
    """Parameters for the main greenhouse air zone."""

    floor_area_m2: float
    height_m: float = 4.0
    density_kg_m3: float = 1.2
    specific_heat_j_kg_k: float = 1000.0
    atmospheric_pressure_pa: float = ATMOSPHERIC_PRESSURE_PA
    dry_air_gas_constant_j_kg_k: float = DRY_AIR_GAS_CONSTANT_J_KG_K
    water_vapour_gas_constant_j_kg_k: float = WATER_VAPOUR_GAS_CONSTANT_J_KG_K

    @property
    def volume_m3(self) -> float:
        return self.floor_area_m2 * self.height_m

    @property
    def heat_capacity_j_k(self) -> float:
        return self.density_kg_m3 * self.specific_heat_j_kg_k * self.volume_m3


@dataclass(frozen=True)
class AirState:
    """State of the greenhouse air zone."""

    temperature_k: float
    vapour_pressure_pa: float


@dataclass(frozen=True)
class GreenhouseAir:
    """Main greenhouse air-zone energy and humidity helper.

    This mirrors the scalar energy balance in
    ``Components.Greenhouse.Air``:

    ``der(T) = (Q_flow + sum(R_Air_Glob) * A) / (rho * cp * V)``.
    """

    parameters: GreenhouseAirParameters

    def absorbed_radiation_power(self, radiation_fluxes_w_m2: list[float] | tuple[float, ...]) -> float:
        return sum(radiation_fluxes_w_m2) * self.parameters.floor_area_m2

    def temperature_derivative(
        self,
        *,
        sensible_heat_flow_w: float,
        radiation_fluxes_w_m2: list[float] | tuple[float, ...] = (),
    ) -> float:
        power_w = sensible_heat_flow_w + self.absorbed_radiation_power(radiation_fluxes_w_m2)
        return power_w / self.parameters.heat_capacity_j_k

    def step_temperature(
        self,
        temperature_k: float,
        dt_s: float,
        *,
        sensible_heat_flow_w: float,
        radiation_fluxes_w_m2: list[float] | tuple[float, ...] = (),
    ) -> float:
        return temperature_k + dt_s * self.temperature_derivative(
            sensible_heat_flow_w=sensible_heat_flow_w,
            radiation_fluxes_w_m2=radiation_fluxes_w_m2,
        )

    def humidity_ratio(self, vapour_pressure_pa: float) -> float:
        p_atm = self.parameters.atmospheric_pressure_pa
        if vapour_pressure_pa < 0:
            raise ValueError("vapour pressure must be non-negative")
        if vapour_pressure_pa >= p_atm:
            raise ValueError("vapour pressure must be below atmospheric pressure")
        return (
            vapour_pressure_pa
            * self.parameters.dry_air_gas_constant_j_kg_k
            / (p_atm - vapour_pressure_pa)
            / self.parameters.water_vapour_gas_constant_j_kg_k
        )

    def relative_humidity(self, state: AirState) -> float:
        return relative_humidity_from_vapour_pressure(
            state.temperature_k - KELVIN_OFFSET_C,
            state.vapour_pressure_pa,
        )
