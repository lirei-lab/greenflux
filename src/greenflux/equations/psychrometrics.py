"""Psychrometric functions ported from ``Greenhouses.Functions``."""

from __future__ import annotations

from math import exp


def saturated_vapour_pressure(temperature_c: float) -> float:
    """Saturated vapour pressure in Pa.

    Port of Modelica ``Greenhouses.Functions.SaturatedVapourPressure``:
    ``pSat = -274.36 + 877.52 * exp(0.0545 * TSat)``.
    """

    return -274.36 + 877.52 * exp(0.0545 * temperature_c)


def derivative_saturated_vapour_pressure(temperature_c: float) -> float:
    """Derivative of saturated vapour pressure with respect to temperature.

    Port of ``Greenhouses.Functions.DerivativeSaturatedVapourPressure``.
    Returns Pa/K.
    """

    return 47.82 * exp(0.0545 * temperature_c)


def water_vapour_pressure(temperature_c: float, relative_humidity_percent: float) -> float:
    """Water vapour pressure in Pa from temperature and RH percent."""

    return relative_humidity_percent / 100.0 * saturated_vapour_pressure(temperature_c)


def relative_humidity_from_vapour_pressure(temperature_c: float, vapour_pressure_pa: float) -> float:
    """Relative humidity as a fraction from vapour pressure and temperature."""

    p_sat = saturated_vapour_pressure(temperature_c)
    if p_sat <= 0:
        raise ValueError("saturated vapour pressure must be positive")
    return vapour_pressure_pa / p_sat
