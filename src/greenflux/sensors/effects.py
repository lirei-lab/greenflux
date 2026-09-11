"""The six stages of the sensor error chain, as pure functions.

Applied in the physical order of a real instrument: the probe lags, the transducer is
miscalibrated, electronics add noise, the ADC quantizes and clips to range, telemetry drops or
freezes samples. Every stage is a no-op at its default parameters.
"""

from __future__ import annotations

import math

import numpy as np

_SECONDS_PER_HOUR = 3_600.0


def lag_stage(
    true_value: float, *, previous_lagged: float | None, time_constant_s: float, dt_s: float
) -> float:
    """First-order probe lag, discretised exactly for an input held constant over ``dt_s``.

    ``1 - exp(-dt/tau)`` rather than ``dt/tau``: the explicit form overshoots once ``dt`` exceeds
    ``tau``, and a sensor that rings is an error this layer would be injecting by accident. With no
    previous value the probe starts in equilibrium with the air.
    """

    if time_constant_s <= 0.0 or previous_lagged is None:
        return true_value
    weight = 1.0 - math.exp(-dt_s / time_constant_s)
    return previous_lagged + weight * (true_value - previous_lagged)


def calibration_stage(
    value: float,
    *,
    gain: float,
    bias: float,
    drift_per_hour: float,
    drift_onset_hour: float,
    elapsed_s: float,
) -> float:
    """Gain, then offset, then a drift that grows linearly from its onset and is zero before it."""

    elapsed_h = elapsed_s / _SECONDS_PER_HOUR
    drift = drift_per_hour * (elapsed_h - drift_onset_hour) if elapsed_h > drift_onset_hour else 0.0
    return gain * value + bias + drift


def noise_stage(value: float, *, sigma: float, rng: np.random.Generator | None) -> float:
    """Additive gaussian noise. Draws nothing when ``sigma`` is zero."""

    if sigma <= 0.0:
        return value
    if rng is None:
        raise ValueError("a noise stage needs a random generator")
    return value + float(rng.normal(0.0, sigma))


def quantization_stage(value: float, *, resolution: float) -> float:
    """Round to the nearest multiple of ``resolution``; zero means unquantized."""

    if resolution <= 0.0:
        return value
    return round(value / resolution) * resolution


def range_stage(value: float, *, range_min: float | None, range_max: float | None) -> float:
    """Clip to the instrument's measuring range."""

    if range_min is not None and value < range_min:
        return range_min
    if range_max is not None and value > range_max:
        return range_max
    return value


def availability_stage(
    value: float,
    *,
    last_valid: float | None,
    dropout_probability: float,
    freeze_onset_hour: float | None,
    elapsed_s: float,
    rng: np.random.Generator | None,
) -> tuple[float, bool, bool, float | None]:
    """Dropout and freezing. Returns ``(value, valid, frozen, last_valid)``.

    The dropout draw is taken whenever dropout is enabled, even on a frozen sample, so the stream
    advances once per sample regardless of which branch wins. A dropped sample holds the last valid
    value; with none yet, it carries the computed value but is still flagged invalid, rather than
    borrowing the true state a real controller would never see. A frozen sensor keeps reporting --
    it is valid, and wrong -- the value it held when the freeze began.
    """

    dropped = False
    if dropout_probability > 0.0:
        if rng is None:
            raise ValueError("a dropout stage needs a random generator")
        dropped = float(rng.random()) < dropout_probability

    frozen = (
        freeze_onset_hour is not None
        and last_valid is not None
        and elapsed_s / _SECONDS_PER_HOUR >= freeze_onset_hour
    )
    if frozen:
        return last_valid, True, True, last_valid
    if dropped:
        return (value if last_valid is None else last_valid), False, False, last_valid
    return value, True, False, value
