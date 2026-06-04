"""Parameter sets for crop models."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TomatoCropParameters:
    lai_max: float = 2.7
    photosynthesis_multiplier: float = 1.0
    buffer_max_mg_m2: float = 20e3
    buffer_min_mg_m2: float = 1e3
    lai_initial: float = 1.06
    leaf_initial_mg_m2: float = 40e3
    stem_initial_mg_m2: float = 30e3
    fruit_initial_mg_m2: float = 0.0
    specific_leaf_area_m2_mg: float = 2.66e-5
    rg_fruit_mg_m2_s: float = 0.328
    rg_leaf_mg_m2_s: float = 0.095
    rg_stem_mg_m2_s: float = 0.074
    fruit_growth_respiration: float = 0.27
    leaf_growth_respiration: float = 0.28
    stem_growth_respiration: float = 0.30
    fruit_maintenance_s: float = 1.16e-7
    leaf_maintenance_s: float = 3.47e-7
    stem_maintenance_s: float = 1.47e-7
    harvest_time_constant_s: float = 28 * 86400.0
    leaf_pruning_time_constant_s: float = 3600.0
    modelica_leaf_pruning: bool = False
