"""Physical actuator commands shared by controls, management and problems."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from greenflux.systems.greenhouse_unit import GreenhouseUnitInputs, GreenhouseUnitState
from greenflux.weather import WeatherRecord


@dataclass(frozen=True)
class ActuationLimits:
    """Simple upper bounds for normalized and resource actuator commands."""

    max_heating_power_w_m2: float | None = None
    max_lighting_power_w_m2: float | None = None
    max_co2_injection_mg_m2_s: float | None = None
    max_vapour_source_kg_m2_s: float | None = None
    max_vapour_sink_kg_m2_s: float | None = None
    max_irrigation_kg_m2_s: float | None = None

    def validate(self) -> None:
        for name, value in (
            ("max_heating_power_w_m2", self.max_heating_power_w_m2),
            ("max_lighting_power_w_m2", self.max_lighting_power_w_m2),
            ("max_co2_injection_mg_m2_s", self.max_co2_injection_mg_m2_s),
            ("max_vapour_source_kg_m2_s", self.max_vapour_source_kg_m2_s),
            ("max_vapour_sink_kg_m2_s", self.max_vapour_sink_kg_m2_s),
            ("max_irrigation_kg_m2_s", self.max_irrigation_kg_m2_s),
        ):
            if value is not None and value < 0.0:
                raise ValueError(f"actuation_limits.{name} must be non-negative")


@dataclass(frozen=True)
class GreenhouseActuation:
    """Controllable greenhouse actuator commands for one decision step.

    This object is deliberately free of decision logic. Controllers and
    management policies decide values; equipment and system models interpret
    them physically.
    """

    roof_opening: float = 0.0
    screen_closure: float = 0.0
    heating_power_w_m2: float = 0.0
    lighting_power_w_m2: float = 0.0
    co2_injection_mg_m2_s: float = 0.0
    vapour_source_kg_m2_s: float = 0.0
    vapour_sink_kg_m2_s: float = 0.0
    irrigation_kg_m2_s: float = 0.0

    def validate(self) -> None:
        if not 0.0 <= self.roof_opening <= 1.0:
            raise ValueError("actuation.roof_opening must be in [0, 1]")
        if not 0.0 <= self.screen_closure <= 1.0:
            raise ValueError("actuation.screen_closure must be in [0, 1]")
        for name, value in (
            ("actuation.heating_power_w_m2", self.heating_power_w_m2),
            ("actuation.lighting_power_w_m2", self.lighting_power_w_m2),
            ("actuation.co2_injection_mg_m2_s", self.co2_injection_mg_m2_s),
            ("actuation.vapour_source_kg_m2_s", self.vapour_source_kg_m2_s),
            ("actuation.vapour_sink_kg_m2_s", self.vapour_sink_kg_m2_s),
            ("actuation.irrigation_kg_m2_s", self.irrigation_kg_m2_s),
        ):
            if value < 0.0:
                raise ValueError(f"{name} must be non-negative")

    def clipped(self, limits: ActuationLimits) -> "GreenhouseActuation":
        limits.validate()
        return GreenhouseActuation(
            roof_opening=_clamp(self.roof_opening),
            screen_closure=_clamp(self.screen_closure),
            heating_power_w_m2=_upper(self.heating_power_w_m2, limits.max_heating_power_w_m2),
            lighting_power_w_m2=_upper(self.lighting_power_w_m2, limits.max_lighting_power_w_m2),
            co2_injection_mg_m2_s=_upper(self.co2_injection_mg_m2_s, limits.max_co2_injection_mg_m2_s),
            vapour_source_kg_m2_s=_upper(self.vapour_source_kg_m2_s, limits.max_vapour_source_kg_m2_s),
            vapour_sink_kg_m2_s=_upper(self.vapour_sink_kg_m2_s, limits.max_vapour_sink_kg_m2_s),
            irrigation_kg_m2_s=_upper(self.irrigation_kg_m2_s, limits.max_irrigation_kg_m2_s),
        )

    def to_greenhouse_unit_inputs(
        self,
        weather: WeatherRecord,
        *,
        outside_co2_mg_m3: float = 700.0,
    ) -> GreenhouseUnitInputs:
        self.validate()
        base = weather.to_greenhouse_unit_inputs(
            outside_co2_mg_m3=outside_co2_mg_m3,
            roof_opening=self.roof_opening,
            screen_closure=self.screen_closure,
            heating_power_w_m2=self.heating_power_w_m2,
            lighting_power_w_m2=self.lighting_power_w_m2,
        )
        return GreenhouseUnitInputs(
            outside_temperature_k=base.outside_temperature_k,
            outside_relative_humidity_percent=base.outside_relative_humidity_percent,
            outside_co2_mg_m3=base.outside_co2_mg_m3,
            wind_speed_m_s=base.wind_speed_m_s,
            global_radiation_w_m2=base.global_radiation_w_m2,
            sky_temperature_k=base.sky_temperature_k,
            roof_opening=base.roof_opening,
            screen_closure=base.screen_closure,
            heating_power_w_m2=base.heating_power_w_m2,
            lighting_power_w_m2=base.lighting_power_w_m2,
            co2_injection_mg_m2_s=self.co2_injection_mg_m2_s,
            vapour_source_kg_m2_s=self.vapour_source_kg_m2_s,
            vapour_sink_kg_m2_s=self.vapour_sink_kg_m2_s,
        )


GreenhouseAction = GreenhouseActuation
ActionSchedule = Callable[[float, GreenhouseUnitState], GreenhouseActuation]


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def _upper(value: float, upper: float | None) -> float:
    clipped = max(0.0, value)
    if upper is not None:
        return min(clipped, upper)
    return clipped
