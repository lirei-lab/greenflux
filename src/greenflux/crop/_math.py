"""Numerically stable helpers for crop equations."""

from __future__ import annotations

from math import exp

from greenflux.constants import clamp


def sigmoid(value: float) -> float:
    if value >= 0:
        z = exp(-value)
        return 1.0 / (1.0 + z)
    z = exp(value)
    return z / (1.0 + z)

