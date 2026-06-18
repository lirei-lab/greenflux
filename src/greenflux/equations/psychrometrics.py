"""Psychrometric functions ported from ``Greenhouses.Functions``."""

from __future__ import annotations

from math import exp


def saturated_vapour_pressure(temperature_c: float) -> float:
    """Saturated vapour pressure in Pa.

    Port of Modelica ``Greenhouses.Functions.SaturatedVapourPressure``:
    ``pSat = -274.36 + 877.52 * exp(0.0545 * TSat)``.
    """

    return -274.36 + 877.52 * exp(0.0545 * temperature_c)


def saturation_relaxation_flux(
    vapour_pressure_pa: float,
    saturation_vapour_pressure_pa: float,
    tau_sat_s: float,
) -> float:
    """Smooth one-directional condensation sink rate in Pa/s.

    Returns a non-negative removal rate: zero at or below saturation,
    ``(vapour_pressure_pa - saturation_vapour_pressure_pa) / tau_sat_s`` above
    it. It is C0-continuous in ``vapour_pressure_pa`` (no kink at the saturation
    crossing, unlike a hard ``min(vp, svp)``) so the adaptive IVP step
    controller does not stall when air crosses saturation.

    The ``max(0.0, ...)`` clamps the FLUX/rate — condensation is one-directional
    and never *adds* vapour — which is the physical definition of the sink, NOT
    the banned in-derivative STATE clamp (REQUIREMENTS Out-of-Scope). The caller
    computes ``saturation_vapour_pressure_pa`` and passes it in (it is never
    recomputed here from a temperature) so the explicit path and the IVP
    derivative share one ``saturated_vapour_pressure`` source (D-03).
    """

    return max(0.0, (vapour_pressure_pa - saturation_vapour_pressure_pa) / tau_sat_s)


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
