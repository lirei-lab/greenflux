"""Envelope heat-transfer component models."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EnvelopeBoundary:
    name: str
    area_m2: float
    u_w_m2_k: float
    outdoor_exposure_fraction: float = 1.0

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("envelope boundary name must not be empty")
        if self.area_m2 <= 0.0:
            raise ValueError("envelope boundary area_m2 must be positive")
        if self.u_w_m2_k < 0.0:
            raise ValueError("envelope boundary u_w_m2_k must be non-negative")
        if not 0.0 <= self.outdoor_exposure_fraction <= 1.0:
            raise ValueError("envelope boundary outdoor_exposure_fraction must be in [0, 1]")

    @property
    def conductance_w_k(self) -> float:
        return self.area_m2 * self.u_w_m2_k * self.outdoor_exposure_fraction

    def heat_loss_w(self, *, inside_temperature_k: float, outside_temperature_k: float) -> float:
        return self.conductance_w_k * (inside_temperature_k - outside_temperature_k)


@dataclass(frozen=True)
class EnvelopeBoundaryHeatLoss:
    name: str
    heat_loss_w: float
    heat_loss_w_m2: float
    conductance_w_k: float
    outdoor_exposure_fraction: float


@dataclass(frozen=True)
class EnvelopeAssembly:
    floor_area_m2: float
    boundaries: tuple[EnvelopeBoundary, ...]

    def __post_init__(self) -> None:
        if self.floor_area_m2 <= 0.0:
            raise ValueError("floor_area_m2 must be positive")
        if not self.boundaries:
            raise ValueError("envelope assembly boundaries must not be empty")
        for boundary in self.boundaries:
            boundary.__post_init__()

    @property
    def total_conductance_w_k(self) -> float:
        return sum(boundary.conductance_w_k for boundary in self.boundaries)

    @property
    def effective_u_w_m2_k(self) -> float:
        return self.total_conductance_w_k / self.floor_area_m2

    def heat_loss_w_m2(self, *, inside_temperature_k: float, outside_temperature_k: float) -> float:
        return sum(
            result.heat_loss_w_m2
            for result in self.boundary_heat_losses(
                inside_temperature_k=inside_temperature_k,
                outside_temperature_k=outside_temperature_k,
            )
        )

    def boundary_heat_losses(
        self,
        *,
        inside_temperature_k: float,
        outside_temperature_k: float,
    ) -> tuple[EnvelopeBoundaryHeatLoss, ...]:
        return tuple(
            EnvelopeBoundaryHeatLoss(
                name=boundary.name,
                heat_loss_w=heat_loss_w,
                heat_loss_w_m2=heat_loss_w / self.floor_area_m2,
                conductance_w_k=boundary.conductance_w_k,
                outdoor_exposure_fraction=boundary.outdoor_exposure_fraction,
            )
            for boundary in self.boundaries
            for heat_loss_w in (
                boundary.heat_loss_w(
                    inside_temperature_k=inside_temperature_k,
                    outside_temperature_k=outside_temperature_k,
                ),
            )
        )


__all__ = ["EnvelopeAssembly", "EnvelopeBoundary", "EnvelopeBoundaryHeatLoss"]
