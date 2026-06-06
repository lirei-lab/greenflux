"""Canopy transpiration vapour mass transfer."""

from __future__ import annotations

from dataclasses import dataclass
from math import exp

from greenflux.constants import (
    AIR_SPECIFIC_HEAT_J_KG_K,
    KELVIN_OFFSET_C,
    LATENT_HEAT_WATER_J_KG,
    PSYCHROMETRIC_CONSTANT_PA_K,
)

BOUNDARY_LAYER_RESISTANCE_S_M = 275.0
AIR_DENSITY_KG_M3 = 1.23


@dataclass(frozen=True)
class CanopyTranspirationResult:
    """Outputs from the Modelica ``MV_CanopyTranspiration`` equation set."""

    mv_flow_kg_s: float
    e_kg_m2_s: float
    e_w_m2: float
    vec_kg_s_pa_m2: float
    stomatal_resistance_s_m: float
    boundary_layer_resistance_s_m: float
    radiation_resistance: float
    temperature_resistance: float
    co2_resistance: float
    vapour_pressure_deficit_resistance: float
    radiation_switch: float


def _logistic(value: float) -> float:
    if value >= 0:
        z = exp(-value)
        return 1.0 / (1.0 + z)
    z = exp(value)
    return z / (1.0 + z)


def canopy_transpiration(
    *,
    floor_area_m2: float,
    vapour_pressure_canopy_pa: float,
    vapour_pressure_air_pa: float,
    leaf_area_index: float = 1.0,
    canopy_irradiance_w_m2: float = 100.0,
    co2_ppm: float = 350.0,
    canopy_temperature_k: float = 300.0,
    water_stress: float = 1.0,
) -> CanopyTranspirationResult:
    """Port of ``Greenhouses.Flows.VapourMassTransfer.MV_CanopyTranspiration``.

    Positive mass flow means vapour moves from canopy to air, matching the
    Modelica connector orientation ``canopy (port_a) - air (port_b)``.
    """

    if floor_area_m2 < 0:
        raise ValueError("floor_area_m2 must be non-negative")
    if leaf_area_index < 0:
        raise ValueError("leaf_area_index must be non-negative")
    if canopy_irradiance_w_m2 < 0:
        raise ValueError("canopy_irradiance_w_m2 must be non-negative")
    if canopy_temperature_k <= 0:
        raise ValueError("canopy_temperature_k must be positive")
    if not 0.0 <= water_stress <= 1.0:
        raise ValueError("water_stress must be in [0, 1]")

    if floor_area_m2 == 0 or leaf_area_index == 0 or water_stress == 0.0:
        return CanopyTranspirationResult(
            mv_flow_kg_s=0.0,
            e_kg_m2_s=0.0,
            e_w_m2=0.0,
            vec_kg_s_pa_m2=0.0,
            stomatal_resistance_s_m=float("inf"),
            boundary_layer_resistance_s_m=BOUNDARY_LAYER_RESISTANCE_S_M,
            radiation_resistance=float("inf"),
            temperature_resistance=1.0,
            co2_resistance=1.0,
            vapour_pressure_deficit_resistance=1.0,
            radiation_switch=0.0,
        )

    radiation_switch = _logistic(canopy_irradiance_w_m2 - 5.0)
    c_3 = 0.5e-2 * (1.0 - radiation_switch) + 2.3e-2 * radiation_switch
    t_m = (33.6 + KELVIN_OFFSET_C) * (1.0 - radiation_switch) + (24.5 + KELVIN_OFFSET_C) * radiation_switch
    c_4 = 1.1e-11 * (1.0 - radiation_switch) + 6.1e-7 * radiation_switch
    c_5 = 5.2e-6 * (1.0 - radiation_switch) + 4.3e-6 * radiation_switch

    r_min = 82.0
    c_1 = 4.3
    c_2 = 0.54
    irradiance_per_leaf_area = canopy_irradiance_w_m2 / (2.0 * leaf_area_index)
    radiation_resistance = (irradiance_per_leaf_area + c_1) / (irradiance_per_leaf_area + c_2)
    co2_resistance = min(1.5, 1.0 + c_4 * (co2_ppm - 200.0) ** 2)
    vapour_pressure_deficit_resistance = min(
        3.8,
        1.0 + c_5 * (vapour_pressure_canopy_pa - vapour_pressure_air_pa) ** 2,
    )
    temperature_resistance = 1.0 + c_3 * (canopy_temperature_k - t_m) ** 2
    stomatal_resistance = (
        r_min
        * radiation_resistance
        * co2_resistance
        * vapour_pressure_deficit_resistance
        * temperature_resistance
    )

    vec = water_stress * (
        2.0
        * AIR_DENSITY_KG_M3
        * AIR_SPECIFIC_HEAT_J_KG_K
        * leaf_area_index
        / (
            LATENT_HEAT_WATER_J_KG
            * PSYCHROMETRIC_CONSTANT_PA_K
            * (BOUNDARY_LAYER_RESISTANCE_S_M + stomatal_resistance)
        )
    )
    mv_flow = floor_area_m2 * vec * (vapour_pressure_canopy_pa - vapour_pressure_air_pa)
    e_kg_m2_s = mv_flow / floor_area_m2 if floor_area_m2 > 0 else 0.0

    return CanopyTranspirationResult(
        mv_flow_kg_s=mv_flow,
        e_kg_m2_s=e_kg_m2_s,
        e_w_m2=e_kg_m2_s * LATENT_HEAT_WATER_J_KG,
        vec_kg_s_pa_m2=vec,
        stomatal_resistance_s_m=stomatal_resistance,
        boundary_layer_resistance_s_m=BOUNDARY_LAYER_RESISTANCE_S_M,
        radiation_resistance=radiation_resistance,
        temperature_resistance=temperature_resistance,
        co2_resistance=co2_resistance,
        vapour_pressure_deficit_resistance=vapour_pressure_deficit_resistance,
        radiation_switch=radiation_switch,
    )
