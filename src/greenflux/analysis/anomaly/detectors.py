"""Pure change-detection primitives over a 1-D residual series.

CUSUM catches slow drifts (accumulating small deviations); the windowed z-score catches
abrupt steps against a trailing baseline. Both return the first alarm index or None.
"""

from __future__ import annotations

import numpy as np


def cusum_first_alarm(series, *, slack: float, threshold: float) -> int | None:
    """One-sided CUSUM on the deviation from the running start.

    ``slack`` is the allowed per-step drift (deadband); ``threshold`` is the alarm level
    on the accumulated positive/negative sum. Returns the first index that trips.
    """

    values = np.asarray(series, dtype=float)
    pos = 0.0
    neg = 0.0
    for i, x in enumerate(values):
        pos = max(0.0, pos + x - slack)
        neg = min(0.0, neg + x + slack)
        if pos > threshold or -neg > threshold:
            return i
    return None


def windowed_zscore_first_alarm(series, *, window: int, threshold: float) -> int | None:
    """Flag the first sample whose z-score against the trailing ``window`` exceeds threshold."""

    values = np.asarray(series, dtype=float)
    for i in range(window, len(values)):
        baseline = values[i - window : i]
        std = float(np.std(baseline))
        if std <= 1e-9:
            if abs(values[i] - float(np.mean(baseline))) > threshold * 1e-3:
                return i
            continue
        z = abs(values[i] - float(np.mean(baseline))) / std
        if z > threshold:
            return i
    return None
