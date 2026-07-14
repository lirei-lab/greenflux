"""Injectable operational-fault library for the anomaly-detection example.

- SensorDrift: an additive drift on ONE observation channel (the plant is unaffected —
  this is what makes cross-channel consistency the discriminator).
- ActuatorDegradation: a gradual capacity loss on an actuator (the plant IS affected —
  the controller saturates and all channels shift coherently).
- VentOverExchange: a roof-opening amplification (a stuck/leaky vent) — over-cooling and
  over-drying correlated with the vent state. Mirrors the documented structural
  ventilation over-exchange finding as a self-contained injectable fault.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SensorDrift:
    """Additive drift on one observation channel, starting at ``start_hour``."""

    channel: str  # "air_temperature_k" | "vapour_pressure_pa" | "co2_mg_m3"
    rate_per_hour: float
    start_hour: float = 0.0

    def offset_at(self, *, time_s: float) -> float:
        hours = time_s / 3600.0
        if hours <= self.start_hour:
            return 0.0
        return self.rate_per_hour * (hours - self.start_hour)


@dataclass(frozen=True)
class ActuatorDegradation:
    """Capacity multiplier falling from 1.0 to ``capacity_fraction`` over a ramp."""

    capacity_fraction: float
    onset_hour: float = 0.0
    ramp_hours: float = 1.0

    def capacity_multiplier_at(self, *, time_s: float) -> float:
        hours = time_s / 3600.0
        if hours <= self.onset_hour:
            return 1.0
        if hours >= self.onset_hour + self.ramp_hours:
            return self.capacity_fraction
        frac = (hours - self.onset_hour) / self.ramp_hours
        return 1.0 + frac * (self.capacity_fraction - 1.0)


@dataclass(frozen=True)
class VentOverExchange:
    """Roof-opening amplification (>1) realizing a stuck/leaky over-ventilating vent."""

    opening_multiplier: float
    onset_hour: float = 0.0
