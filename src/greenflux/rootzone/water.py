"""Substrate water balance for greenhouse crops."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RootZoneParameters:
    capacity_kg_m2: float
    readily_available_fraction: float = 0.45
    drainage_threshold_fraction: float = 0.95

    def __post_init__(self) -> None:
        if self.capacity_kg_m2 <= 0.0:
            raise ValueError("capacity_kg_m2 must be positive")
        if self.readily_available_fraction <= 0.0 or self.readily_available_fraction > 1.0:
            raise ValueError("readily_available_fraction must be in (0, 1]")
        if self.drainage_threshold_fraction <= 0.0 or self.drainage_threshold_fraction > 1.0:
            raise ValueError("drainage_threshold_fraction must be in (0, 1]")


@dataclass(frozen=True)
class RootZoneState:
    water_kg_m2: float


@dataclass(frozen=True)
class RootZoneStep:
    state: RootZoneState
    drainage_kg_m2: float
    water_stress: float


@dataclass(frozen=True)
class SubstrateWaterBalance:
    parameters: RootZoneParameters

    def step(
        self,
        state: RootZoneState,
        *,
        irrigation_kg_m2: float,
        transpiration_kg_m2: float,
        evaporation_kg_m2: float = 0.0,
    ) -> RootZoneStep:
        if irrigation_kg_m2 < 0.0 or transpiration_kg_m2 < 0.0 or evaporation_kg_m2 < 0.0:
            raise ValueError("water fluxes must be non-negative")
        raw_water = state.water_kg_m2 + irrigation_kg_m2 - transpiration_kg_m2 - evaporation_kg_m2
        drainage_threshold = self.parameters.capacity_kg_m2 * self.parameters.drainage_threshold_fraction
        drainage = max(0.0, raw_water - drainage_threshold)
        water = min(self.parameters.capacity_kg_m2, max(0.0, raw_water - drainage))
        readily_available = self.parameters.capacity_kg_m2 * self.parameters.readily_available_fraction
        stress = min(1.0, max(0.0, water / readily_available))
        return RootZoneStep(
            state=RootZoneState(water_kg_m2=water),
            drainage_kg_m2=drainage,
            water_stress=stress,
        )
