"""State and rate records for crop simulations."""

from __future__ import annotations

from dataclasses import dataclass

from greenflux.crop.fruit_development import FruitDevelopmentState


@dataclass(frozen=True)
class TomatoCropState:
    buffer_mg_m2: float = 0.0
    leaf_mg_m2: float = 40e3
    stem_mg_m2: float = 30e3
    fruit_mg_m2: float = 0.0
    harvested_mg_m2: float = 0.0
    temperature_sum_c_d: float = 0.0
    temperature_24h_c: float = 20.0


@dataclass(frozen=True)
class TomatoCropRates:
    net_photosynthesis_mg_m2_s: float
    fruit_growth_mg_m2_s: float
    leaf_growth_mg_m2_s: float
    stem_growth_mg_m2_s: float
    growth_respiration_mg_m2_s: float
    fruit_maintenance_mg_m2_s: float
    leaf_maintenance_mg_m2_s: float
    stem_maintenance_mg_m2_s: float
    leaf_pruning_mg_m2_s: float
    respiration_mg_m2_s: float
    harvest_mg_m2_s: float
    co2_exchange_mg_m2_s: float


@dataclass(frozen=True)
class TomatoCropRecord:
    time_s: float
    temperature_c: float
    co2_umol_mol: float
    par_umol_m2_s: float
    lai: float
    buffer_mg_m2: float
    leaf_mg_m2: float
    stem_mg_m2: float
    fruit_mg_m2: float
    harvested_mg_m2: float
    net_photosynthesis_mg_m2_s: float
    harvest_mg_m2_s: float
    co2_exchange_mg_m2_s: float


@dataclass(frozen=True)
class TomatoStagedCropState:
    buffer_mg_m2: float
    leaf_mg_m2: float
    stem_mg_m2: float
    fruit: FruitDevelopmentState
    harvested_mg_m2: float = 0.0
    temperature_sum_c_d: float = 0.0
    temperature_24h_c: float = 20.0

    @classmethod
    def initial(cls, *, n_dev: int = 50) -> "TomatoStagedCropState":
        return cls(
            buffer_mg_m2=0.0,
            leaf_mg_m2=40e3,
            stem_mg_m2=30e3,
            fruit=FruitDevelopmentState.zeros(n_dev),
        )
