"""Per-channel residuals + diagnostic features from two forward trajectories."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

_CHANNELS = ("air_temperature_k", "vapour_pressure_pa", "co2_mg_m3")


@dataclass(frozen=True)
class ResidualBundle:
    """Aligned residual series (observed − expected) per channel + context features."""

    times_s: tuple[float, ...]
    residual: dict[str, np.ndarray]
    roof_opening: np.ndarray
    expected_saturation: int
    observed_saturation: int

    def channel_drift_magnitude(self, channel: str) -> float:
        """End-of-window mean deviation magnitude (robust to sign) for a channel."""

        series = self.residual[channel]
        tail = series[max(0, len(series) - 5) :]
        return float(abs(np.mean(tail)))

    def residual_vent_correlation(self, channel: str) -> float:
        """Pearson correlation between a channel's residual and roof opening."""

        series = self.residual[channel]
        if np.std(series) <= 1e-9 or np.std(self.roof_opening) <= 1e-9:
            return 0.0
        return float(np.corrcoef(series, self.roof_opening)[0, 1])


def _channel_value(state, channel: str) -> float:
    return float(getattr(state, channel))


def build_residuals(*, expected, observed) -> ResidualBundle:
    """Build residual series + features from aligned expected/observed forward records."""

    n = min(len(expected), len(observed))
    times = tuple(observed[i].time_s for i in range(n))
    residual = {
        ch: np.array(
            [
                _channel_value(observed[i].state, ch) - _channel_value(expected[i].state, ch)
                for i in range(n)
            ],
            dtype=float,
        )
        for ch in _CHANNELS
    }
    roof = np.array(
        [
            (observed[i].inputs.roof_opening if observed[i].inputs is not None else 0.0)
            for i in range(n)
        ],
        dtype=float,
    )

    def _sat(records):
        return sum(
            1
            for r in records
            if r.actuator is not None and getattr(r.actuator, "saturated", False)
        )

    return ResidualBundle(
        times_s=times,
        residual=residual,
        roof_opening=roof,
        expected_saturation=_sat(expected),
        observed_saturation=_sat(observed),
    )
