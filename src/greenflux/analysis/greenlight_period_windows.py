"""Pure record-window splitting for GreenLight replay validation.

This module holds only ``split_greenlight_records_into_periods`` so that both
``greenlight_periods`` (the period-sufficiency orchestrator) and
``greenlight_validation`` (the drift-check / OOS comparator) can depend on it
without importing each other. Keeping the helper here breaks the analysis-layer
import cycle enforced by ``tests/test_architecture.py`` (the test treats any
``from greenflux...`` statement, at any scope, as an import edge, so a function
local lazy import does not suffice). The helper depends only on
``CalibrationClimateRecord`` and the standard library.
"""

from __future__ import annotations

from greenflux.io.calibration_data import CalibrationClimateRecord


def split_greenlight_records_into_periods(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    period_days: float,
    stride_days: float | None = None,
    max_periods: int | None = None,
) -> tuple[tuple[CalibrationClimateRecord, ...], ...]:
    if period_days <= 0.0:
        raise ValueError("period_days must be positive")
    selected_stride_days = period_days if stride_days is None else stride_days
    if selected_stride_days <= 0.0:
        raise ValueError("stride_days must be positive")
    if max_periods is not None and max_periods <= 0:
        raise ValueError("max_periods must be positive")
    if len(records) < 3:
        return ()

    start_time_s = records[0].time_s
    final_time_s = records[-1].time_s
    period_s = period_days * 86400.0
    stride_s = selected_stride_days * 86400.0
    periods: list[tuple[CalibrationClimateRecord, ...]] = []
    window_start = start_time_s
    while window_start + period_s <= final_time_s + 1.0e-9:
        window_end = window_start + period_s
        # WR-05: bounds are inclusive on BOTH ends by design. A record landing exactly on
        # a window boundary is therefore shared between window k (as its ``window_end``)
        # and window k+1 (as its ``window_start``) whenever ``stride <= period`` — a
        # 1-sample boundary overlap that very slightly inflates ``sample_count`` at the
        # seam. Kept inclusive-both-ends intentionally: this splitter feeds committed and
        # validated period/audit artifacts, and switching the upper bound to exclusive
        # ``<`` would change window membership (and those published numbers). Real GreenLight
        # replay timestamps do not land exactly on computed float boundaries in practice.
        period_records = tuple(record for record in records if window_start <= record.time_s <= window_end)
        if len(period_records) >= 3:
            periods.append(period_records)
        if max_periods is not None and len(periods) >= max_periods:
            break
        window_start += stride_s
    return tuple(periods)


__all__ = ["split_greenlight_records_into_periods"]
