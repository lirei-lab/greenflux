"""Stress-window selection for numerical clipping diagnostics."""

from __future__ import annotations

from dataclasses import dataclass
from statistics import mean

from greenflux.io.calibration_data import CalibrationClimateRecord


@dataclass(frozen=True)
class HumidityStressWindow:
    """Measured high-humidity window used to stress greenhouse simulations."""

    label: str
    start_s: float
    stop_s: float
    sample_count: int
    mean_indoor_relative_humidity_percent: float
    max_indoor_relative_humidity_percent: float
    mean_outside_relative_humidity_percent: float
    mean_indoor_temperature_c: float
    mean_indoor_co2_ppm: float
    initial_indoor_temperature_c: float
    initial_indoor_relative_humidity_percent: float
    initial_indoor_co2_ppm: float

    def as_dict(self) -> dict[str, float | int | str]:
        return {
            "label": self.label,
            "start_s": self.start_s,
            "stop_s": self.stop_s,
            "sample_count": self.sample_count,
            "mean_indoor_relative_humidity_percent": self.mean_indoor_relative_humidity_percent,
            "max_indoor_relative_humidity_percent": self.max_indoor_relative_humidity_percent,
            "mean_outside_relative_humidity_percent": self.mean_outside_relative_humidity_percent,
            "mean_indoor_temperature_c": self.mean_indoor_temperature_c,
            "mean_indoor_co2_ppm": self.mean_indoor_co2_ppm,
            "initial_indoor_temperature_c": self.initial_indoor_temperature_c,
            "initial_indoor_relative_humidity_percent": self.initial_indoor_relative_humidity_percent,
            "initial_indoor_co2_ppm": self.initial_indoor_co2_ppm,
        }


def select_high_humidity_windows(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    period_days: float = 1.0,
    stride_days: float | None = None,
    top_n: int = 3,
    min_coverage_fraction: float = 0.9,
) -> tuple[HumidityStressWindow, ...]:
    """Return non-overlapping measured windows ranked by mean indoor RH."""

    if period_days <= 0.0:
        raise ValueError("period_days must be positive")
    if stride_days is not None and stride_days <= 0.0:
        raise ValueError("stride_days must be positive")
    if top_n <= 0:
        raise ValueError("top_n must be positive")
    if not 0.0 < min_coverage_fraction <= 1.0:
        raise ValueError("min_coverage_fraction must be in (0, 1]")
    if len(records) < 3:
        return ()

    period_s = period_days * 86400.0
    stride_s = (period_days if stride_days is None else stride_days) * 86400.0
    expected_samples = max(1, round(period_s / _median_record_step_s(records)))
    min_samples = max(3, round(expected_samples * min_coverage_fraction))

    candidates: list[HumidityStressWindow] = []
    start_s = records[0].time_s
    final_s = records[-1].time_s
    window_start = start_s
    while window_start + period_s <= final_s + 1.0e-9:
        window_stop = window_start + period_s
        window_records = tuple(record for record in records if window_start <= record.time_s <= window_stop)
        window = _humidity_stress_window(window_records, label=f"humidity_stress_{len(candidates) + 1:02d}")
        if window is not None and window.sample_count >= min_samples:
            candidates.append(window)
        window_start += stride_s

    ranked = sorted(
        candidates,
        key=lambda item: (item.mean_indoor_relative_humidity_percent, item.max_indoor_relative_humidity_percent),
        reverse=True,
    )
    selected: list[HumidityStressWindow] = []
    for candidate in ranked:
        if any(_overlaps(candidate, accepted) for accepted in selected):
            continue
        selected.append(candidate)
        if len(selected) >= top_n:
            break
    return tuple(
        HumidityStressWindow(
            label=f"humidity_stress_{index:02d}",
            start_s=window.start_s,
            stop_s=window.stop_s,
            sample_count=window.sample_count,
            mean_indoor_relative_humidity_percent=window.mean_indoor_relative_humidity_percent,
            max_indoor_relative_humidity_percent=window.max_indoor_relative_humidity_percent,
            mean_outside_relative_humidity_percent=window.mean_outside_relative_humidity_percent,
            mean_indoor_temperature_c=window.mean_indoor_temperature_c,
            mean_indoor_co2_ppm=window.mean_indoor_co2_ppm,
            initial_indoor_temperature_c=window.initial_indoor_temperature_c,
            initial_indoor_relative_humidity_percent=window.initial_indoor_relative_humidity_percent,
            initial_indoor_co2_ppm=window.initial_indoor_co2_ppm,
        )
        for index, window in enumerate(sorted(selected, key=lambda item: item.start_s), start=1)
    )


def _humidity_stress_window(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    label: str,
) -> HumidityStressWindow | None:
    indoor_rh = tuple(
        record.indoor_relative_humidity_percent
        for record in records
        if record.indoor_relative_humidity_percent is not None
    )
    outside_rh = tuple(
        record.outside_relative_humidity_percent
        for record in records
        if record.outside_relative_humidity_percent is not None
    )
    indoor_temperature = tuple(
        record.indoor_temperature_c
        for record in records
        if record.indoor_temperature_c is not None
    )
    indoor_co2 = tuple(record.indoor_co2_ppm for record in records if record.indoor_co2_ppm is not None)
    if not records or not indoor_rh:
        return None
    return HumidityStressWindow(
        label=label,
        start_s=records[0].time_s,
        stop_s=records[-1].time_s,
        sample_count=len(records),
        mean_indoor_relative_humidity_percent=mean(indoor_rh),
        max_indoor_relative_humidity_percent=max(indoor_rh),
        mean_outside_relative_humidity_percent=mean(outside_rh) if outside_rh else 0.0,
        mean_indoor_temperature_c=mean(indoor_temperature) if indoor_temperature else 0.0,
        mean_indoor_co2_ppm=mean(indoor_co2) if indoor_co2 else 0.0,
        initial_indoor_temperature_c=_first_value(
            indoor_temperature,
            fallback=mean(indoor_temperature) if indoor_temperature else 20.0,
        ),
        initial_indoor_relative_humidity_percent=_first_value(indoor_rh, fallback=mean(indoor_rh)),
        initial_indoor_co2_ppm=_first_value(indoor_co2, fallback=mean(indoor_co2) if indoor_co2 else 400.0),
    )


def _median_record_step_s(records: tuple[CalibrationClimateRecord, ...]) -> float:
    steps = sorted(
        record.time_s - previous.time_s
        for previous, record in zip(records, records[1:], strict=False)
        if record.time_s > previous.time_s
    )
    if not steps:
        return 300.0
    return steps[len(steps) // 2]


def _overlaps(left: HumidityStressWindow, right: HumidityStressWindow) -> bool:
    return left.start_s < right.stop_s and right.start_s < left.stop_s


def _first_value(values: tuple[float, ...], *, fallback: float) -> float:
    return values[0] if values else fallback


__all__ = ["HumidityStressWindow", "select_high_humidity_windows"]
