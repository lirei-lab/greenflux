"""Parallel full-physics Monte Carlo over realized weather paths for the stochastic_mpc study.

The macro sweep (`analysis/receding_horizon.monte_carlo_modes`) is cheap but executes the linear
surrogate as the plant. This module runs the same three modes over realized paths with the FULL
simulator, one path per process, so the expectation is measured with plant-model mismatch present.
"""

from __future__ import annotations

import math
import statistics

MODES = ("open_loop", "stochastic_mpc", "deterministic_mpc")


def aggregate_physics_results(per_path: dict) -> dict:
    """Aggregate per-path realized margins into means, tails and PAIRED standard errors.

    Modes are compared on the *same* paths (common random numbers), so the differences are paired
    — which is what makes a modest number of expensive physics paths informative.
    """

    if not per_path:
        raise ValueError("per_path must be non-empty")
    order = sorted(per_path)
    margins = {mode: [per_path[i][mode] for i in order] for mode in MODES}

    def _mean(xs):
        return sum(xs) / len(xs)

    def _se(xs):
        return statistics.pstdev(xs) / math.sqrt(len(xs)) if len(xs) > 1 else 0.0

    feedback = [s - o for s, o in zip(margins["stochastic_mpc"], margins["open_loop"])]
    stochastic = [s - d for s, d in zip(margins["stochastic_mpc"], margins["deterministic_mpc"])]
    wins = sum(1 for x in stochastic if x >= 0.0)
    return {
        "n_paths": len(order),
        "per_mode_mean": {m: _mean(v) for m, v in margins.items()},
        "per_mode_std": {
            m: (statistics.pstdev(v) if len(v) > 1 else 0.0) for m, v in margins.items()
        },
        "per_mode_worst": {m: min(v) for m, v in margins.items()},
        "value_of_feedback_mean": _mean(feedback),
        "value_of_feedback_se": _se(feedback),
        "value_of_stochastic_in_loop_mean": _mean(stochastic),
        "value_of_stochastic_in_loop_se": _se(stochastic),
        "stochastic_win_rate": wins / len(order),
    }
