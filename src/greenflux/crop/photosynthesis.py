"""Tomato canopy photosynthesis equations."""

from __future__ import annotations

from math import exp, sqrt

from greenflux.crop.parameters import TomatoCropParameters


def canopy_net_photosynthesis(
    *,
    lai: float,
    buffer_mg_m2: float,
    par_umol_m2_s: float,
    co2_umol_mol: float,
    temperature_c: float,
    parameters: TomatoCropParameters,
) -> float:
    """Return net carbohydrate production in mg CH2O/(m2.s)."""

    lai = max(1e-6, lai)
    temperature_k = temperature_c + 273.15

    j_25_leaf_max = 210.0
    alpha = 0.385
    theta = 0.7
    e_j = 37e3
    h = 22e4
    t25 = 298.15
    rg = 8.314
    entropy = 710.0

    j_25_can_max = lai * j_25_leaf_max
    j_pot = (
        j_25_can_max
        * exp(e_j * (temperature_k - t25) / (rg * temperature_k * t25))
        * (1 + exp((entropy * t25 - h) / (rg * t25)))
        / (1 + exp((entropy * temperature_k - h) / (rg * temperature_k)))
    )
    discriminant = max(
        0.0,
        (j_pot + alpha * par_umol_m2_s) ** 2
        - 4 * theta * j_pot * alpha * par_umol_m2_s,
    )
    electron_transport = (
        j_pot + alpha * par_umol_m2_s - sqrt(discriminant)
    ) / (2 * theta)

    co2_stom = max(1e-6, 0.67 * co2_umol_mol)
    gamma = 1.7 * temperature_c / lai + 20 * 1.7 * (1 - 1 / lai)
    gamma = max(1e-6, gamma)
    gross = max(
        0.0,
        electron_transport / 4 * (co2_stom - gamma) / (co2_stom + 2 * gamma),
    )
    photorespiration = max(0.0, gross * gamma / co2_stom)
    buffer_inhibition = 1 / (
        1 + exp(5e-3 * (buffer_mg_m2 - parameters.buffer_max_mg_m2))
    )
    return parameters.photosynthesis_multiplier * 30e-3 * buffer_inhibition * max(0.0, gross - photorespiration)
