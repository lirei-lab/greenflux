"""Regression metrics for model validation."""

from __future__ import annotations

from dataclasses import dataclass
from math import sqrt
from statistics import mean
from typing import Iterable


@dataclass(frozen=True)
class RegressionMetrics:
    count: int
    mean_observed: float
    mean_predicted: float
    rmse: float
    mae: float
    bias: float
    nrmse_mean_percent: float

    @classmethod
    def from_series(cls, observed: Iterable[float], predicted: Iterable[float]) -> "RegressionMetrics":
        pairs = tuple((float(obs), float(pred)) for obs, pred in zip(observed, predicted, strict=True))
        if not pairs:
            raise ValueError("metric series must not be empty")
        errors = tuple(pred - obs for obs, pred in pairs)
        observed_values = tuple(obs for obs, _pred in pairs)
        predicted_values = tuple(pred for _obs, pred in pairs)
        mean_observed = mean(observed_values)
        rmse_value = sqrt(mean(error * error for error in errors))
        return cls(
            count=len(pairs),
            mean_observed=mean_observed,
            mean_predicted=mean(predicted_values),
            rmse=rmse_value,
            mae=mean(abs(error) for error in errors),
            bias=mean(errors),
            nrmse_mean_percent=100.0 * rmse_value / abs(mean_observed) if mean_observed else 0.0,
        )


@dataclass(frozen=True)
class DriftMetrics:
    count: int
    duration_s: float
    initial_error: float
    final_error: float
    error_change: float
    drift_per_hour: float
    max_abs_error: float


@dataclass(frozen=True)
class WindowedRegressionMetrics:
    label: str
    start_time_s: float
    end_time_s: float
    metrics: RegressionMetrics


@dataclass(frozen=True)
class DynamicRegressionMetrics:
    """Layered validation metrics for time-aligned dynamic model signals."""

    level: RegressionMetrics
    increments: RegressionMetrics
    increment_rates_per_s: RegressionMetrics
    drift: DriftMetrics
    windows: tuple[WindowedRegressionMetrics, ...]

    @classmethod
    def from_time_series(
        cls,
        time_s: Iterable[float],
        observed: Iterable[float],
        predicted: Iterable[float],
        *,
        window_s: float | None = None,
    ) -> "DynamicRegressionMetrics":
        series = tuple(
            (float(time), float(obs), float(pred))
            for time, obs, pred in zip(time_s, observed, predicted, strict=True)
        )
        if len(series) < 2:
            raise ValueError("dynamic metric series must contain at least two samples")
        times = tuple(time for time, _obs, _pred in series)
        observed_values = tuple(obs for _time, obs, _pred in series)
        predicted_values = tuple(pred for _time, _obs, pred in series)
        for previous, current in zip(times, times[1:]):
            if current <= previous:
                raise ValueError("dynamic metric time values must be strictly increasing")

        errors = tuple(pred - obs for _time, obs, pred in series)
        duration_s = times[-1] - times[0]
        if duration_s <= 0.0:
            raise ValueError("dynamic metric duration must be positive")

        observed_increments = tuple(
            current - previous for previous, current in zip(observed_values, observed_values[1:])
        )
        predicted_increments = tuple(
            current - previous for previous, current in zip(predicted_values, predicted_values[1:])
        )
        step_durations = tuple(current - previous for previous, current in zip(times, times[1:]))
        observed_rates = tuple(delta / dt for delta, dt in zip(observed_increments, step_durations, strict=True))
        predicted_rates = tuple(delta / dt for delta, dt in zip(predicted_increments, step_durations, strict=True))

        return cls(
            level=RegressionMetrics.from_series(observed_values, predicted_values),
            increments=RegressionMetrics.from_series(observed_increments, predicted_increments),
            increment_rates_per_s=RegressionMetrics.from_series(observed_rates, predicted_rates),
            drift=DriftMetrics(
                count=len(series),
                duration_s=duration_s,
                initial_error=errors[0],
                final_error=errors[-1],
                error_change=errors[-1] - errors[0],
                drift_per_hour=(errors[-1] - errors[0]) / (duration_s / 3600.0),
                max_abs_error=max(abs(error) for error in errors),
            ),
            windows=_windowed_metrics(series, window_s=window_s),
        )


def _windowed_metrics(
    series: tuple[tuple[float, float, float], ...],
    *,
    window_s: float | None,
) -> tuple[WindowedRegressionMetrics, ...]:
    if window_s is None:
        return ()
    if window_s <= 0.0:
        raise ValueError("window_s must be positive")
    start_time_s = series[0][0]
    buckets: dict[int, list[tuple[float, float, float]]] = {}
    for item in series:
        index = int((item[0] - start_time_s) // window_s)
        buckets.setdefault(index, []).append(item)
    windows: list[WindowedRegressionMetrics] = []
    for index in sorted(buckets):
        values = buckets[index]
        relative_start_h = index * window_s / 3600.0
        relative_end_h = (index + 1) * window_s / 3600.0
        windows.append(
            WindowedRegressionMetrics(
                label=f"{relative_start_h:g}-{relative_end_h:g}h",
                start_time_s=values[0][0],
                end_time_s=values[-1][0],
                metrics=RegressionMetrics.from_series(
                    (item[1] for item in values),
                    (item[2] for item in values),
                ),
            )
        )
    return tuple(windows)


def rmse(observed: Iterable[float], predicted: Iterable[float]) -> float:
    return RegressionMetrics.from_series(observed, predicted).rmse


def mae(observed: Iterable[float], predicted: Iterable[float]) -> float:
    return RegressionMetrics.from_series(observed, predicted).mae


def bias(observed: Iterable[float], predicted: Iterable[float]) -> float:
    return RegressionMetrics.from_series(observed, predicted).bias


def dynamic_metrics(
    time_s: Iterable[float],
    observed: Iterable[float],
    predicted: Iterable[float],
    *,
    window_s: float | None = None,
) -> DynamicRegressionMetrics:
    return DynamicRegressionMetrics.from_time_series(time_s, observed, predicted, window_s=window_s)


__all__ = [
    "DriftMetrics",
    "DynamicRegressionMetrics",
    "RegressionMetrics",
    "WindowedRegressionMetrics",
    "bias",
    "dynamic_metrics",
    "mae",
    "rmse",
]
