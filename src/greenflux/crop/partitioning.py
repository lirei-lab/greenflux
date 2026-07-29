"""Biomass partitioning, respiration, pruning, and harvest equations."""

from __future__ import annotations

import math

from dataclasses import dataclass
from math import sqrt

from greenflux.crop._math import sigmoid
from greenflux.crop.parameters import TomatoCropParameters
from greenflux.crop.state import TomatoCropState


@dataclass(frozen=True)
class OrganGrowth:
    fruit_mg_m2_s: float
    leaf_mg_m2_s: float
    stem_mg_m2_s: float


@dataclass(frozen=True)
class OrganMaintenance:
    fruit_mg_m2_s: float
    leaf_mg_m2_s: float
    stem_mg_m2_s: float

    @property
    def total_mg_m2_s(self) -> float:
        return self.fruit_mg_m2_s + self.leaf_mg_m2_s + self.stem_mg_m2_s


def organ_growth_rates(
    state: TomatoCropState,
    *,
    temperature_c: float,
    parameters: TomatoCropParameters,
) -> OrganGrowth:
    t24 = state.temperature_24h_c
    buffer_available = sigmoid(5e-2 * (state.buffer_mg_m2 - parameters.buffer_min_mg_m2))
    h_tcan = sigmoid(0.869 * (temperature_c - 10.0)) * sigmoid(-0.5793 * (temperature_c - 34.0))
    h_t24 = sigmoid(1.1587 * (t24 - 15.0)) * sigmoid(-1.3904 * (t24 - 24.5))
    h_sum = 0.5 * (
        state.temperature_sum_c_d / 1035.0
        + sqrt(abs(state.temperature_sum_c_d / 1035.0) ** 2 + 1e-4)
    ) - 0.5 * (
        (state.temperature_sum_c_d - 1035.0) / 1035.0
        + sqrt(abs((state.temperature_sum_c_d - 1035.0) / 1035.0) ** 2 + 1e-4)
    )
    g_t24 = max(0.0, 0.047 * t24 + 0.06)

    return OrganGrowth(
        fruit_mg_m2_s=(
            buffer_available
            * h_tcan
            * h_t24
            * h_sum
            * g_t24
            * parameters.rg_fruit_mg_m2_s
        ),
        leaf_mg_m2_s=buffer_available * h_t24 * g_t24 * parameters.rg_leaf_mg_m2_s,
        stem_mg_m2_s=buffer_available * h_t24 * g_t24 * parameters.rg_stem_mg_m2_s,
    )


def growth_respiration(growth: OrganGrowth, parameters: TomatoCropParameters) -> float:
    return (
        parameters.fruit_growth_respiration * growth.fruit_mg_m2_s
        + parameters.leaf_growth_respiration * growth.leaf_mg_m2_s
        + parameters.stem_growth_respiration * growth.stem_mg_m2_s
    )


#: Maintenance-respiration regression time constant (s), c_RGR in TomatoYieldModel.mo:136.
MAINTENANCE_REGRESSION_S = 2.85e6


def _maintenance_growth_factor(
    *, max_growth_mg_m2_s: float, pool_mg_m2: float, regression_s: float
) -> float:
    """The ``1 - exp(-c_RGR * RGR)`` factor of TomatoYieldModel.mo:339-343.

    Maintenance respiration falls as a pool's relative growth rate falls: a large, slowly
    growing organ respires less per unit mass than a small, fast one. ``RGR`` is the organ's
    *potential* growth rate over its pool (``RGR_Leaf = rg_Leaf/C_Leaf`` in the source), so it
    is large for a small pool and the factor tends to 1 there.
    """

    if pool_mg_m2 <= 0.0:
        return 0.0
    return 1.0 - math.exp(-regression_s * max_growth_mg_m2_s / pool_mg_m2)


def maintenance_rates(state: TomatoCropState, parameters: TomatoCropParameters) -> OrganMaintenance:
    """Per-organ maintenance respiration (mg CH2O m-2 s-1), a sink on each pool."""

    q10 = 2.0 ** (0.1 * (state.temperature_24h_c - 25.0))

    def _rate(maintenance_s: float, max_growth_mg_m2_s: float, pool_mg_m2: float) -> float:
        return (
            q10
            * maintenance_s
            * pool_mg_m2
            * _maintenance_growth_factor(
                max_growth_mg_m2_s=max_growth_mg_m2_s,
                pool_mg_m2=pool_mg_m2,
                regression_s=MAINTENANCE_REGRESSION_S,
            )
        )

    return OrganMaintenance(
        fruit_mg_m2_s=_rate(
            parameters.fruit_maintenance_s, parameters.rg_fruit_mg_m2_s, state.fruit_mg_m2
        ),
        leaf_mg_m2_s=_rate(
            parameters.leaf_maintenance_s, parameters.rg_leaf_mg_m2_s, state.leaf_mg_m2
        ),
        stem_mg_m2_s=_rate(
            parameters.stem_maintenance_s, parameters.rg_stem_mg_m2_s, state.stem_mg_m2
        ),
    )


def leaf_pruning_rate(state: TomatoCropState, parameters: TomatoCropParameters) -> float:
    leaf_max = parameters.lai_max / parameters.specific_leaf_area_m2_mg
    leaf_delta = state.leaf_mg_m2 - leaf_max
    if parameters.modelica_leaf_pruning:
        return sigmoid(5e-5 * leaf_delta) * leaf_delta
    leaf_excess = max(0.0, leaf_delta)
    return (
        sigmoid(5e-5 * leaf_delta)
        * leaf_excess
        / parameters.leaf_pruning_time_constant_s
    )


def harvest_rate(state: TomatoCropState, parameters: TomatoCropParameters) -> float:
    return max(0.0, state.fruit_mg_m2 / parameters.harvest_time_constant_s)
