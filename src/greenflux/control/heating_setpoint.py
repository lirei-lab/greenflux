"""Heating temperature-setpoint providers for the forward simulation mode."""

from __future__ import annotations

import bisect
from dataclasses import dataclass
from typing import Iterable, Protocol, runtime_checkable

from greenflux.constants import celsius_to_kelvin


@runtime_checkable
class HeatingSetpoint(Protocol):
    """A time-indexed heating temperature setpoint (K)."""

    def setpoint_k(self, time_s: float) -> float: ...


@dataclass(frozen=True)
class ConstantSetpoint:
    """A fixed setpoint (K) for all time."""

    temperature_k: float

    def setpoint_k(self, time_s: float) -> float:
        return self.temperature_k


@dataclass(frozen=True)
class DayNightSetpoint:
    """Day/night setpoint (K) switching on the time-of-day window."""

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
class MeasuredSetpoint:
    """Zero-order-hold setpoint (K) sampled from measured indoor temperature records."""

    times_s: tuple[float, ...]
    setpoints_k: tuple[float, ...]

    def __post_init__(self) -> None:
        if not self.times_s:
            raise ValueError("MeasuredSetpoint requires at least one sample")
        if len(self.times_s) != len(self.setpoints_k):
            raise ValueError("times_s and setpoints_k must have equal length")

    @classmethod
    def from_records(cls, records: Iterable[object]) -> "MeasuredSetpoint":
        rows = [
            r for r in records if getattr(r, "indoor_temperature_c", None) is not None
        ]
        if not rows:
            raise ValueError("no records with a defined indoor_temperature_c")
        times = tuple(float(r.time_s) for r in rows)
        setpoints = tuple(celsius_to_kelvin(float(r.indoor_temperature_c)) for r in rows)
        return cls(times_s=times, setpoints_k=setpoints)

    def setpoint_k(self, time_s: float) -> float:
        index = bisect.bisect_right(self.times_s, time_s) - 1
        if index < 0:
            index = 0
        return self.setpoints_k[index]
