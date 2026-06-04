"""Humidity-control equipment models."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class HumidityControlOutput:
    vapour_removed_kg_m2_s: float = 0.0
    vapour_added_kg_m2_s: float = 0.0
    sensible_heat_w_m2: float = 0.0
    latent_power_w_m2: float = 0.0
    electric_power_w_m2: float = 0.0


@dataclass(frozen=True)
class Dehumidifier:
    capacity_kg_m2_s: float
    electric_power_w_per_kg_s: float = 1.2e6
    sensible_heat_fraction: float = 0.65
    latent_heat_j_kg: float = 2.45e6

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
        latent = removed * self.latent_heat_j_kg
        return HumidityControlOutput(
            vapour_removed_kg_m2_s=removed,
            sensible_heat_w_m2=electric * self.sensible_heat_fraction,
            latent_power_w_m2=latent,
            electric_power_w_m2=electric,
        )


@dataclass(frozen=True)
class FoggingSystem:
    capacity_kg_m2_s: float
    pump_power_w_per_kg_s: float = 5.0e4
    latent_heat_j_kg: float = 2.45e6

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


__all__ = ["Dehumidifier", "FoggingSystem", "HumidityControlOutput"]
