"""Rank statistics for small, paired, heavy-tailed samples.

The question these answer -- does one model order outcomes the way another does -- is about
ordering, not level. With a couple of dozen paths and heavy tails a single extreme value can carry
a product-moment correlation on its own, which is why the rank version is the one to gate on.
"""

from __future__ import annotations

import math
from collections.abc import Sequence


def average_ranks(values: Sequence[float]) -> list[float]:
    """1-based ascending ranks, with tied values sharing the mean of the ranks they span."""

    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    start = 0
    while start < len(order):
        end = start
        while end + 1 < len(order) and values[order[end + 1]] == values[order[start]]:
            end += 1
        shared = (start + end) / 2.0 + 1.0
        for position in range(start, end + 1):
            ranks[order[position]] = shared
        start = end + 1
    return ranks


def spearman_rank_correlation(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    """Spearman's rho: the Pearson correlation of the two samples' average ranks.

    Returns ``None`` where rho is undefined -- fewer than three pairs, or a sample whose ranks do
    not vary -- because an undefined correlation is a finding about the sample, not a number to
    be read as zero. Raises on mismatched lengths or a non-finite value, which are caller errors:
    ranking a NaN silently would order it arbitrarily.
    """

    if len(xs) != len(ys):
        raise ValueError(f"paired samples must have equal length ({len(xs)} vs {len(ys)})")
    for value in (*xs, *ys):
        if not math.isfinite(value):
            raise ValueError("rank correlation requires finite values")
    n = len(xs)
    if n < 3:
        return None
    rx, ry = average_ranks(xs), average_ranks(ys)
    mean_x, mean_y = sum(rx) / n, sum(ry) / n
    sxx = sum((r - mean_x) ** 2 for r in rx)
    syy = sum((r - mean_y) ** 2 for r in ry)
    if sxx == 0.0 or syy == 0.0:
        return None
    sxy = sum((a - mean_x) * (b - mean_y) for a, b in zip(rx, ry))
    return sxy / math.sqrt(sxx * syy)
