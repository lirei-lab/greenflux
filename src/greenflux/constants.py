"""Shared physical constants and unit-conversion helpers."""

from __future__ import annotations

KELVIN_OFFSET_C = 273.15
SECONDS_PER_HOUR = 3600.0
SECONDS_PER_DAY = 86400.0
JOULES_PER_KWH = 3.6e6

ATMOSPHERIC_PRESSURE_PA = 101325.0
REFERENCE_PRESSURE_PA = 1.0e5
DRY_AIR_GAS_CONSTANT_J_KG_K = 287.0
WATER_VAPOUR_GAS_CONSTANT_J_KG_K = 461.5
UNIVERSAL_GAS_CONSTANT_J_KMOL_K = 8314.0
WATER_MOLAR_MASS_KG_KMOL = 18.0
WATER_MOLAR_MASS_KG_MOL = 18.0e-3
GRAVITY_M_S2 = 9.80665

DRY_AIR_DENSITY_KG_M3 = 1.2
AIR_SPECIFIC_HEAT_J_KG_K = 1005.0
LATENT_HEAT_WATER_J_KG = 2.45e6
PSYCHROMETRIC_CONSTANT_PA_K = 65.8

STANDARD_OUTDOOR_CO2_PPM = 400.0
CO2_PPM_TO_MG_M3 = 1.94

DEFAULT_DEHUMIDIFIER_ELECTRIC_POWER_W_PER_KG_S = 1.2e6
DEFAULT_DEHUMIDIFIER_SENSIBLE_HEAT_FRACTION = 0.65
DEFAULT_FOGGING_PUMP_POWER_W_PER_KG_S = 5.0e4
DEFAULT_LATENT_HUMIDITY_CAPACITY_KG_M2_S = 5.0e-6


def celsius_to_kelvin(temperature_c: float) -> float:
    return temperature_c + KELVIN_OFFSET_C


def kelvin_to_celsius(temperature_k: float) -> float:
    return temperature_k - KELVIN_OFFSET_C


def co2_ppm_to_mg_m3(co2_ppm: float) -> float:
    return co2_ppm * CO2_PPM_TO_MG_M3


def co2_mg_m3_to_ppm(co2_mg_m3: float) -> float:
    return co2_mg_m3 / CO2_PPM_TO_MG_M3


def clamp(value: float, lower: float, upper: float) -> float:
    """Bound ``value`` to ``[lower, upper]``.

    Lives here rather than in controls or crop because it was defined identically in
    both, and constants is the leaf every layer may import. This is not a
    ``*_clipping_*`` conservation guard on a state -- it bounds control fractions and
    dimensionless crop factors, where the bound is the definition of the quantity.
    """

    return max(lower, min(upper, value))


__all__ = [
    "AIR_SPECIFIC_HEAT_J_KG_K",
    "ATMOSPHERIC_PRESSURE_PA",
    "CO2_PPM_TO_MG_M3",
    "DEFAULT_DEHUMIDIFIER_ELECTRIC_POWER_W_PER_KG_S",
    "DEFAULT_DEHUMIDIFIER_SENSIBLE_HEAT_FRACTION",
    "DEFAULT_FOGGING_PUMP_POWER_W_PER_KG_S",
    "DEFAULT_LATENT_HUMIDITY_CAPACITY_KG_M2_S",
    "DRY_AIR_DENSITY_KG_M3",
    "DRY_AIR_GAS_CONSTANT_J_KG_K",
    "GRAVITY_M_S2",
    "JOULES_PER_KWH",
    "KELVIN_OFFSET_C",
    "LATENT_HEAT_WATER_J_KG",
    "PSYCHROMETRIC_CONSTANT_PA_K",
    "REFERENCE_PRESSURE_PA",
    "SECONDS_PER_DAY",
    "SECONDS_PER_HOUR",
    "STANDARD_OUTDOOR_CO2_PPM",
    "UNIVERSAL_GAS_CONSTANT_J_KMOL_K",
    "WATER_MOLAR_MASS_KG_KMOL",
    "WATER_MOLAR_MASS_KG_MOL",
    "WATER_VAPOUR_GAS_CONSTANT_J_KG_K",
    "celsius_to_kelvin",
    "clamp",
    "co2_mg_m3_to_ppm",
    "co2_ppm_to_mg_m3",
    "kelvin_to_celsius",
]
