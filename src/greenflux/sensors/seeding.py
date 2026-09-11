"""Deterministic, per-channel random streams for the sensor error chain.

Every stochastic stage draws from a generator derived from the run's seed AND the channel name, so
adding, removing or reordering a sensor cannot shift another channel's stream.
"""

from __future__ import annotations

import zlib
from collections.abc import Iterable
from dataclasses import dataclass, field

import numpy as np


def channel_rng(seed: int, channel: str) -> np.random.Generator:
    """The generator for one channel of one run.

    ``zlib.crc32``, not ``hash()``: ``PYTHONHASHSEED`` salts ``str`` hashing per process, which
    would make a seeded run irreproducible across invocations -- the exact failure this exists to
    prevent.
    """

    if seed < 0:
        raise ValueError("sensor seed must be non-negative")
    return np.random.default_rng([seed, zlib.crc32(channel.encode("utf-8"))])


@dataclass(frozen=True, eq=False)
class SensorRNGBundle:
    """One generator per measured channel for a single run. The generators advance as drawn."""

    generators: dict[str, np.random.Generator] = field(default_factory=dict)

    @classmethod
    def from_seed(cls, seed: int, channels: Iterable[str]) -> "SensorRNGBundle":
        return cls(generators={channel: channel_rng(seed, channel) for channel in channels})

    def for_channel(self, channel: str) -> np.random.Generator | None:
        return self.generators.get(channel)
