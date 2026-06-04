"""Ventilation-rate models ported from ``Greenhouses.Flows``."""

from __future__ import annotations

from dataclasses import dataclass
from math import exp, pi, sin, sqrt

GRAVITY = 9.80665


@dataclass(frozen=True)
class VentilationRates:
    f_vent_air: float
    f_vent_top: float = 0.0
    flow_reduction_factor: float = 1.0
    leakage_rate: float = 0.0


def natural_ventilation_rate_1(
    *,
    phi: float = 25 / 180 * pi,
    fr_window: float = 0.078,
    length_m: float,
    width_m: float,
    thermal_screen: bool = False,
    wind_speed_m_s: float = 0.0,
    theta_l: float = 0.0,
    theta_w: float = 0.0,
    delta_t_k: float = 10.0,
) -> VentilationRates:
    """De Jong (1990) natural ventilation rate."""

    discharge = 0.6
    beta = 1 / 283
    buoyancy = sqrt(abs(GRAVITY * beta * delta_t_k))
    height_l = max(0.0, width_m * (sin(phi) - sin(phi - theta_l)))
    height_w = max(0.0, width_m * (sin(phi) - sin(phi - theta_w)))
    f_vent_temp = discharge * length_m / 3 * buoyancy * height_l**1.5
    f_vent_temp += discharge * length_m / 3 * buoyancy * height_w**1.5
    f_vent_wind = (
        2.29e-2 * (1 - exp(-theta_l / 21.1))
        + 1.2e-3 * theta_w * exp(theta_w / 211)
    ) * length_m * width_m * wind_speed_m_s
    f_vent = 0.5 * fr_window * sqrt(f_vent_wind**2 + f_vent_temp**2)
    if thermal_screen:
        return VentilationRates(f_vent_air=0.0, f_vent_top=f_vent)
    return VentilationRates(f_vent_air=f_vent, f_vent_top=0.0)


def natural_ventilation_rate_2(
    *,
    thermal_screen: bool = False,
    discharge_coefficient: float = 0.75,
    wind_pressure_coefficient: float = 0.09,
    roof_to_floor_area_ratio: float = 0.1,
    vent_height_m: float = 0.68,
    leakage_coefficient: float = 1.5e-4,
    flow_resistance_coefficient: float = 0.0,
    screen_flow_resistance_coefficient: float = 0.0,
    screen_closure: float = 0.0,
    roof_opening: float = 0.0,
    wind_speed_m_s: float = 0.0,
    delta_t_k: float = 10.0,
    temperature_a_k: float = 293.15,
    temperature_b_k: float = 276.15,
) -> VentilationRates:
    """Boulard and Baille (1995) natural ventilation rate."""

    if not 0.0 <= roof_opening <= 1.0:
        raise ValueError("roof_opening must be in [0, 1]")
    if not 0.0 <= screen_closure <= 1.0:
        raise ValueError("screen_closure must be in [0, 1]")
    if wind_speed_m_s < 0:
        raise ValueError("wind_speed_m_s must be non-negative")
    if flow_resistance_coefficient < 0.0:
        raise ValueError("flow_resistance_coefficient must be non-negative")
    if screen_flow_resistance_coefficient < 0.0:
        raise ValueError("screen_flow_resistance_coefficient must be non-negative")
    t_mean = (temperature_a_k + temperature_b_k) / 2
    driving = abs(GRAVITY * vent_height_m / 2 * abs(delta_t_k) / t_mean + wind_pressure_coefficient * wind_speed_m_s**2)
    flow_reduction = 1.0 / sqrt(
        1.0 + flow_resistance_coefficient + screen_flow_resistance_coefficient * screen_closure**2
    )
    f_vent = roof_opening * roof_to_floor_area_ratio * discharge_coefficient / 2 * sqrt(driving) * flow_reduction
    f_leakage = max(0.25, wind_speed_m_s) * leakage_coefficient
    if thermal_screen:
        return VentilationRates(
            f_vent_air=(1 - screen_closure) * f_vent + 0.5 * f_leakage,
            f_vent_top=screen_closure * f_vent + 0.5 * f_leakage,
            flow_reduction_factor=flow_reduction,
            leakage_rate=f_leakage,
        )
    return VentilationRates(f_vent_air=f_vent + f_leakage, f_vent_top=0.0, flow_reduction_factor=flow_reduction, leakage_rate=f_leakage)


def forced_ventilation_rate(*, floor_area_m2: float, forced_flow_m3_s: float, control: float = 0.0) -> float:
    if floor_area_m2 <= 0:
        raise ValueError("floor_area_m2 must be positive")
    if not 0.0 <= control <= 1.0:
        raise ValueError("control must be in [0, 1]")
    return control * forced_flow_m3_s / floor_area_m2
