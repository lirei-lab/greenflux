"""Modelica ``Greenhouses.Functions`` ports."""

from __future__ import annotations

from enum import Enum
from math import cos, exp, pi, sin

from greenflux.equations.psychrometrics import (
    derivative_saturated_vapour_pressure,
    saturated_vapour_pressure,
    water_vapour_pressure,
)


class Discretization(Enum):
    """Port of ``Greenhouses.Functions.Enumerations.Discretizations``."""

    CENTR_DIFF = "centr_diff"
    CENTR_DIFF_ALLOW_FLOW_REVERSAL = "centr_diff_AllowFlowReversal"
    UPWIND = "upwind"
    UPWIND_ALLOW_FLOW_REVERSAL = "upwind_AllowFlowReversal"
    UPWIND_SMOOTH = "upwind_smooth"


class PressureDrop(Enum):
    """Port of ``Greenhouses.Functions.Enumerations.PressureDrops``."""

    USER_DEFINED = "UD"
    ORC_NEXT_HP = "ORCnextHP"
    ORC_NEXT_LP = "ORCnextLP"


def multilayer_tau_rho(tau_1: float, tau_2: float, rho_1: float, rho_2: float) -> tuple[float, float]:
    """Transmission and reflection coefficient of a double layer."""

    denominator = 1.0 - rho_1 * rho_2
    if denominator == 0:
        raise ZeroDivisionError("1 - rho_1 * rho_2 must be non-zero")
    tau_12 = tau_1 * tau_2 / denominator
    rho_12 = rho_1 + tau_1**2 * rho_2 / denominator
    return tau_12, rho_12


def transition_factor(start: float = 0.25, stop: float = 0.75, position: float = 0.0, order: int = 2) -> float:
    """Smooth transition factor ported from ``transition_factor.mo``."""

    if order < 0:
        raise ValueError("order must be non-negative")
    if start >= stop:
        raise ValueError("start must be smaller than stop")

    if position < start:
        return 0.0
    if position > stop:
        return 1.0

    a_map = (-1 / 2, -2 / pi, -3 / 4, -8 / pi)
    b_map = (1 / 2, 1 / 2, 1 / 2, 1 / 2)
    delta_x = stop - start
    x_t = start + 0.5 * delta_x
    phi = (position - x_t) / delta_x * pi

    if order <= 2:
        a = a_map[order]
        b = b_map[order]
        if order == 0:
            inner = a * sin(phi) + b
        elif order == 1:
            inner = a * (0.5 * cos(phi) * sin(phi) + 0.5 * phi) + b
        else:
            inner = a * (1 / 3 * cos(phi) ** 2 * sin(phi) + 2 / 3 * sin(phi)) + b
        return 1.0 - inner

    # Higher-order branch: generalized logistic function used by the Modelica code.
    lower = 0.0
    upper = 1.0
    growth_rate = 8.0
    nu = 1.0
    q = nu
    midpoint = nu
    x_start = -2.0
    x_end = 4.0
    factor = (x_end - x_start) / (stop - start)
    x = x_start + (position - start) * factor
    return lower + (upper - lower) / (1 + q * exp(-growth_rate * (x - midpoint))) ** (1 / nu)


def transition_factor_alt(
    switch: float = 0.5,
    trans: float | None = None,
    position: float = 0.0,
    order: int = 2,
) -> float:
    """Alternative transition definition centered on ``switch``."""

    if trans is None:
        trans = 0.05 * switch
    return transition_factor(
        start=switch - 0.5 * trans,
        stop=switch + 0.5 * trans,
        position=position,
        order=order,
    )


def pressure_drop_correlation_hp(m_flow: float) -> float:
    """High-pressure test-rig pressure drop correlation."""

    return 11857.8 * m_flow + 77609.9 * m_flow**2


def pressure_drop_correlation_lp(m_flow: float) -> float:
    """Low-pressure test-rig pressure drop correlation."""

    return 38453.9 * m_flow + 23282.7 * m_flow**2


__all__ = [
    "Discretization",
    "PressureDrop",
    "derivative_saturated_vapour_pressure",
    "multilayer_tau_rho",
    "pressure_drop_correlation_hp",
    "pressure_drop_correlation_lp",
    "saturated_vapour_pressure",
    "transition_factor",
    "transition_factor_alt",
    "water_vapour_pressure",
]
