"""Management policies that produce greenhouse actuation commands."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from greenflux.actuation.core import GreenhouseActuation
from greenflux.controls.climate import is_hour_in_window
from greenflux.systems.greenhouse_unit import GreenhouseUnitState


class ManagementPolicy(Protocol):
    """Policy interface for high-level greenhouse operation."""

    def action(self, *, time_s: float, state: GreenhouseUnitState) -> GreenhouseActuation:
        ...


@dataclass(frozen=True)
class StaticManagementPolicy:
    """Always return the same actuation command."""

    command: GreenhouseActuation = GreenhouseActuation()

    def action(self, *, time_s: float, state: GreenhouseUnitState) -> GreenhouseActuation:
        self.command.validate()
        return self.command


@dataclass(frozen=True)
class TimeWindow:
    """Daily repeated time window in local simulation hours."""

    start_hour: float
    end_hour: float

    def validate(self) -> None:
        if not 0.0 <= self.start_hour <= 24.0:
            raise ValueError("time_window.start_hour must be in [0, 24]")
        if not 0.0 <= self.end_hour <= 24.0:
            raise ValueError("time_window.end_hour must be in [0, 24]")

    def contains(self, time_s: float) -> bool:
        self.validate()
        hour = (time_s / 3600.0) % 24.0
        return is_hour_in_window(hour, self.start_hour, self.end_hour)


@dataclass(frozen=True)
class DayNightManagementPolicy:
    """Switch between day and night actuation commands on a repeated window."""

    day_window: TimeWindow = TimeWindow(start_hour=6.0, end_hour=22.0)
    day_command: GreenhouseActuation = GreenhouseActuation()
    night_command: GreenhouseActuation = GreenhouseActuation(screen_closure=1.0)

    def action(self, *, time_s: float, state: GreenhouseUnitState) -> GreenhouseActuation:
        self.day_window.validate()
        self.day_command.validate()
        self.night_command.validate()
        if self.day_window.contains(time_s):
            return self.day_command
        return self.night_command
