"""Irrigation and fertigation equipment models."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FertigationSolution:
    ec_ds_m: float | None = None
    ph: float | None = None
    nutrient_concentration_mg_l: dict[str, float] | None = None

    def __post_init__(self) -> None:
        if self.ec_ds_m is not None and self.ec_ds_m < 0.0:
            raise ValueError("ec_ds_m must be non-negative")
        if self.ph is not None and not 0.0 <= self.ph <= 14.0:
            raise ValueError("ph must be in [0, 14]")
        if self.nutrient_concentration_mg_l is not None:
            for nutrient, value in self.nutrient_concentration_mg_l.items():
                if value < 0.0:
                    raise ValueError(f"nutrient concentration for {nutrient} must be non-negative")


@dataclass(frozen=True)
class IrrigationOutput:
    water_kg_m2: float
    duration_s: float
    drain_target_fraction: float | None = None
    solution: FertigationSolution | None = None


@dataclass(frozen=True)
class DripperLine:
    emitter_flow_l_h: float
    emitters_per_m2: float
    uniformity: float = 0.9

    def __post_init__(self) -> None:
        if self.emitter_flow_l_h < 0.0:
            raise ValueError("emitter_flow_l_h must be non-negative")
        if self.emitters_per_m2 < 0.0:
            raise ValueError("emitters_per_m2 must be non-negative")
        if not 0.0 <= self.uniformity <= 1.0:
            raise ValueError("uniformity must be in [0, 1]")

    @property
    def max_flow_kg_m2_s(self) -> float:
        return self.emitter_flow_l_h * self.emitters_per_m2 / 3600.0

    def irrigate(
        self,
        *,
        duration_s: float,
        control: float = 1.0,
        solution: FertigationSolution | None = None,
        drain_target_fraction: float | None = None,
    ) -> IrrigationOutput:
        if duration_s < 0.0:
            raise ValueError("duration_s must be non-negative")
        control = max(0.0, min(1.0, control))
        if drain_target_fraction is not None and not 0.0 <= drain_target_fraction <= 1.0:
            raise ValueError("drain_target_fraction must be in [0, 1]")
        water = self.max_flow_kg_m2_s * control * self.uniformity * duration_s
        return IrrigationOutput(
            water_kg_m2=water,
            duration_s=duration_s,
            drain_target_fraction=drain_target_fraction,
            solution=solution,
        )


@dataclass(frozen=True)
class IrrigationEvent:
    start_s: float
    duration_s: float
    control: float = 1.0
    solution: FertigationSolution | None = None
    drain_target_fraction: float | None = None

    def __post_init__(self) -> None:
        if self.start_s < 0.0:
            raise ValueError("start_s must be non-negative")
        if self.duration_s < 0.0:
            raise ValueError("duration_s must be non-negative")
        if not 0.0 <= self.control <= 1.0:
            raise ValueError("control must be in [0, 1]")

    def applies_at(self, time_s: float) -> bool:
        return self.start_s <= time_s < self.start_s + self.duration_s


__all__ = ["DripperLine", "FertigationSolution", "IrrigationEvent", "IrrigationOutput"]
