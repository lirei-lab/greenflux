"""Fruit development stages for the tomato crop model."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from greenflux.crop._math import sigmoid

FloatArray = NDArray[np.float64]


@dataclass(frozen=True)
class FruitDevelopmentParameters:
    n_dev: int = 50
    max_fruit_weight_mg: float = 1e4
    max_fruit_set_flow_mg_m2_s: float = 0.05
    fruit_set_intercept_s: float = -1.71e-7
    fruit_set_temperature_s_c: float = 7.31e-7
    development_intercept_s: float = -7.64e-9
    development_temperature_s_c: float = 1.16e-8


@dataclass(frozen=True)
class FruitDevelopmentState:
    fruit_count_m2: FloatArray
    fruit_biomass_mg_m2: FloatArray
    potential_stage_one_mg: float = 0.0

    @classmethod
    def zeros(cls, n_dev: int) -> "FruitDevelopmentState":
        return cls(
            fruit_count_m2=np.zeros(n_dev, dtype=float),
            fruit_biomass_mg_m2=np.zeros(n_dev, dtype=float),
            potential_stage_one_mg=0.0,
        )


@dataclass(frozen=True)
class FruitDevelopmentRates:
    fruit_set_m2_s: float
    fruit_set_carbon_mg_m2_s: float
    stage_carbon_input_mg_m2_s: FloatArray
    stage_carbon_output_mg_m2_s: FloatArray
    stage_count_output_m2_s: FloatArray
    potential_growth_mg_fruit_d: FloatArray
    relative_growth_s: FloatArray
    maintenance_mg_m2_s: FloatArray
    harvest_mg_m2_s: float
    development_rate_s: float

    @property
    def total_maintenance_mg_m2_s(self) -> float:
        return float(np.sum(self.maintenance_mg_m2_s))


def plant_density_ramp(
    time_s: float,
    *,
    offset_m2: float = 2.5,
    height_m2: float = 1.0,
    start_s: float = 2_678_400.0,
    duration_s: float = 5_356_800.0,
) -> float:
    """Modelica ramp used by ``TomatoYieldModel`` for plant density."""

    if duration_s <= 0:
        return offset_m2 + height_m2
    fraction = min(1.0, max(0.0, (time_s - start_s) / duration_s))
    return offset_m2 + height_m2 * fraction


def fruit_growth_curve(
    *,
    temperature_24h_c: float,
    parameters: FruitDevelopmentParameters,
) -> tuple[FloatArray, FloatArray, float]:
    n_dev = parameters.n_dev
    r_dev = max(1e-12, parameters.development_intercept_s + parameters.development_temperature_s_c * temperature_24h_c)
    fruit_growth_period_d = 1.0 / (r_dev * 86400.0)
    peak_time_d = -4.93 + 0.548 * fruit_growth_period_d
    steepness_d = 1.0 / (2.44 + 0.403 * peak_time_d)
    stage_time_d = ((np.arange(n_dev, dtype=float) + 0.5) / n_dev) * fruit_growth_period_d
    growth_mg_fruit_d = (
        parameters.max_fruit_weight_mg
        * np.exp(-np.exp(-steepness_d * (stage_time_d - peak_time_d)))
        * steepness_d
        * np.exp(-steepness_d * (stage_time_d - peak_time_d))
    )
    relative_growth_s = growth_mg_fruit_d / parameters.max_fruit_weight_mg / 86400.0
    return growth_mg_fruit_d, relative_growth_s, r_dev


def fruit_development_rates(
    state: FruitDevelopmentState,
    *,
    fruit_growth_supply_mg_m2_s: float,
    temperature_24h_c: float,
    temperature_sum_c_d: float,
    plant_density_m2: float,
    maintenance_q10: float,
    fruit_maintenance_s: float,
    maintenance_regression_s: float = 2.85e6,
    parameters: FruitDevelopmentParameters = FruitDevelopmentParameters(),
) -> FruitDevelopmentRates:
    n_dev = parameters.n_dev
    if state.fruit_count_m2.shape != (n_dev,) or state.fruit_biomass_mg_m2.shape != (n_dev,):
        raise ValueError("fruit state arrays must have length n_dev")

    growth_curve, relative_growth, r_dev = fruit_growth_curve(
        temperature_24h_c=temperature_24h_c,
        parameters=parameters,
    )
    first_stage_max = max(
        0.0,
        plant_density_m2
        * (
            parameters.fruit_set_intercept_s
            + parameters.fruit_set_temperature_s_c * temperature_24h_c
        ),
    )
    fruit_set = (
        sigmoid(58.9 * (fruit_growth_supply_mg_m2_s - parameters.max_fruit_set_flow_mg_m2_s))
        * first_stage_max
    )
    fruit_set_carbon = min(max(0.0, fruit_growth_supply_mg_m2_s), state.potential_stage_one_mg * fruit_set)

    count_output = np.zeros(n_dev, dtype=float)
    carbon_output = np.zeros(n_dev, dtype=float)
    if n_dev > 1:
        gate = sigmoid(5e-2 * temperature_sum_c_d)
        count_output[:-1] = r_dev * n_dev * gate * state.fruit_count_m2[:-1]
    carbon_output[:] = r_dev * n_dev * state.fruit_biomass_mg_m2

    stage_input = np.zeros(n_dev, dtype=float)
    stage_input[0] = fruit_set_carbon
    residual_supply = max(0.0, fruit_growth_supply_mg_m2_s - fruit_set_carbon)
    weights = state.fruit_count_m2 * growth_curve
    if n_dev > 1:
        denominator = float(np.sum(weights[1:])) + 1e-9
        stage_input[1:] = weights[1:] / denominator * residual_supply

    maintenance = (
        fruit_maintenance_s
        * maintenance_q10
        * state.fruit_biomass_mg_m2
        * (1.0 - np.exp(-maintenance_regression_s * relative_growth))
    )

    return FruitDevelopmentRates(
        fruit_set_m2_s=float(fruit_set),
        fruit_set_carbon_mg_m2_s=float(fruit_set_carbon),
        stage_carbon_input_mg_m2_s=stage_input,
        stage_carbon_output_mg_m2_s=carbon_output,
        stage_count_output_m2_s=count_output,
        potential_growth_mg_fruit_d=growth_curve,
        relative_growth_s=relative_growth,
        maintenance_mg_m2_s=maintenance,
        harvest_mg_m2_s=float(carbon_output[-1]),
        development_rate_s=float(r_dev),
    )


def step_fruit_development(
    state: FruitDevelopmentState,
    rates: FruitDevelopmentRates,
    *,
    dt_s: float,
) -> FruitDevelopmentState:
    if dt_s <= 0:
        raise ValueError("dt_s must be positive")

    n_dev = len(state.fruit_count_m2)
    count_next = state.fruit_count_m2.copy()
    biomass_next = state.fruit_biomass_mg_m2.copy()

    count_next[0] += dt_s * (rates.fruit_set_m2_s - rates.stage_count_output_m2_s[0])
    biomass_next[0] += dt_s * (
        rates.stage_carbon_input_mg_m2_s[0]
        - rates.stage_carbon_output_mg_m2_s[0]
        - rates.maintenance_mg_m2_s[0]
    )
    for index in range(1, n_dev):
        count_next[index] += dt_s * (
            rates.stage_count_output_m2_s[index - 1]
            - rates.stage_count_output_m2_s[index]
        )
        biomass_next[index] += dt_s * (
            rates.stage_carbon_input_mg_m2_s[index]
            + rates.stage_carbon_output_mg_m2_s[index - 1]
            - rates.stage_carbon_output_mg_m2_s[index]
            - rates.maintenance_mg_m2_s[index]
        )

    potential_next = state.potential_stage_one_mg + dt_s * rates.potential_growth_mg_fruit_d[0] / 86400.0
    return FruitDevelopmentState(
        fruit_count_m2=np.maximum(0.0, count_next),
        fruit_biomass_mg_m2=np.maximum(0.0, biomass_next),
        potential_stage_one_mg=max(0.0, potential_next),
    )
