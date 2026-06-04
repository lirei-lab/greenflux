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


def rmse(observed: Iterable[float], predicted: Iterable[float]) -> float:
    return RegressionMetrics.from_series(observed, predicted).rmse


def mae(observed: Iterable[float], predicted: Iterable[float]) -> float:
    return RegressionMetrics.from_series(observed, predicted).mae


def bias(observed: Iterable[float], predicted: Iterable[float]) -> float:
    return RegressionMetrics.from_series(observed, predicted).bias


__all__ = ["RegressionMetrics", "bias", "mae", "rmse"]
