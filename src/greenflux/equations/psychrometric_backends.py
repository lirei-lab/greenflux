"""Optional psychrometric backends for equipment-level calculations."""

from __future__ import annotations

from dataclasses import dataclass
from math import log

from greenflux.constants import (
    AIR_SPECIFIC_HEAT_J_KG_K,
    ATMOSPHERIC_PRESSURE_PA,
    KELVIN_OFFSET_C,
    LATENT_HEAT_WATER_J_KG,
    celsius_to_kelvin,
    kelvin_to_celsius,
)
from greenflux.equations.psychrometrics import saturated_vapour_pressure, water_vapour_pressure

DRY_AIR_WATER_MOLAR_MASS_RATIO = 0.62198
WATER_VAPOUR_SPECIFIC_HEAT_J_KG_K = 1860.0


@dataclass(frozen=True)
class HumidAirState:
    """Psychrometric state on a dry-air basis."""

    temperature_k: float
    pressure_pa: float
    relative_humidity: float
    vapour_pressure_pa: float
    humidity_ratio_kg_kg_da: float
    enthalpy_j_kg_da: float
    dew_point_k: float
    backend: str


def humid_air_state(
    *,
    temperature_c: float,
    relative_humidity_percent: float,
    pressure_pa: float = ATMOSPHERIC_PRESSURE_PA,
    backend: str = "modelica",
) -> HumidAirState:
    """Return a humid-air state using a named backend.

    ``modelica`` uses the compact Greenhouses/Modelica saturation equation and
    simple ASHRAE-style moist-air relations. ``coolprop`` uses CoolProp's
    ``HAPropsSI`` if the optional dependency is installed. ``auto`` tries
    CoolProp first and falls back to the built-in relation.
    """

    _validate_inputs(relative_humidity_percent=relative_humidity_percent, pressure_pa=pressure_pa)
    selected_backend = backend.lower()
    if selected_backend == "auto":
        try:
            return _coolprop_humid_air_state(
                temperature_c=temperature_c,
                relative_humidity_percent=relative_humidity_percent,
                pressure_pa=pressure_pa,
            )
        except ModuleNotFoundError:
            return _modelica_humid_air_state(
                temperature_c=temperature_c,
                relative_humidity_percent=relative_humidity_percent,
                pressure_pa=pressure_pa,
            )
    if selected_backend == "modelica":
        return _modelica_humid_air_state(
            temperature_c=temperature_c,
            relative_humidity_percent=relative_humidity_percent,
            pressure_pa=pressure_pa,
        )
    if selected_backend == "coolprop":
        return _coolprop_humid_air_state(
            temperature_c=temperature_c,
            relative_humidity_percent=relative_humidity_percent,
            pressure_pa=pressure_pa,
        )
    raise ValueError("backend must be 'modelica', 'coolprop' or 'auto'")


def coolprop_available() -> bool:
    """Return whether the optional CoolProp psychrometric backend is importable."""

    try:
        import CoolProp.HumidAirProp  # noqa: F401
    except ModuleNotFoundError:
        return False
    return True


def _modelica_humid_air_state(
    *,
    temperature_c: float,
    relative_humidity_percent: float,
    pressure_pa: float,
) -> HumidAirState:
    temperature_k = celsius_to_kelvin(temperature_c)
    relative_humidity = relative_humidity_percent / 100.0
    vapour_pressure_pa = water_vapour_pressure(temperature_c, relative_humidity_percent)
    humidity_ratio = _humidity_ratio(vapour_pressure_pa=vapour_pressure_pa, pressure_pa=pressure_pa)
    enthalpy = (
        AIR_SPECIFIC_HEAT_J_KG_K * temperature_c
        + humidity_ratio * (LATENT_HEAT_WATER_J_KG + WATER_VAPOUR_SPECIFIC_HEAT_J_KG_K * temperature_c)
    )
    return HumidAirState(
        temperature_k=temperature_k,
        pressure_pa=pressure_pa,
        relative_humidity=relative_humidity,
        vapour_pressure_pa=vapour_pressure_pa,
        humidity_ratio_kg_kg_da=humidity_ratio,
        enthalpy_j_kg_da=enthalpy,
        dew_point_k=_dew_point_from_vapour_pressure(vapour_pressure_pa),
        backend="modelica",
    )


def _coolprop_humid_air_state(
    *,
    temperature_c: float,
    relative_humidity_percent: float,
    pressure_pa: float,
) -> HumidAirState:
    try:
        from CoolProp.HumidAirProp import HAPropsSI
    except ModuleNotFoundError as exc:
        raise ModuleNotFoundError("Install greenflux[psychrometrics] to use the CoolProp backend") from exc

    temperature_k = celsius_to_kelvin(temperature_c)
    relative_humidity = relative_humidity_percent / 100.0
    humidity_ratio = float(HAPropsSI("W", "T", temperature_k, "P", pressure_pa, "R", relative_humidity))
    enthalpy = float(HAPropsSI("H", "T", temperature_k, "P", pressure_pa, "R", relative_humidity))
    dew_point_k = float(HAPropsSI("D", "T", temperature_k, "P", pressure_pa, "R", relative_humidity))
    vapour_pressure_pa = pressure_pa * humidity_ratio / (DRY_AIR_WATER_MOLAR_MASS_RATIO + humidity_ratio)
    return HumidAirState(
        temperature_k=temperature_k,
        pressure_pa=pressure_pa,
        relative_humidity=relative_humidity,
        vapour_pressure_pa=vapour_pressure_pa,
        humidity_ratio_kg_kg_da=humidity_ratio,
        enthalpy_j_kg_da=enthalpy,
        dew_point_k=dew_point_k,
        backend="coolprop",
    )


def _humidity_ratio(*, vapour_pressure_pa: float, pressure_pa: float) -> float:
    if vapour_pressure_pa < 0.0:
        raise ValueError("vapour_pressure_pa must be non-negative")
    if vapour_pressure_pa >= pressure_pa:
        raise ValueError("vapour_pressure_pa must be below pressure_pa")
    return DRY_AIR_WATER_MOLAR_MASS_RATIO * vapour_pressure_pa / (pressure_pa - vapour_pressure_pa)


def _dew_point_from_vapour_pressure(vapour_pressure_pa: float) -> float:
    if vapour_pressure_pa <= 0.0:
        return 0.0
    lower_c = -80.0
    upper_c = 80.0
    # The built-in saturation equation is monotonic over this greenhouse range.
    for _ in range(80):
        mid_c = 0.5 * (lower_c + upper_c)
        if saturated_vapour_pressure(mid_c) < vapour_pressure_pa:
            lower_c = mid_c
        else:
            upper_c = mid_c
    return celsius_to_kelvin(0.5 * (lower_c + upper_c))


def _validate_inputs(*, relative_humidity_percent: float, pressure_pa: float) -> None:
    if not 0.0 <= relative_humidity_percent <= 100.0:
        raise ValueError("relative_humidity_percent must be in [0, 100]")
    if pressure_pa <= 0.0:
        raise ValueError("pressure_pa must be positive")


def wet_bulb_proxy_c(state: HumidAirState) -> float:
    """Return a lightweight wet-bulb proxy for diagnostics.

    This is not used by the core simulator; it is useful for reports where the
    CoolProp backend is not installed.
    """

    temperature_c = kelvin_to_celsius(state.temperature_k)
    rh = max(1.0e-6, state.relative_humidity)
    return temperature_c * (0.45 + 0.55 * rh) - (1.0 - rh) * log(max(1.0, temperature_c + KELVIN_OFFSET_C))


__all__ = [
    "HumidAirState",
    "coolprop_available",
    "humid_air_state",
    "wet_bulb_proxy_c",
]
