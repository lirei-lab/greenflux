"""Equipment sizing helpers expressed on the simulator's floor-area basis."""

from __future__ import annotations

from dataclasses import dataclass


def capacity_per_floor_area(total_capacity: float, floor_area_m2: float) -> float:
    """Convert an absolute equipment capacity to a per-floor-area capacity."""

    if total_capacity < 0.0:
        raise ValueError("total_capacity must be non-negative")
    if floor_area_m2 <= 0.0:
        raise ValueError("floor_area_m2 must be positive")
    return total_capacity / floor_area_m2


def total_capacity_from_floor_area(capacity_per_m2: float, floor_area_m2: float) -> float:
    """Convert a per-floor-area equipment capacity to an absolute capacity."""

    if capacity_per_m2 < 0.0:
        raise ValueError("capacity_per_m2 must be non-negative")
    if floor_area_m2 <= 0.0:
        raise ValueError("floor_area_m2 must be positive")
    return capacity_per_m2 * floor_area_m2


@dataclass(frozen=True)
class FloorAreaSizingBasis:
    """Sizing basis for equipment whose equations are normalized by floor area."""

    floor_area_m2: float

    def __post_init__(self) -> None:
        if self.floor_area_m2 <= 0.0:
            raise ValueError("floor_area_m2 must be positive")

    def per_area(self, total_capacity: float) -> float:
        return capacity_per_floor_area(total_capacity, self.floor_area_m2)

    def total(self, capacity_per_m2: float) -> float:
        return total_capacity_from_floor_area(capacity_per_m2, self.floor_area_m2)


__all__ = [
    "FloorAreaSizingBasis",
    "capacity_per_floor_area",
    "total_capacity_from_floor_area",
]
