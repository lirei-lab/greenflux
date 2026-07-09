"""CO2 and vapour mass-transfer equations."""

from __future__ import annotations

from dataclasses import dataclass
from math import exp

from greenflux.constants import (
    CO2_PPM_TO_MG_M3,
    SECONDS_PER_HOUR,
    co2_mg_m3_to_ppm,
    kelvin_to_celsius,
)
from greenflux.equations.psychrometrics import saturated_vapour_pressure
from greenflux.flows.ventilation import natural_ventilation_rate_1, natural_ventilation_rate_2


@dataclass(frozen=True)
class CO2Air:
    """CO2 mass balance of an air volume."""

    capacity_m: float = 4.0

    def derivative(self, mc_flow_mg_m2_s: float) -> float:
        if self.capacity_m <= 0:
            raise ValueError("capacity_m must be positive")
        return mc_flow_mg_m2_s / self.capacity_m

    def step(self, concentration_mg_m3: float, mc_flow_mg_m2_s: float, dt_s: float) -> float:
        return concentration_mg_m3 + dt_s * self.derivative(mc_flow_mg_m2_s)

    @staticmethod
    def ppm(concentration_mg_m3: float) -> float:
        return co2_mg_m3_to_ppm(concentration_mg_m3)


def co2_setpoint(
    *,
    global_irradiance_w_m2: float,
    vent_opening: float,
    irradiance_max_w_m2: float = 500.0,
    vent_opening_max: float = 0.1,
    co2_max_umol_mol: float = 850.0,
    co2_min_umol_mol: float = 365.0,
) -> float:
    """CO2 setpoint in mg/m3 from radiation and vent aperture."""

    if not 0.0 <= vent_opening <= 1.0:
        raise ValueError("vent_opening must be in [0, 1]")
    f_ig = min(1.0, global_irradiance_w_m2 / irradiance_max_w_m2)
    g_uv_raw = 1 / (1 + exp(100 * (vent_opening - vent_opening_max))) * (1 - vent_opening / vent_opening_max)
    g_uv = max(0.0, min(1.0, g_uv_raw))
    co2_umol_mol = f_ig * g_uv * (co2_max_umol_mol - co2_min_umol_mol) + co2_min_umol_mol
    return co2_umol_mol * CO2_PPM_TO_MG_M3


def prescribed_co2_concentration(concentration_mg_m3: float) -> float:
    return concentration_mg_m3


def co2_ventilation2_flow(*, f_vent: float, concentration_a_mg_m3: float, concentration_b_mg_m3: float) -> float:
    return f_vent * (concentration_a_mg_m3 - concentration_b_mg_m3)


def co2_ventilation_flow(
    *,
    concentration_a_mg_m3: float,
    concentration_b_mg_m3: float,
    thermal_screen: bool = False,
    top_air: bool = False,
    screen_closure: float = 0.0,
    roof_opening: float = 0.0,
    temperature_a_k: float = 300.0,
    temperature_b_k: float = 300.0,
    wind_speed_m_s: float = 0.0,
) -> float:
    rates = natural_ventilation_rate_2(
        thermal_screen=thermal_screen,
        screen_closure=screen_closure,
        roof_opening=roof_opening,
        wind_speed_m_s=wind_speed_m_s,
        delta_t_k=temperature_a_k - temperature_b_k,
        temperature_a_k=temperature_a_k,
        temperature_b_k=temperature_b_k,
    )
    f_vent = rates.f_vent_top if (thermal_screen and top_air) else rates.f_vent_air
    return f_vent * (concentration_a_mg_m3 - concentration_b_mg_m3)


def canopy_co2_flow(mc_air_can_mg_m2_s: float) -> float:
    return mc_air_can_mg_m2_s


def fixed_co2_flow(mc_flow_mg_m2_s: float) -> float:
    return -mc_flow_mg_m2_s


def prescribed_co2_flow(*, control: float, capacity_g_m2_h: float = 27.0) -> float:
    mc_flow = control * capacity_g_m2_h / SECONDS_PER_HOUR * 1000
    return -mc_flow


def fixed_heat_flow(q_flow_w: float) -> float:
    return -q_flow_w


def prescribed_vapour_pressure(vapour_pressure_pa: float) -> float:
    return vapour_pressure_pa


def vapour_condensation_flow(
    *,
    floor_area_m2: float,
    vapour_pressure_air_pa: float,
    vapour_pressure_surface_pa: float,
    heat_exchange_coefficient_w_m2_k: float,
) -> float:
    delta_p = vapour_pressure_air_pa - vapour_pressure_surface_pa
    if delta_p <= 0:
        return 0.0
    mass_transfer_coefficient = 6.4e-9 * heat_exchange_coefficient_w_m2_k
    return floor_area_m2 * mass_transfer_coefficient * delta_p


def cover_condensation_vapour_sink_kg_m2_s(
    *,
    floor_area_m2: float,
    air_temperature_k: float,
    vapour_pressure_air_pa: float,
    outside_temperature_c: float,
    wind_speed_m_s: float,
    multiplier: float,
) -> float:
    """Per-floor-area vapour sink (kg m-2 s-1) from condensation on the lumped cover.

    Shared single source of truth for the GreenLight calibration input builders (both
    the replay path and the project-run path). The cover surface temperature is a fixed
    blend of outside and inside air; the sink is the ``vapour_condensation_flow`` across
    the air->surface vapour-pressure gap, scaled by ``multiplier``. Returns 0 for a
    non-positive multiplier (calibration disables the sink).
    """

    if multiplier <= 0.0:
        return 0.0
    air_temperature_c = kelvin_to_celsius(air_temperature_k)
    cover_temperature_c = 0.65 * outside_temperature_c + 0.35 * air_temperature_c
    surface_vapour_pressure_pa = saturated_vapour_pressure(cover_temperature_c)
    heat_exchange_coefficient_w_m2_k = 2.8 + 1.2 * max(0.0, wind_speed_m_s)
    flow_kg_s = vapour_condensation_flow(
        floor_area_m2=floor_area_m2,
        vapour_pressure_air_pa=vapour_pressure_air_pa,
        vapour_pressure_surface_pa=surface_vapour_pressure_pa,
        heat_exchange_coefficient_w_m2_k=heat_exchange_coefficient_w_m2_k,
    )
    return multiplier * flow_kg_s / floor_area_m2


def vapour_evaporation_flow(
    *,
    floor_area_m2: float,
    vapour_pressure_surface_pa: float,
    vapour_pressure_air_pa: float,
    heat_exchange_coefficient_w_m2_k: float,
    air_screen_mass_transfer_coefficient: float = 0.0,
    main_air_vapour_pressure_pa: float = 1e5,
) -> float:
    delta_p = vapour_pressure_surface_pa - vapour_pressure_air_pa
    if delta_p <= 0:
        return 0.0
    convective = 6.4e-9 * heat_exchange_coefficient_w_m2_k
    screen_limited = air_screen_mass_transfer_coefficient * (main_air_vapour_pressure_pa - vapour_pressure_surface_pa) / delta_p
    mass_transfer_coefficient = min(convective, screen_limited)
    return floor_area_m2 * mass_transfer_coefficient * delta_p


def vapour_ventilation_flow(
    *,
    floor_area_m2: float,
    vapour_pressure_a_pa: float,
    vapour_pressure_b_pa: float,
    temperature_a_k: float,
    temperature_b_k: float,
    window_length_m: float,
    window_width_m: float,
    thermal_screen: bool = False,
    top_air: bool = False,
    theta_l: float = 0.0,
    theta_w: float = 0.0,
    wind_speed_m_s: float = 0.0,
) -> float:
    rates = natural_ventilation_rate_1(
        length_m=window_length_m,
        width_m=window_width_m,
        thermal_screen=thermal_screen,
        wind_speed_m_s=wind_speed_m_s,
        theta_l=theta_l,
        theta_w=theta_w,
        delta_t_k=temperature_a_k - temperature_b_k,
    )
    f_vent = rates.f_vent_top if top_air else rates.f_vent_air
    gas_constant = 8314.0
    water_molar_mass_kg_kmol = 18.0
    if top_air:
        return floor_area_m2 * water_molar_mass_kg_kmol * f_vent / gas_constant / 283 * (
            vapour_pressure_a_pa - vapour_pressure_b_pa
        )
    return floor_area_m2 * water_molar_mass_kg_kmol * f_vent / gas_constant * (
        vapour_pressure_a_pa / temperature_a_k - vapour_pressure_b_pa / temperature_b_k
    )
