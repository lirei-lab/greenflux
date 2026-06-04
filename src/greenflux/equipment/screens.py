"""Screen equipment models for thermal, blackout and shade layers."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ScreenEffect:
    closure: float
    transmitted_shortwave_fraction: float
    heat_loss_multiplier: float
    light_pollution_fraction: float


@dataclass(frozen=True)
class ScreenMaterial:
    shortwave_transmissivity_open: float = 1.0
    shortwave_transmissivity_closed: float = 0.35
    heat_loss_reduction_closed: float = 0.35
    light_pollution_reduction_closed: float = 0.0

    def __post_init__(self) -> None:
        for name, value in (
            ("shortwave_transmissivity_open", self.shortwave_transmissivity_open),
            ("shortwave_transmissivity_closed", self.shortwave_transmissivity_closed),
            ("heat_loss_reduction_closed", self.heat_loss_reduction_closed),
            ("light_pollution_reduction_closed", self.light_pollution_reduction_closed),
        ):
            if not 0.0 <= value <= 1.0:
                raise ValueError(f"{name} must be in [0, 1]")

    @classmethod
    def thermal(cls) -> "ScreenMaterial":
        return cls(shortwave_transmissivity_closed=0.55, heat_loss_reduction_closed=0.35)

    @classmethod
    def blackout(cls) -> "ScreenMaterial":
        return cls(shortwave_transmissivity_closed=0.02, heat_loss_reduction_closed=0.25, light_pollution_reduction_closed=0.98)

    @classmethod
    def shade(cls, transmissivity_closed: float = 0.45) -> "ScreenMaterial":
        return cls(shortwave_transmissivity_closed=transmissivity_closed, heat_loss_reduction_closed=0.05)


@dataclass(frozen=True)
class MovableScreen:
    material: ScreenMaterial
    name: str = "screen"

    def effect(self, closure: float) -> ScreenEffect:
        closure = _clamp_fraction(closure, "closure")
        transmitted = (
            (1.0 - closure) * self.material.shortwave_transmissivity_open
            + closure * self.material.shortwave_transmissivity_closed
        )
        heat_loss_multiplier = 1.0 - closure * self.material.heat_loss_reduction_closed
        light_pollution = 1.0 - closure * self.material.light_pollution_reduction_closed
        return ScreenEffect(
            closure=closure,
            transmitted_shortwave_fraction=transmitted,
            heat_loss_multiplier=heat_loss_multiplier,
            light_pollution_fraction=light_pollution,
        )


def _clamp_fraction(value: float, name: str) -> float:
    if value != value:
        raise ValueError(f"{name} must be finite")
    return max(0.0, min(1.0, value))


__all__ = ["MovableScreen", "ScreenEffect", "ScreenMaterial"]
