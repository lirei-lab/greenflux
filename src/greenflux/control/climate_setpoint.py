"""Ventilation (max-temperature) and humidity (max-RH) setpoint providers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@runtime_checkable
class VentilationSetpoint(Protocol):
    def setpoint_k(self, time_s: float) -> float: ...


@runtime_checkable
class HumiditySetpoint(Protocol):
    def setpoint_percent(self, time_s: float) -> float: ...


@dataclass(frozen=True)
class ConstantVentilationSetpoint:
    temperature_k: float

    def setpoint_k(self, time_s: float) -> float:
        return self.temperature_k


@dataclass(frozen=True)
class DayNightVentilationSetpoint:
    day_temperature_k: float
    night_temperature_k: float
    day_start_s: float = 6 * 3600
    day_end_s: float = 20 * 3600

    def setpoint_k(self, time_s: float) -> float:
        time_of_day_s = time_s % 86400.0
        if self.day_start_s <= time_of_day_s < self.day_end_s:
            return self.day_temperature_k
        return self.night_temperature_k


@dataclass(frozen=True)
class ConstantHumiditySetpoint:
    relative_humidity_percent: float

    def setpoint_percent(self, time_s: float) -> float:
        return self.relative_humidity_percent
