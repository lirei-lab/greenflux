"""Greenhouse component balances ported from ``Components.Greenhouse``."""

from __future__ import annotations

from dataclasses import dataclass
from math import cos, exp

from greenflux.constants import KELVIN_OFFSET_C, LATENT_HEAT_WATER_J_KG
from greenflux.equations.psychrometrics import saturated_vapour_pressure


def _sum_fluxes(fluxes_w_m2: tuple[float, ...] | list[float]) -> float:
    return float(sum(fluxes_w_m2))


@dataclass(frozen=True)
class ThermalLayer:
    """Generic layer energy balance."""

    density_kg_m3: float
    specific_heat_j_kg_k: float
    volume_m3: float

    @property
    def heat_capacity_j_k(self) -> float:
        return self.density_kg_m3 * self.specific_heat_j_kg_k * self.volume_m3

    def derivative(self, heat_flow_w: float) -> float:
        if self.heat_capacity_j_k <= 0:
            raise ValueError("heat capacity must be positive")
        return heat_flow_w / self.heat_capacity_j_k

    def step(self, temperature_k: float, heat_flow_w: float, dt_s: float) -> float:
        return temperature_k + dt_s * self.derivative(heat_flow_w)


@dataclass(frozen=True)
class AirVapourPressure:
    """Air vapour pressure state balance."""

    volume_m3: float
    temperature_k: float = 291.0
    gas_constant_j_kmol_k: float = 8314.0
    water_molar_mass_kg_mol: float = 18e-3

    @property
    def capacitance_kg_pa(self) -> float:
        return self.water_molar_mass_kg_mol * 1e3 * self.volume_m3 / (
            self.gas_constant_j_kmol_k * self.temperature_k
        )

    def derivative(self, vapour_mass_flow_kg_s: float) -> float:
        if self.capacitance_kg_pa <= 0:
            raise ValueError("vapour capacitance must be positive")
        return vapour_mass_flow_kg_s / self.capacitance_kg_pa

    def step(self, vapour_pressure_pa: float, vapour_mass_flow_kg_s: float, dt_s: float) -> float:
        return vapour_pressure_pa + dt_s * self.derivative(vapour_mass_flow_kg_s)


def surface_vapour_pressure(temperature_k: float) -> float:
    return saturated_vapour_pressure(temperature_k - KELVIN_OFFSET_C)


@dataclass(frozen=True)
class Cover:
    """Cover energy balance."""

    floor_area_m2: float
    roof_slope_rad: float
    density_kg_m3: float = 2600.0
    specific_heat_j_kg_k: float = 840.0
    thickness_m: float = 1e-3

    @property
    def volume_m3(self) -> float:
        return self.thickness_m * self.floor_area_m2 / cos(self.roof_slope_rad)

    @property
    def heat_capacity_j_k(self) -> float:
        return self.density_kg_m3 * self.specific_heat_j_kg_k * self.volume_m3

    def derivative(
        self,
        *,
        sensible_heat_flow_w: float,
        solar_radiation_w_m2: float = 0.0,
        vapour_mass_flow_kg_s: float = 0.0,
    ) -> float:
        latent_w = vapour_mass_flow_kg_s * LATENT_HEAT_WATER_J_KG
        absorbed_w = solar_radiation_w_m2 * self.floor_area_m2
        return (sensible_heat_flow_w + absorbed_w + latent_w) / self.heat_capacity_j_k


@dataclass(frozen=True)
class Floor:
    """Floor energy balance."""

    floor_area_m2: float
    density_kg_m3: float
    specific_heat_j_kg_k: float
    volume_m3: float

    @property
    def heat_capacity_j_k(self) -> float:
        return self.density_kg_m3 * self.specific_heat_j_kg_k * self.volume_m3

    def derivative(
        self,
        *,
        sensible_heat_flow_w: float,
        radiation_fluxes_w_m2: tuple[float, ...] | list[float] = (),
    ) -> float:
        absorbed_w = _sum_fluxes(radiation_fluxes_w_m2) * self.floor_area_m2
        return (sensible_heat_flow_w + absorbed_w) / self.heat_capacity_j_k


@dataclass(frozen=True)
class Canopy:
    """Canopy energy balance."""

    floor_area_m2: float
    leaf_area_index: float = 1.0
    leaf_heat_capacity_j_m2_k: float = 1200.0

    @property
    def view_factor(self) -> float:
        return 1 - exp(-0.94 * self.leaf_area_index)

    @property
    def heat_capacity_j_k(self) -> float:
        return self.leaf_heat_capacity_j_m2_k * self.leaf_area_index * self.floor_area_m2

    def derivative(
        self,
        *,
        sensible_heat_flow_w: float,
        radiation_fluxes_w_m2: tuple[float, ...] | list[float] = (),
        vapour_mass_flow_kg_s: float = 0.0,
    ) -> float:
        if self.leaf_area_index <= 0:
            raise ValueError("leaf_area_index must be positive")
        absorbed_w = _sum_fluxes(radiation_fluxes_w_m2) * self.floor_area_m2
        latent_w = vapour_mass_flow_kg_s * LATENT_HEAT_WATER_J_KG
        return (sensible_heat_flow_w + absorbed_w + latent_w) / self.heat_capacity_j_k
