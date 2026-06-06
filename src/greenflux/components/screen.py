"""Thermal-screen and top-air-zone equations.

Ports of the scalar balances around:

* ``Components.Greenhouse.ThermalScreen``
* ``Components.Greenhouse.Air_Top``
* ``Flows.HeatTransfer.AirThroughScreen``
* ``Flows.VapourMassTransfer.MV_AirThroughScreen``
"""

from __future__ import annotations

from dataclasses import dataclass
from math import sqrt

from greenflux.constants import (
    AIR_SPECIFIC_HEAT_J_KG_K,
    ATMOSPHERIC_PRESSURE_PA,
    DRY_AIR_GAS_CONSTANT_J_KG_K,
    GRAVITY_M_S2,
    KELVIN_OFFSET_C,
    LATENT_HEAT_WATER_J_KG,
    REFERENCE_PRESSURE_PA,
    UNIVERSAL_GAS_CONSTANT_J_KMOL_K,
    WATER_MOLAR_MASS_KG_KMOL,
    WATER_VAPOUR_GAS_CONSTANT_J_KG_K,
)
from greenflux.equations.psychrometrics import relative_humidity_from_vapour_pressure

AIR_CP_J_KG_K = AIR_SPECIFIC_HEAT_J_KG_K


def _require_positive(name: str, value: float) -> None:
    if value <= 0:
        raise ValueError(f"{name} must be positive")


def _require_non_negative(name: str, value: float) -> None:
    if value < 0:
        raise ValueError(f"{name} must be non-negative")


def _require_screen_closure(screen_closure: float) -> None:
    if not 0.0 <= screen_closure <= 1.0:
        raise ValueError("screen_closure must be in [0, 1]")


def dry_air_density_kg_m3(
    temperature_k: float,
    pressure_pa: float = REFERENCE_PRESSURE_PA,
    gas_constant_j_kg_k: float = DRY_AIR_GAS_CONSTANT_J_KG_K,
) -> float:
    """Dry-air density matching Modelica ``ReferenceAir.Air_pT.density_pT``."""

    _require_positive("temperature_k", temperature_k)
    _require_positive("pressure_pa", pressure_pa)
    _require_positive("gas_constant_j_kg_k", gas_constant_j_kg_k)
    return pressure_pa / (gas_constant_j_kg_k * temperature_k)


@dataclass(frozen=True, kw_only=True)
class ThermalScreen:
    """Energy balance of ``Components.Greenhouse.ThermalScreen``."""

    floor_area_m2: float
    density_kg_m3: float = 0.2e3
    specific_heat_j_kg_k: float = 1.8e3
    thickness_m: float = 0.35e-3
    far_infrared_transmission: float = 0.15
    latent_heat_j_kg: float = LATENT_HEAT_WATER_J_KG

    def __post_init__(self) -> None:
        _require_positive("floor_area_m2", self.floor_area_m2)
        _require_positive("density_kg_m3", self.density_kg_m3)
        _require_positive("specific_heat_j_kg_k", self.specific_heat_j_kg_k)
        _require_positive("thickness_m", self.thickness_m)
        if not 0.0 <= self.far_infrared_transmission <= 1.0:
            raise ValueError("far_infrared_transmission must be in [0, 1]")
        _require_positive("latent_heat_j_kg", self.latent_heat_j_kg)

    @property
    def heat_capacity_j_k(self) -> float:
        return self.density_kg_m3 * self.specific_heat_j_kg_k * self.thickness_m * self.floor_area_m2

    def view_factors(self, screen_closure: float) -> tuple[float, float]:
        """Return ``FF_i`` and ``FF_ij`` from the Modelica screen."""

        _require_screen_closure(screen_closure)
        return screen_closure, screen_closure * (1.0 - self.far_infrared_transmission)

    def latent_heat_flow_w(self, vapour_mass_flow_kg_s: float) -> float:
        return vapour_mass_flow_kg_s * self.latent_heat_j_kg

    def temperature_derivative(
        self,
        *,
        sensible_heat_flow_w: float,
        vapour_mass_flow_kg_s: float = 0.0,
    ) -> float:
        latent_heat_w = self.latent_heat_flow_w(vapour_mass_flow_kg_s)
        return (sensible_heat_flow_w + latent_heat_w) / self.heat_capacity_j_k

    def step_temperature(
        self,
        temperature_k: float,
        dt_s: float,
        *,
        sensible_heat_flow_w: float,
        vapour_mass_flow_kg_s: float = 0.0,
    ) -> float:
        _require_non_negative("dt_s", dt_s)
        _require_positive("temperature_k", temperature_k)
        next_temperature_k = temperature_k + dt_s * self.temperature_derivative(
            sensible_heat_flow_w=sensible_heat_flow_w,
            vapour_mass_flow_kg_s=vapour_mass_flow_kg_s,
        )
        _require_positive("next_temperature_k", next_temperature_k)
        return next_temperature_k


@dataclass(frozen=True, kw_only=True)
class AirTop:
    """Top-air-zone heat and humidity helper from ``Air_Top``."""

    floor_area_m2: float
    height_m: float
    specific_heat_j_kg_k: float = 1e3
    atmospheric_pressure_pa: float = ATMOSPHERIC_PRESSURE_PA
    dry_air_gas_constant_j_kg_k: float = DRY_AIR_GAS_CONSTANT_J_KG_K
    water_vapour_gas_constant_j_kg_k: float = WATER_VAPOUR_GAS_CONSTANT_J_KG_K

    def __post_init__(self) -> None:
        _require_positive("floor_area_m2", self.floor_area_m2)
        _require_positive("height_m", self.height_m)
        _require_positive("specific_heat_j_kg_k", self.specific_heat_j_kg_k)
        _require_positive("atmospheric_pressure_pa", self.atmospheric_pressure_pa)
        _require_positive("dry_air_gas_constant_j_kg_k", self.dry_air_gas_constant_j_kg_k)
        _require_positive("water_vapour_gas_constant_j_kg_k", self.water_vapour_gas_constant_j_kg_k)

    @property
    def volume_m3(self) -> float:
        return self.floor_area_m2 * self.height_m

    def density_kg_m3(self, temperature_k: float) -> float:
        return dry_air_density_kg_m3(
            temperature_k,
            pressure_pa=1e5,
            gas_constant_j_kg_k=self.dry_air_gas_constant_j_kg_k,
        )

    def heat_capacity_j_k(self, temperature_k: float) -> float:
        return self.density_kg_m3(temperature_k) * self.specific_heat_j_kg_k * self.volume_m3

    def temperature_derivative(self, *, temperature_k: float, sensible_heat_flow_w: float) -> float:
        return sensible_heat_flow_w / self.heat_capacity_j_k(temperature_k)

    def step_temperature(self, temperature_k: float, dt_s: float, *, sensible_heat_flow_w: float) -> float:
        _require_non_negative("dt_s", dt_s)
        _require_positive("temperature_k", temperature_k)
        next_temperature_k = temperature_k + dt_s * self.temperature_derivative(
            temperature_k=temperature_k,
            sensible_heat_flow_w=sensible_heat_flow_w,
        )
        _require_positive("next_temperature_k", next_temperature_k)
        return next_temperature_k

    def humidity_ratio(self, vapour_pressure_pa: float) -> float:
        _require_non_negative("vapour_pressure_pa", vapour_pressure_pa)
        if vapour_pressure_pa >= self.atmospheric_pressure_pa:
            raise ValueError("vapour_pressure_pa must be below atmospheric pressure")
        return (
            vapour_pressure_pa
            * self.dry_air_gas_constant_j_kg_k
            / (self.atmospheric_pressure_pa - vapour_pressure_pa)
            / self.water_vapour_gas_constant_j_kg_k
        )

    def relative_humidity(self, *, temperature_k: float, vapour_pressure_pa: float) -> float:
        _require_positive("temperature_k", temperature_k)
        self.humidity_ratio(vapour_pressure_pa)
        return relative_humidity_from_vapour_pressure(temperature_k - KELVIN_OFFSET_C, vapour_pressure_pa)


@dataclass(frozen=True)
class AirThroughScreenResult:
    """Heat and vapour exchange terms from air below to air above screen."""

    air_exchange_rate_m3_m2_s: float
    sensible_heat_transfer_coefficient_w_m2_k: float
    sensible_heat_flow_w: float
    vapour_mass_transfer_coefficient_kg_s_pa_m2: float
    vapour_mass_flow_kg_s: float


def air_exchange_rate_through_screen(
    *,
    screen_closure: float,
    screen_width_m: float,
    flow_coefficient_m3_m2_s_k066: float,
    temperature_a_k: float,
    temperature_b_k: float,
) -> float:
    """Return ``f_AirTop`` in m3/(m2 s).

    ``a`` is the main air compartment below the screen and ``b`` the top
    compartment. This follows ``HeatTransfer.AirThroughScreen`` using the
    small ``max(1e-9, ...)`` guards from the Modelica heat/combined variants.
    """

    _require_screen_closure(screen_closure)
    _require_positive("screen_width_m", screen_width_m)
    _require_non_negative("flow_coefficient_m3_m2_s_k066", flow_coefficient_m3_m2_s_k066)
    _require_positive("temperature_a_k", temperature_a_k)
    _require_positive("temperature_b_k", temperature_b_k)

    rho_air = dry_air_density_kg_m3(temperature_a_k, pressure_pa=1e5)
    rho_top = dry_air_density_kg_m3(temperature_b_k, pressure_pa=1e5)
    rho_mean = 0.5 * (rho_air + rho_top)
    d_t = temperature_a_k - temperature_b_k

    fabric_flux = screen_closure * flow_coefficient_m3_m2_s_k066 * max(1e-9, abs(d_t)) ** 0.66
    crack_pressure_term = max(
        1e-9,
        0.5
        * rho_mean
        * screen_width_m
        * (1.0 - screen_closure)
        * GRAVITY_M_S2
        * max(1e-9, abs(rho_air - rho_top)),
    )
    crack_flux = (1.0 - screen_closure) * sqrt(crack_pressure_term) / rho_mean
    return fabric_flux + crack_flux


def air_through_screen_heat_flow(
    *,
    floor_area_m2: float,
    screen_closure: float,
    screen_width_m: float,
    flow_coefficient_m3_m2_s_k066: float,
    temperature_a_k: float,
    temperature_b_k: float,
) -> tuple[float, float, float]:
    """Return ``(Q_flow, HEC_ab, f_AirTop)`` for ``HeatTransfer.AirThroughScreen``."""

    _require_positive("floor_area_m2", floor_area_m2)
    f_air_top = air_exchange_rate_through_screen(
        screen_closure=screen_closure,
        screen_width_m=screen_width_m,
        flow_coefficient_m3_m2_s_k066=flow_coefficient_m3_m2_s_k066,
        temperature_a_k=temperature_a_k,
        temperature_b_k=temperature_b_k,
    )
    rho_air = dry_air_density_kg_m3(temperature_a_k, pressure_pa=1e5)
    heat_exchange_coefficient = rho_air * AIR_CP_J_KG_K * f_air_top
    heat_flow_w = floor_area_m2 * heat_exchange_coefficient * (temperature_a_k - temperature_b_k)
    return heat_flow_w, heat_exchange_coefficient, f_air_top


def mv_air_through_screen_flow(
    *,
    floor_area_m2: float,
    vapour_pressure_a_pa: float,
    vapour_pressure_b_pa: float,
    air_exchange_rate_m3_m2_s: float | None = None,
    screen_closure: float = 0.0,
    screen_width_m: float = 1.0,
    flow_coefficient_m3_m2_s_k066: float = 0.0,
    temperature_a_k: float = 300.0,
    temperature_b_k: float = 300.0,
) -> tuple[float, float, float]:
    """Return ``(MV_flow, VEC_AirTop, f_AirTop)`` for ``MV_AirThroughScreen``.

    The mass-transfer coefficient intentionally mirrors the direct Modelica
    expression ``M_H * f_AirTop / R / 287``.
    """

    _require_positive("floor_area_m2", floor_area_m2)
    _require_non_negative("vapour_pressure_a_pa", vapour_pressure_a_pa)
    _require_non_negative("vapour_pressure_b_pa", vapour_pressure_b_pa)
    if air_exchange_rate_m3_m2_s is None:
        f_air_top = air_exchange_rate_through_screen(
            screen_closure=screen_closure,
            screen_width_m=screen_width_m,
            flow_coefficient_m3_m2_s_k066=flow_coefficient_m3_m2_s_k066,
            temperature_a_k=temperature_a_k,
            temperature_b_k=temperature_b_k,
        )
    else:
        _require_non_negative("air_exchange_rate_m3_m2_s", air_exchange_rate_m3_m2_s)
        f_air_top = air_exchange_rate_m3_m2_s
    mass_transfer_coefficient = (
        WATER_MOLAR_MASS_KG_KMOL * f_air_top / UNIVERSAL_GAS_CONSTANT_J_KMOL_K / DRY_AIR_GAS_CONSTANT_J_KG_K
    )
    mass_flow_kg_s = floor_area_m2 * mass_transfer_coefficient * (vapour_pressure_a_pa - vapour_pressure_b_pa)
    return mass_flow_kg_s, mass_transfer_coefficient, f_air_top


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
    """Combined heat and vapour exchange through the screen."""

    heat_flow_w, heat_exchange_coefficient, f_air_top = air_through_screen_heat_flow(
        floor_area_m2=floor_area_m2,
        screen_closure=screen_closure,
        screen_width_m=screen_width_m,
        flow_coefficient_m3_m2_s_k066=flow_coefficient_m3_m2_s_k066,
        temperature_a_k=temperature_a_k,
        temperature_b_k=temperature_b_k,
    )
    vapour_flow_kg_s, mass_transfer_coefficient, _ = mv_air_through_screen_flow(
        floor_area_m2=floor_area_m2,
        vapour_pressure_a_pa=vapour_pressure_a_pa,
        vapour_pressure_b_pa=vapour_pressure_b_pa,
        air_exchange_rate_m3_m2_s=f_air_top,
    )
    return AirThroughScreenResult(
        air_exchange_rate_m3_m2_s=f_air_top,
        sensible_heat_transfer_coefficient_w_m2_k=heat_exchange_coefficient,
        sensible_heat_flow_w=heat_flow_w,
        vapour_mass_transfer_coefficient_kg_s_pa_m2=mass_transfer_coefficient,
        vapour_mass_flow_kg_s=vapour_flow_kg_s,
    )
