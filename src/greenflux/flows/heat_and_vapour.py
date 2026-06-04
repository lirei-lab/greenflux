"""Coupled heat and vapour-transfer wrappers.

Ports of ``Greenhouses.Flows.HeatAndVapourTransfer`` that compose the scalar
heat-transfer, vapour-transfer, and ventilation equations exposed by this
package.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import cos, exp, sqrt

from greenflux.flows.mass_transfer import vapour_condensation_flow
from greenflux.flows.ventilation import forced_ventilation_rate, natural_ventilation_rate_2

AIR_CP_J_KG_K = 1005.0
AIR_DENSITY_KG_M3 = 1.2
DRY_AIR_GAS_CONSTANT_J_KG_K = 287.0
GRAVITY_M_S2 = 9.80665
REFERENCE_PRESSURE_PA = 1e5
UNIVERSAL_GAS_CONSTANT_J_KMOL_K = 8314.0
WATER_MOLAR_MASS_KG_KMOL = 18.0
HEAT_TO_VAPOUR_COEFFICIENT = 6.4e-9


@dataclass(frozen=True)
class AirThroughScreenResult:
    """Coupled exchange from the main air compartment to top air."""

    heat_flow_w: float
    vapour_mass_flow_kg_s: float
    heat_exchange_coefficient_w_m2_k: float
    vapour_mass_transfer_coefficient_kg_s_pa_m2: float
    air_exchange_rate_m3_m2_s: float


@dataclass(frozen=True)
class ConvectionCondensationResult:
    """Coupled convection and non-negative condensation flow."""

    heat_flow_w: float
    vapour_mass_flow_kg_s: float
    heat_exchange_coefficient_w_m2_k: float
    vapour_mass_transfer_coefficient_kg_s_pa_m2: float


@dataclass(frozen=True)
class ConvectionEvaporationResult:
    """Coupled convection and non-negative evaporation flow."""

    heat_flow_w: float
    vapour_mass_flow_kg_s: float
    heat_exchange_coefficient_w_m2_k: float
    vapour_mass_transfer_coefficient_kg_s_pa_m2: float


@dataclass(frozen=True)
class VentilationResult:
    """Coupled heat and vapour flow caused by natural plus forced ventilation."""

    heat_flow_w: float
    vapour_mass_flow_kg_s: float
    heat_exchange_coefficient_w_m2_k: float
    natural_air_exchange_rate_m3_m2_s: float
    forced_air_exchange_rate_m3_m2_s: float
    total_air_exchange_rate_m3_m2_s: float
    flow_reduction_factor: float = 1.0
    leakage_exchange_rate_m3_m2_s: float = 0.0


def _require_positive(name: str, value: float) -> None:
    if value <= 0:
        raise ValueError(f"{name} must be positive")


def _require_non_negative(name: str, value: float) -> None:
    if value < 0:
        raise ValueError(f"{name} must be non-negative")


def _require_fraction(name: str, value: float) -> None:
    if not 0.0 <= value <= 1.0:
        raise ValueError(f"{name} must be in [0, 1]")


def _dry_air_density_kg_m3(temperature_k: float) -> float:
    _require_positive("temperature_k", temperature_k)
    return REFERENCE_PRESSURE_PA / (DRY_AIR_GAS_CONSTANT_J_KG_K * temperature_k)


def air_through_screen_air_exchange_rate(
    *,
    screen_closure: float,
    screen_width_m: float,
    flow_coefficient_m3_m2_s_k066: float,
    temperature_a_k: float,
    temperature_b_k: float,
) -> float:
    """Return ``f_AirTop`` from ``HeatAndVapourTransfer.AirThroughScreen``."""

    _require_fraction("screen_closure", screen_closure)
    _require_positive("screen_width_m", screen_width_m)
    _require_non_negative("flow_coefficient_m3_m2_s_k066", flow_coefficient_m3_m2_s_k066)
    rho_air = _dry_air_density_kg_m3(temperature_a_k)
    rho_top = _dry_air_density_kg_m3(temperature_b_k)
    rho_mean = 0.5 * (rho_air + rho_top)
    delta_t_k = temperature_a_k - temperature_b_k

    fabric_exchange = screen_closure * flow_coefficient_m3_m2_s_k066 * max(1e-9, abs(delta_t_k)) ** 0.66
    crack_pressure = max(
        1e-9,
        0.5
        * rho_mean
        * screen_width_m
        * (1.0 - screen_closure)
        * GRAVITY_M_S2
        * max(1e-9, abs(rho_air - rho_top)),
    )
    crack_exchange = (1.0 - screen_closure) * sqrt(crack_pressure) / rho_mean
    return fabric_exchange + crack_exchange


def air_through_screen(
    *,
    floor_area_m2: float,
    screen_closure: float,
    screen_width_m: float,
    flow_coefficient_m3_m2_s_k066: float,
    temperature_a_k: float,
    temperature_b_k: float,
    vapour_pressure_a_pa: float,
    vapour_pressure_b_pa: float,
) -> AirThroughScreenResult:
    """Heat and vapour exchange through a thermal screen."""

    _require_positive("floor_area_m2", floor_area_m2)
    _require_non_negative("vapour_pressure_a_pa", vapour_pressure_a_pa)
    _require_non_negative("vapour_pressure_b_pa", vapour_pressure_b_pa)
    air_exchange_rate = air_through_screen_air_exchange_rate(
        screen_closure=screen_closure,
        screen_width_m=screen_width_m,
        flow_coefficient_m3_m2_s_k066=flow_coefficient_m3_m2_s_k066,
        temperature_a_k=temperature_a_k,
        temperature_b_k=temperature_b_k,
    )
    heat_exchange_coefficient = _dry_air_density_kg_m3(temperature_a_k) * AIR_CP_J_KG_K * air_exchange_rate
    vapour_mass_transfer_coefficient = (
        WATER_MOLAR_MASS_KG_KMOL
        * air_exchange_rate
        / UNIVERSAL_GAS_CONSTANT_J_KMOL_K
        / DRY_AIR_GAS_CONSTANT_J_KG_K
    )
    return AirThroughScreenResult(
        heat_flow_w=floor_area_m2 * heat_exchange_coefficient * (temperature_a_k - temperature_b_k),
        vapour_mass_flow_kg_s=floor_area_m2
        * vapour_mass_transfer_coefficient
        * (vapour_pressure_a_pa - vapour_pressure_b_pa),
        heat_exchange_coefficient_w_m2_k=heat_exchange_coefficient,
        vapour_mass_transfer_coefficient_kg_s_pa_m2=vapour_mass_transfer_coefficient,
        air_exchange_rate_m3_m2_s=air_exchange_rate,
    )


def convection_condensation_heat_exchange_coefficient(
    *,
    temperature_a_k: float,
    temperature_b_k: float,
    surface_slope_rad: float,
    floor: bool = False,
    thermal_screen: bool = False,
    air_cover: bool = True,
    top_air: bool = False,
    screen_closure: float = 0.0,
    switch_slope: float = 11.0,
) -> float:
    """Return ``HEC_ab`` for ``HeatAndVapourTransfer.Convection_Condensation``."""

    _require_positive("temperature_a_k", temperature_a_k)
    _require_positive("temperature_b_k", temperature_b_k)
    _require_fraction("screen_closure", screen_closure)
    delta_t_k = temperature_a_k - temperature_b_k
    if floor:
        upward = 1 / (1 + exp(-switch_slope * delta_t_k)) * 1.7 * abs(delta_t_k) ** 0.33
        downward = 1 / (1 + exp(switch_slope * delta_t_k)) * 1.3 * abs(delta_t_k) ** 0.25
        return upward + downward

    cos_phi = cos(surface_slope_rad)
    if cos_phi <= 0:
        raise ValueError("surface_slope_rad must have a positive cosine")
    base = 1.7 * max(1e-9, abs(delta_t_k)) ** 0.33
    if thermal_screen:
        if air_cover:
            multiplier = screen_closure if top_air else 1.0 - screen_closure
            return multiplier * base * cos_phi ** (-0.66)
        return screen_closure * base
    return base * cos_phi ** (-0.66)


def convection_condensation(
    *,
    floor_area_m2: float,
    temperature_a_k: float,
    temperature_b_k: float,
    vapour_pressure_a_pa: float,
    vapour_pressure_b_pa: float,
    surface_slope_rad: float = 0.0,
    floor: bool = False,
    thermal_screen: bool = False,
    air_cover: bool = True,
    top_air: bool = False,
    screen_closure: float = 0.0,
) -> ConvectionCondensationResult:
    """Heat convection plus condensation from port ``a`` air to port ``b`` surface."""

    _require_positive("floor_area_m2", floor_area_m2)
    heat_exchange_coefficient = convection_condensation_heat_exchange_coefficient(
        temperature_a_k=temperature_a_k,
        temperature_b_k=temperature_b_k,
        surface_slope_rad=surface_slope_rad,
        floor=floor,
        thermal_screen=thermal_screen,
        air_cover=air_cover,
        top_air=top_air,
        screen_closure=screen_closure,
    )
    vapour_mass_transfer_coefficient = max(0.0, HEAT_TO_VAPOUR_COEFFICIENT * heat_exchange_coefficient)
    return ConvectionCondensationResult(
        heat_flow_w=floor_area_m2 * heat_exchange_coefficient * (temperature_a_k - temperature_b_k),
        vapour_mass_flow_kg_s=vapour_condensation_flow(
            floor_area_m2=floor_area_m2,
            vapour_pressure_air_pa=vapour_pressure_a_pa,
            vapour_pressure_surface_pa=vapour_pressure_b_pa,
            heat_exchange_coefficient_w_m2_k=heat_exchange_coefficient,
        ),
        heat_exchange_coefficient_w_m2_k=heat_exchange_coefficient,
        vapour_mass_transfer_coefficient_kg_s_pa_m2=vapour_mass_transfer_coefficient,
    )


def convection_evaporation_heat_exchange_coefficient(
    *,
    screen_closure: float,
    temperature_a_k: float,
    temperature_b_k: float,
) -> float:
    """Return ``HEC_ab`` for ``HeatAndVapourTransfer.Convection_Evaporation``."""

    _require_fraction("screen_closure", screen_closure)
    _require_positive("temperature_a_k", temperature_a_k)
    _require_positive("temperature_b_k", temperature_b_k)
    return screen_closure * 1.7 * max(1e-9, abs(temperature_a_k - temperature_b_k)) ** 0.33


def convection_evaporation(
    *,
    floor_area_m2: float,
    screen_closure: float,
    air_screen_vapour_mass_flow_kg_s: float,
    temperature_a_k: float,
    temperature_b_k: float,
    vapour_pressure_a_pa: float,
    vapour_pressure_b_pa: float,
) -> ConvectionEvaporationResult:
    """Heat convection plus evaporation from screen port ``a`` to top-air port ``b``."""

    _require_positive("floor_area_m2", floor_area_m2)
    _require_non_negative("air_screen_vapour_mass_flow_kg_s", air_screen_vapour_mass_flow_kg_s)
    delta_p_pa = vapour_pressure_a_pa - vapour_pressure_b_pa
    heat_exchange_coefficient = convection_evaporation_heat_exchange_coefficient(
        screen_closure=screen_closure,
        temperature_a_k=temperature_a_k,
        temperature_b_k=temperature_b_k,
    )
    convective_limit = HEAT_TO_VAPOUR_COEFFICIENT * heat_exchange_coefficient
    screen_limit = air_screen_vapour_mass_flow_kg_s / floor_area_m2 / max(1e-9, delta_p_pa)
    vapour_mass_transfer_coefficient = max(0.0, min(convective_limit, screen_limit))
    return ConvectionEvaporationResult(
        heat_flow_w=floor_area_m2 * heat_exchange_coefficient * (temperature_a_k - temperature_b_k),
        vapour_mass_flow_kg_s=max(0.0, floor_area_m2 * vapour_mass_transfer_coefficient * delta_p_pa),
        heat_exchange_coefficient_w_m2_k=heat_exchange_coefficient,
        vapour_mass_transfer_coefficient_kg_s_pa_m2=vapour_mass_transfer_coefficient,
    )


def ventilation_heat_and_vapour(
    *,
    floor_area_m2: float,
    temperature_a_k: float,
    temperature_b_k: float,
    vapour_pressure_a_pa: float,
    vapour_pressure_b_pa: float,
    thermal_screen: bool = False,
    top_air: bool = False,
    forced_ventilation: bool = False,
    forced_flow_m3_s: float = 0.0,
    screen_closure: float = 0.0,
    wind_speed_m_s: float = 0.0,
    roof_opening: float = 0.0,
    forced_control: float = 0.0,
    discharge_coefficient: float = 0.75,
    wind_pressure_coefficient: float = 0.09,
    roof_to_floor_area_ratio: float = 0.1,
    vent_height_m: float = 0.68,
    leakage_coefficient: float = 1.5e-4,
    flow_resistance_coefficient: float = 0.0,
    screen_flow_resistance_coefficient: float = 0.0,
) -> VentilationResult:
    """Heat and vapour flow exchanged by ventilation with outside air."""

    _require_positive("floor_area_m2", floor_area_m2)
    _require_positive("temperature_a_k", temperature_a_k)
    _require_positive("temperature_b_k", temperature_b_k)
    rates = natural_ventilation_rate_2(
        thermal_screen=thermal_screen,
        discharge_coefficient=discharge_coefficient,
        wind_pressure_coefficient=wind_pressure_coefficient,
        roof_to_floor_area_ratio=roof_to_floor_area_ratio,
        vent_height_m=vent_height_m,
        leakage_coefficient=leakage_coefficient,
        flow_resistance_coefficient=flow_resistance_coefficient,
        screen_flow_resistance_coefficient=screen_flow_resistance_coefficient,
        screen_closure=screen_closure,
        roof_opening=roof_opening,
        wind_speed_m_s=wind_speed_m_s,
        delta_t_k=temperature_a_k - temperature_b_k,
        temperature_a_k=temperature_a_k,
        temperature_b_k=temperature_b_k,
    )
    natural_exchange_rate = rates.f_vent_top if top_air else rates.f_vent_air
    forced_exchange_rate = 0.0
    if forced_ventilation and not top_air:
        forced_exchange_rate = forced_ventilation_rate(
            floor_area_m2=floor_area_m2,
            forced_flow_m3_s=forced_flow_m3_s,
            control=forced_control,
        )
    total_exchange_rate = natural_exchange_rate + forced_exchange_rate
    heat_exchange_coefficient = AIR_DENSITY_KG_M3 * AIR_CP_J_KG_K * total_exchange_rate
    vapour_mass_flow = (
        floor_area_m2
        * WATER_MOLAR_MASS_KG_KMOL
        * total_exchange_rate
        / UNIVERSAL_GAS_CONSTANT_J_KMOL_K
        * (vapour_pressure_a_pa / temperature_a_k - vapour_pressure_b_pa / temperature_b_k)
    )
    return VentilationResult(
        heat_flow_w=floor_area_m2 * heat_exchange_coefficient * (temperature_a_k - temperature_b_k),
        vapour_mass_flow_kg_s=vapour_mass_flow,
        heat_exchange_coefficient_w_m2_k=heat_exchange_coefficient,
        natural_air_exchange_rate_m3_m2_s=natural_exchange_rate,
        forced_air_exchange_rate_m3_m2_s=forced_exchange_rate,
        total_air_exchange_rate_m3_m2_s=total_exchange_rate,
        flow_reduction_factor=rates.flow_reduction_factor,
        leakage_exchange_rate_m3_m2_s=rates.leakage_rate,
    )


@dataclass(frozen=True, kw_only=True)
class AirThroughScreen:
    floor_area_m2: float
    screen_width_m: float
    flow_coefficient_m3_m2_s_k066: float

    def flow(
        self,
        *,
        screen_closure: float,
        temperature_a_k: float,
        temperature_b_k: float,
        vapour_pressure_a_pa: float,
        vapour_pressure_b_pa: float,
    ) -> AirThroughScreenResult:
        return air_through_screen(
            floor_area_m2=self.floor_area_m2,
            screen_closure=screen_closure,
            screen_width_m=self.screen_width_m,
            flow_coefficient_m3_m2_s_k066=self.flow_coefficient_m3_m2_s_k066,
            temperature_a_k=temperature_a_k,
            temperature_b_k=temperature_b_k,
            vapour_pressure_a_pa=vapour_pressure_a_pa,
            vapour_pressure_b_pa=vapour_pressure_b_pa,
        )


@dataclass(frozen=True, kw_only=True)
class ConvectionCondensation:
    floor_area_m2: float
    surface_slope_rad: float = 0.0
    floor: bool = False
    thermal_screen: bool = False
    air_cover: bool = True
    top_air: bool = False

    def flow(
        self,
        *,
        temperature_a_k: float,
        temperature_b_k: float,
        vapour_pressure_a_pa: float,
        vapour_pressure_b_pa: float,
        screen_closure: float = 0.0,
    ) -> ConvectionCondensationResult:
        return convection_condensation(
            floor_area_m2=self.floor_area_m2,
            temperature_a_k=temperature_a_k,
            temperature_b_k=temperature_b_k,
            vapour_pressure_a_pa=vapour_pressure_a_pa,
            vapour_pressure_b_pa=vapour_pressure_b_pa,
            surface_slope_rad=self.surface_slope_rad,
            floor=self.floor,
            thermal_screen=self.thermal_screen,
            air_cover=self.air_cover,
            top_air=self.top_air,
            screen_closure=screen_closure,
        )


@dataclass(frozen=True, kw_only=True)
class ConvectionEvaporation:
    floor_area_m2: float

    def flow(
        self,
        *,
        screen_closure: float,
        air_screen_vapour_mass_flow_kg_s: float,
        temperature_a_k: float,
        temperature_b_k: float,
        vapour_pressure_a_pa: float,
        vapour_pressure_b_pa: float,
    ) -> ConvectionEvaporationResult:
        return convection_evaporation(
            floor_area_m2=self.floor_area_m2,
            screen_closure=screen_closure,
            air_screen_vapour_mass_flow_kg_s=air_screen_vapour_mass_flow_kg_s,
            temperature_a_k=temperature_a_k,
            temperature_b_k=temperature_b_k,
            vapour_pressure_a_pa=vapour_pressure_a_pa,
            vapour_pressure_b_pa=vapour_pressure_b_pa,
        )


@dataclass(frozen=True, kw_only=True)
class Ventilation:
    floor_area_m2: float
    thermal_screen: bool = False
    top_air: bool = False
    forced_ventilation: bool = False
    forced_flow_m3_s: float = 0.0
    discharge_coefficient: float = 0.75
    wind_pressure_coefficient: float = 0.09
    roof_to_floor_area_ratio: float = 0.1
    vent_height_m: float = 0.68
    leakage_coefficient: float = 1.5e-4

    def flow(
        self,
        *,
        temperature_a_k: float,
        temperature_b_k: float,
        vapour_pressure_a_pa: float,
        vapour_pressure_b_pa: float,
        screen_closure: float = 0.0,
        wind_speed_m_s: float = 0.0,
        roof_opening: float = 0.0,
        forced_control: float = 0.0,
    ) -> VentilationResult:
        return ventilation_heat_and_vapour(
            floor_area_m2=self.floor_area_m2,
            temperature_a_k=temperature_a_k,
            temperature_b_k=temperature_b_k,
            vapour_pressure_a_pa=vapour_pressure_a_pa,
            vapour_pressure_b_pa=vapour_pressure_b_pa,
            thermal_screen=self.thermal_screen,
            top_air=self.top_air,
            forced_ventilation=self.forced_ventilation,
            forced_flow_m3_s=self.forced_flow_m3_s,
            screen_closure=screen_closure,
            wind_speed_m_s=wind_speed_m_s,
            roof_opening=roof_opening,
            forced_control=forced_control,
            discharge_coefficient=self.discharge_coefficient,
            wind_pressure_coefficient=self.wind_pressure_coefficient,
            roof_to_floor_area_ratio=self.roof_to_floor_area_ratio,
            vent_height_m=self.vent_height_m,
            leakage_coefficient=self.leakage_coefficient,
        )


Convection_Condensation = ConvectionCondensation
Convection_Evaporation = ConvectionEvaporation
