"""Private validation helpers for fluid-network modules."""

from __future__ import annotations

from typing import Sequence


def require_positive(name: str, value: float) -> None:
    if value <= 0:
        raise ValueError(f"{name} must be positive")


def as_tuple(name: str, values: Sequence[float], count: int) -> tuple[float, ...]:
    result = tuple(float(value) for value in values)
    if len(result) != count:
        raise ValueError(f"{name} length must match cell_count")
    return result
