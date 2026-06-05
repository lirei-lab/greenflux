"""Small optimization helpers for calibration workflows."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass(frozen=True)
class BoundedParameter:
    name: str
    initial_value: float
    lower_bound: float
    upper_bound: float

    def __post_init__(self) -> None:
        if self.lower_bound >= self.upper_bound:
            raise ValueError("lower_bound must be lower than upper_bound")
        if not self.lower_bound <= self.initial_value <= self.upper_bound:
            raise ValueError("initial_value must be within bounds")


@dataclass(frozen=True)
class BoundedOptimizationOptions:
    method: str = "Powell"
    tolerance: float = 1.0e-3
    max_evaluations: int | None = 80


@dataclass(frozen=True)
class OptunaOptimizationOptions:
    trials: int = 80
    sampler_seed: int | None = None
    study_name: str | None = None
    direction: str = "minimize"

    def __post_init__(self) -> None:
        if self.trials <= 0:
            raise ValueError("trials must be positive")
        if self.direction not in {"minimize", "maximize"}:
            raise ValueError("direction must be 'minimize' or 'maximize'")


@dataclass(frozen=True)
class BoundedOptimizationResult:
    parameters: dict[str, float]
    score: float
    evaluations: int
    success: bool
    message: str
    backend: str
    history: tuple[tuple[int, float, dict[str, float]], ...]
    solver_result: object | None = None


def minimize_bounded_parameters(
    objective: Callable[[dict[str, float]], float],
    parameters: tuple[BoundedParameter, ...],
    *,
    options: BoundedOptimizationOptions = BoundedOptimizationOptions(),
) -> BoundedOptimizationResult:
    """Minimize a scalar objective over bounded named parameters with SciPy."""

    names = _validate_parameters(parameters)

    try:
        from scipy.optimize import minimize
    except ModuleNotFoundError as exc:
        raise ModuleNotFoundError("Install greenflux[simulation] to use SciPy calibration") from exc

    bounds = tuple((parameter.lower_bound, parameter.upper_bound) for parameter in parameters)
    x0 = np.asarray(tuple(parameter.initial_value for parameter in parameters), dtype=float)
    history: list[tuple[int, float, dict[str, float]]] = []
    best_score = float("inf")
    best_values = _values_dict(names, x0)
    evaluations = 0

    def wrapped(values: np.ndarray) -> float:
        nonlocal best_score, best_values, evaluations
        clipped = np.asarray(
            tuple(_clip(float(value), lower, upper) for value, (lower, upper) in zip(values, bounds, strict=True)),
            dtype=float,
        )
        values_dict = _values_dict(names, clipped)
        score = float(objective(values_dict))
        evaluations += 1
        if score < best_score:
            best_score = score
            best_values = values_dict
            history.append((evaluations, score, values_dict))
        return score

    result = minimize(
        wrapped,
        x0,
        method=options.method,
        bounds=bounds,
        tol=options.tolerance,
        options={"maxfev": options.max_evaluations} if options.max_evaluations is not None else None,
    )
    final_values = _values_dict(
        names,
        np.asarray(
            tuple(_clip(float(value), lower, upper) for value, (lower, upper) in zip(result.x, bounds, strict=True)),
            dtype=float,
        ),
    )
    final_score = float(result.fun)
    if final_score < best_score:
        best_score = final_score
        best_values = final_values
    return BoundedOptimizationResult(
        parameters=best_values,
        score=best_score,
        evaluations=evaluations,
        success=bool(result.success),
        message=str(result.message),
        backend=f"scipy.optimize.minimize:{options.method}",
        history=tuple(history),
        solver_result=result,
    )


def optimize_bounded_parameters_optuna(
    objective: Callable[[dict[str, float]], float],
    parameters: tuple[BoundedParameter, ...],
    *,
    options: OptunaOptimizationOptions = OptunaOptimizationOptions(),
) -> BoundedOptimizationResult:
    """Optimize bounded named parameters with Optuna.

    Optuna is imported lazily so the core simulator remains lightweight.
    Install ``greenflux[optimization]`` to enable this backend.
    """

    names = _validate_parameters(parameters)

    try:
        import optuna
    except ModuleNotFoundError as exc:
        raise ModuleNotFoundError("Install greenflux[optimization] to use Optuna calibration") from exc

    sampler = optuna.samplers.TPESampler(seed=options.sampler_seed)
    study = optuna.create_study(
        study_name=options.study_name,
        direction=options.direction,
        sampler=sampler,
    )
    history: list[tuple[int, float, dict[str, float]]] = []

    def wrapped(trial: Any) -> float:
        values = {
            parameter.name: trial.suggest_float(parameter.name, parameter.lower_bound, parameter.upper_bound)
            for parameter in parameters
        }
        score = float(objective(values))
        history.append((len(history) + 1, score, values))
        return score

    study.optimize(wrapped, n_trials=options.trials)
    best_values = {name: float(study.best_params[name]) for name in names}
    best_score = float(study.best_value)
    ordered_history = tuple(
        sorted(
            history,
            key=lambda item: item[1],
            reverse=options.direction == "maximize",
        )
    )
    return BoundedOptimizationResult(
        parameters=best_values,
        score=best_score,
        evaluations=len(study.trials),
        success=True,
        message=f"Completed {len(study.trials)} Optuna trials",
        backend=f"optuna:{study.sampler.__class__.__name__}",
        history=ordered_history,
        solver_result=study,
    )


def _values_dict(names: tuple[str, ...], values: np.ndarray) -> dict[str, float]:
    return dict(zip(names, (float(value) for value in values), strict=True))


def _clip(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, value))


def _validate_parameters(parameters: tuple[BoundedParameter, ...]) -> tuple[str, ...]:
    if not parameters:
        raise ValueError("parameters must not be empty")
    names = tuple(parameter.name for parameter in parameters)
    if len(set(names)) != len(names):
        raise ValueError("parameter names must be unique")
    return names


__all__ = [
    "BoundedOptimizationOptions",
    "BoundedOptimizationResult",
    "BoundedParameter",
    "OptunaOptimizationOptions",
    "minimize_bounded_parameters",
    "optimize_bounded_parameters_optuna",
]
