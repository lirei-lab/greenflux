"""Humidity-control equipment models."""

from __future__ import annotations

from dataclasses import dataclass

from greenflux.constants import (
    DEFAULT_DEHUMIDIFIER_ELECTRIC_POWER_W_PER_KG_S,
    DEFAULT_DEHUMIDIFIER_SENSIBLE_HEAT_FRACTION,
    DEFAULT_FOGGING_PUMP_POWER_W_PER_KG_S,
    KELVIN_OFFSET_C,
    LATENT_HEAT_WATER_J_KG,
)
from greenflux.equations.psychrometrics import saturated_vapour_pressure
from greenflux.flows.mass_transfer import vapour_condensation_flow


@dataclass(frozen=True)
class HumidityControlOutput:
    vapour_removed_kg_m2_s: float = 0.0
    vapour_added_kg_m2_s: float = 0.0
    sensible_heat_w_m2: float = 0.0
    latent_power_w_m2: float = 0.0
    electric_power_w_m2: float = 0.0


@dataclass(frozen=True)
class CondensationSurfaceOutput:
    vapour_removed_kg_m2_s: float
    surface_temperature_k: float
    surface_vapour_pressure_pa: float
    heat_exchange_coefficient_w_m2_k: float


@dataclass(frozen=True)
class CondensationSurface:
    """Dynamic surface sink for cover/screen condensation.

    The surface temperature follows a first-order response toward an
    air/outside weighted equilibrium. Vapour removal is non-negative and is
    computed from the vapour-pressure deficit between air and the surface.
    """

    enabled: bool = False
    area_fraction: float = 1.0
    air_temperature_weight: float = 0.35
    time_constant_s: float = 1800.0
    heat_exchange_base_w_m2_k: float = 2.8
    wind_heat_exchange_gain_w_m2_k_per_m_s: float = 1.2
    max_vapour_removed_kg_m2_s: float | None = None

    def __post_init__(self) -> None:
        if self.area_fraction < 0.0:
            raise ValueError("area_fraction must be non-negative")
        if not 0.0 <= self.air_temperature_weight <= 1.0:
            raise ValueError("air_temperature_weight must be in [0, 1]")
        if self.time_constant_s <= 0.0:
            raise ValueError("time_constant_s must be positive")
        if self.heat_exchange_base_w_m2_k < 0.0:
            raise ValueError("heat_exchange_base_w_m2_k must be non-negative")
        if self.wind_heat_exchange_gain_w_m2_k_per_m_s < 0.0:
            raise ValueError("wind_heat_exchange_gain_w_m2_k_per_m_s must be non-negative")
        if self.max_vapour_removed_kg_m2_s is not None and self.max_vapour_removed_kg_m2_s < 0.0:
            raise ValueError("max_vapour_removed_kg_m2_s must be non-negative")

    def step(
        self,
        *,
        surface_temperature_k: float | None,
        air_temperature_k: float,
        outside_temperature_k: float,
        vapour_pressure_air_pa: float,
        wind_speed_m_s: float,
        floor_area_m2: float,
        dt_s: float,
        exposure_fraction: float = 1.0,
    ) -> CondensationSurfaceOutput:
        if floor_area_m2 <= 0.0:
            raise ValueError("floor_area_m2 must be positive")
        if air_temperature_k <= 0.0 or outside_temperature_k <= 0.0:
            raise ValueError("temperatures must be positive")
        if surface_temperature_k is not None and surface_temperature_k <= 0.0:
            raise ValueError("surface_temperature_k must be positive")
        if vapour_pressure_air_pa < 0.0:
            raise ValueError("vapour_pressure_air_pa must be non-negative")
        if wind_speed_m_s < 0.0:
            raise ValueError("wind_speed_m_s must be non-negative")
        if dt_s <= 0.0:
            raise ValueError("dt_s must be positive")
        if not 0.0 <= exposure_fraction <= 1.0:
            raise ValueError("exposure_fraction must be in [0, 1]")

        equilibrium_k = (
            self.air_temperature_weight * air_temperature_k
            + (1.0 - self.air_temperature_weight) * outside_temperature_k
        )
        previous_k = equilibrium_k if surface_temperature_k is None else surface_temperature_k
        response = min(1.0, dt_s / self.time_constant_s)
        next_surface_k = previous_k + response * (equilibrium_k - previous_k)
        surface_vapour_pa = saturated_vapour_pressure(next_surface_k - KELVIN_OFFSET_C)
        heat_exchange = self.heat_exchange_base_w_m2_k + self.wind_heat_exchange_gain_w_m2_k_per_m_s * wind_speed_m_s
        if not self.enabled or self.area_fraction == 0.0 or exposure_fraction == 0.0:
            removed = 0.0
        else:
            flow_kg_s = vapour_condensation_flow(
                floor_area_m2=floor_area_m2 * self.area_fraction * exposure_fraction,
                vapour_pressure_air_pa=vapour_pressure_air_pa,
                vapour_pressure_surface_pa=surface_vapour_pa,
                heat_exchange_coefficient_w_m2_k=heat_exchange,
            )
            removed = flow_kg_s / floor_area_m2
            if self.max_vapour_removed_kg_m2_s is not None:
                removed = min(removed, self.max_vapour_removed_kg_m2_s)
        return CondensationSurfaceOutput(
            vapour_removed_kg_m2_s=max(0.0, removed),
            surface_temperature_k=next_surface_k,
            surface_vapour_pressure_pa=surface_vapour_pa,
            heat_exchange_coefficient_w_m2_k=heat_exchange,
        )


@dataclass(frozen=True)
class Dehumidifier:
    capacity_kg_m2_s: float
    electric_power_w_per_kg_s: float = DEFAULT_DEHUMIDIFIER_ELECTRIC_POWER_W_PER_KG_S
    sensible_heat_fraction: float = DEFAULT_DEHUMIDIFIER_SENSIBLE_HEAT_FRACTION
    latent_heat_j_kg: float = LATENT_HEAT_WATER_J_KG

    def __post_init__(self) -> None:
        if self.capacity_kg_m2_s < 0.0:
            raise ValueError("capacity_kg_m2_s must be non-negative")
        if self.electric_power_w_per_kg_s < 0.0:
            raise ValueError("electric_power_w_per_kg_s must be non-negative")
        if not 0.0 <= self.sensible_heat_fraction <= 1.0:
            raise ValueError("sensible_heat_fraction must be in [0, 1]")
        if self.latent_heat_j_kg <= 0.0:
            raise ValueError("latent_heat_j_kg must be positive")

    def output(self, *, control: float, vapour_excess_kg_m2_s: float | None = None) -> HumidityControlOutput:
        control = max(0.0, min(1.0, control))
        requested = self.capacity_kg_m2_s * control
        removed = min(requested, max(0.0, vapour_excess_kg_m2_s)) if vapour_excess_kg_m2_s is not None else requested
        electric = removed * self.electric_power_w_per_kg_s
        # Water condensing on the coil releases its latent heat wherever the coil is; only the
        # water mass drains away. For a unit inside the envelope the air therefore gains the
        # electric input AND the latent heat, so `sensible_heat_fraction` is the share of the
        # unit's TOTAL rejection that stays indoors -- not a share of the electric input alone.
        # Applying it to electric only left `latent_power_w_m2` computed, surfaced as a flux,
        # and read by no balance: 24.5 W/m2 deleted at full control.
        latent = removed * self.latent_heat_j_kg
        return HumidityControlOutput(
            vapour_removed_kg_m2_s=removed,
            sensible_heat_w_m2=(electric + latent) * self.sensible_heat_fraction,
            latent_power_w_m2=latent,
            electric_power_w_m2=electric,
        )


@dataclass(frozen=True)
class FoggingSystem:
    capacity_kg_m2_s: float
    pump_power_w_per_kg_s: float = DEFAULT_FOGGING_PUMP_POWER_W_PER_KG_S
    latent_heat_j_kg: float = LATENT_HEAT_WATER_J_KG

    def __post_init__(self) -> None:
        if self.capacity_kg_m2_s < 0.0:
            raise ValueError("capacity_kg_m2_s must be non-negative")
        if self.pump_power_w_per_kg_s < 0.0:
            raise ValueError("pump_power_w_per_kg_s must be non-negative")
        if self.latent_heat_j_kg <= 0.0:
            raise ValueError("latent_heat_j_kg must be positive")

    def output(self, control: float) -> HumidityControlOutput:
        control = max(0.0, min(1.0, control))
        added = self.capacity_kg_m2_s * control
        return HumidityControlOutput(
            vapour_added_kg_m2_s=added,
            latent_power_w_m2=-added * self.latent_heat_j_kg,
            electric_power_w_m2=added * self.pump_power_w_per_kg_s,
        )


__all__ = [
    "CondensationSurface",
    "CondensationSurfaceOutput",
    "Dehumidifier",
    "FoggingSystem",
    "HumidityControlOutput",
]
