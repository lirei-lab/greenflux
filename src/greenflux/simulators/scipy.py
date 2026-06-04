"""SciPy-backed simulation adapters."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

from greenflux.graph import EquationGraph


VectorDerivative = Callable[[float, NDArray[np.float64]], Sequence[float]]


@dataclass(frozen=True)
class ScipyIVPOptions:
    method: str = "RK45"
    relative_tolerance: float = 1e-6
    absolute_tolerance: float = 1e-9
    dense_output: bool = False
    max_step_s: float = np.inf


@dataclass(frozen=True)
class ScipyIVPResult:
    time_s: tuple[float, ...]
    states: NDArray[np.float64]
    success: bool
    message: str
    solver_result: Any

    @property
    def final_state(self) -> NDArray[np.float64]:
        return self.states[:, -1]


@dataclass(frozen=True)
class ScipyResidualOptions:
    method: str = "trf"
    tolerance: float = 1e-10
    max_evaluations: int | None = None
    use_jacobian: bool = True


@dataclass(frozen=True)
class ScipyResidualResult:
    variable_names: tuple[str, ...]
    values: NDArray[np.float64]
    residual_names: tuple[str, ...]
    residuals: NDArray[np.float64]
    success: bool
    message: str
    solver_result: Any

    def values_dict(self) -> dict[str, float]:
        return dict(zip(self.variable_names, (float(value) for value in self.values), strict=True))

    @property
    def max_abs_residual(self) -> float:
        if self.residuals.size == 0:
            return 0.0
        return float(np.max(np.abs(self.residuals)))


def simulate_ivp(
    derivative: VectorDerivative,
    *,
    initial_state: Sequence[float],
    start_s: float,
    stop_s: float,
    t_eval_s: Sequence[float] | None = None,
    options: ScipyIVPOptions = ScipyIVPOptions(),
    events: Any = None,
) -> ScipyIVPResult:
    """Integrate a vector ODE using :func:`scipy.integrate.solve_ivp`.

    This adapter is intentionally vector-based. Domain models can keep rich
    dataclass states and expose a small pack/unpack layer when they need stiff
    or event-aware integration.
    """

    try:
        from scipy.integrate import solve_ivp
    except ModuleNotFoundError as exc:
        raise ModuleNotFoundError("Install greenflux[simulation] to use SciPy simulators") from exc

    if stop_s < start_s:
        raise ValueError("stop_s must be greater than or equal to start_s")
    y0 = np.asarray(tuple(initial_state), dtype=float)
    if y0.ndim != 1:
        raise ValueError("initial_state must be one-dimensional")
    t_eval = None if t_eval_s is None else np.asarray(tuple(t_eval_s), dtype=float)
    if t_eval is not None:
        if np.any(t_eval < start_s) or np.any(t_eval > stop_s):
            raise ValueError("t_eval_s values must lie within [start_s, stop_s]")
        if np.any(np.diff(t_eval) < 0.0):
            raise ValueError("t_eval_s values must be sorted")

    result = solve_ivp(
        derivative,
        (start_s, stop_s),
        y0,
        method=options.method,
        t_eval=t_eval,
        rtol=options.relative_tolerance,
        atol=options.absolute_tolerance,
        dense_output=options.dense_output,
        max_step=options.max_step_s,
        events=events,
    )
    return ScipyIVPResult(
        time_s=tuple(float(value) for value in result.t),
        states=result.y,
        success=bool(result.success),
        message=str(result.message),
        solver_result=result,
    )


def solve_residual_graph(
    graph: EquationGraph,
    *,
    variable_names: Sequence[str],
    initial_values: Sequence[float] | None = None,
    options: ScipyResidualOptions = ScipyResidualOptions(),
) -> ScipyResidualResult:
    """Solve selected graph variables by driving residuals toward zero."""

    try:
        from scipy.optimize import least_squares
    except ModuleNotFoundError as exc:
        raise ModuleNotFoundError("Install greenflux[simulation] to use SciPy residual solvers") from exc

    names = tuple(variable_names)
    if not names:
        raise ValueError("variable_names must contain at least one variable")
    base_values = graph.values()
    missing = tuple(name for name in names if name not in base_values)
    if missing:
        raise KeyError(f"unknown graph variables: {', '.join(missing)}")
    x0 = np.asarray(
        tuple(base_values[name] for name in names) if initial_values is None else tuple(initial_values),
        dtype=float,
    )
    if x0.ndim != 1 or x0.size != len(names):
        raise ValueError("initial_values must be one-dimensional and match variable_names")

    def residual(values: NDArray[np.float64]) -> NDArray[np.float64]:
        vector = graph.evaluate_residual_vector(tuple(float(value) for value in values), variable_names=names)
        return np.asarray(vector.values, dtype=float)

    if options.use_jacobian:

        def jacobian(values: NDArray[np.float64]) -> NDArray[np.float64]:
            updated = graph.with_values(tuple(float(value) for value in values), variable_names=names)
            return np.asarray(updated.finite_difference_jacobian(names).values, dtype=float)

    else:
        jacobian = "2-point"

    result = least_squares(
        residual,
        x0,
        jac=jacobian,
        method=options.method,
        ftol=options.tolerance,
        xtol=options.tolerance,
        gtol=options.tolerance,
        max_nfev=options.max_evaluations,
    )
    final_graph = graph.with_values(tuple(float(value) for value in result.x), variable_names=names)
    final_residual = final_graph.residual_vector()
    return ScipyResidualResult(
        variable_names=names,
        values=result.x,
        residual_names=final_residual.names,
        residuals=np.asarray(final_residual.values, dtype=float),
        success=bool(result.success),
        message=str(result.message),
        solver_result=result,
    )
