"""SciPy-backed simulation adapters."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

from greenflux.graph import EquationGraph


VectorDerivative = Callable[[float, NDArray[np.float64]], Sequence[float]]
SCIPY_IVP_METHODS = frozenset(("RK23", "RK45", "DOP853", "Radau", "BDF", "LSODA"))


@dataclass(frozen=True)
class ScipyIVPOptions:
    method: str = "RK45"
    relative_tolerance: float = 1e-6
    # Widening to NDArray breaks the auto-generated __eq__/__hash__ (numpy `==`
    # returns an array; arrays are unhashable), so callers must not compare or
    # hash ScipyIVPOptions. No caller does today, so __eq__/__hash__ are left
    # auto-generated rather than hand-written.
    absolute_tolerance: float | NDArray[np.float64] = 1e-9
    dense_output: bool = False
    max_step_s: float = np.inf
    first_step_s: float | None = None
    vectorized: bool = False

    def __post_init__(self) -> None:
        if self.method not in SCIPY_IVP_METHODS:
            raise ValueError(f"method must be one of {', '.join(sorted(SCIPY_IVP_METHODS))}")
        if self.relative_tolerance <= 0.0:
            raise ValueError("relative_tolerance must be positive")
        atol = np.asarray(self.absolute_tolerance, dtype=float)
        if not np.all(np.isfinite(atol)) or np.any(atol <= 0.0):
            raise ValueError("absolute_tolerance values must be positive and finite")
        if self.max_step_s <= 0.0:
            raise ValueError("max_step_s must be positive")
        if self.first_step_s is not None and self.first_step_s <= 0.0:
            raise ValueError("first_step_s must be positive")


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

    @property
    def evaluation_count(self) -> int:
        return int(getattr(self.solver_result, "nfev", 0))

    @property
    def jacobian_evaluation_count(self) -> int:
        return int(getattr(self.solver_result, "njev", 0))

    @property
    def lu_decomposition_count(self) -> int:
        return int(getattr(self.solver_result, "nlu", 0))

    @property
    def status(self) -> int:
        return int(getattr(self.solver_result, "status", 0))

    @property
    def event_times(self) -> tuple[tuple[float, ...], ...]:
        events = getattr(self.solver_result, "t_events", None)
        if events is None:
            return ()
        return tuple(tuple(float(value) for value in event) for event in events)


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
    jacobian: Any = None,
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
    if y0.size == 0:
        raise ValueError("initial_state must contain at least one value")
    if not np.all(np.isfinite(y0)):
        raise ValueError("initial_state values must be finite")
    atol = np.asarray(options.absolute_tolerance, dtype=float)
    if atol.ndim == 1 and atol.size != y0.size:
        raise ValueError(
            f"absolute_tolerance vector length {atol.size} must match state size {y0.size}"
        )
    t_eval = None if t_eval_s is None else np.asarray(tuple(t_eval_s), dtype=float)
    if t_eval is not None:
        if np.any(t_eval < start_s) or np.any(t_eval > stop_s):
            raise ValueError("t_eval_s values must lie within [start_s, stop_s]")
        if np.any(np.diff(t_eval) <= 0.0):
            raise ValueError("t_eval_s values must be strictly increasing")

    def checked_derivative(time_s: float, state: NDArray[np.float64]) -> NDArray[np.float64]:
        values = np.asarray(tuple(derivative(time_s, state)), dtype=float)
        if values.shape != y0.shape:
            raise ValueError(f"derivative must return shape {y0.shape}, got {values.shape}")
        if not np.all(np.isfinite(values)):
            raise ValueError("derivative returned non-finite values")
        return values

    solve_kwargs = {
        "method": options.method,
        "t_eval": t_eval,
        "rtol": options.relative_tolerance,
        "atol": options.absolute_tolerance,
        "dense_output": options.dense_output,
        "max_step": options.max_step_s,
        "first_step": options.first_step_s,
        "vectorized": options.vectorized,
        "events": events,
    }
    if jacobian is not None:
        solve_kwargs["jac"] = jacobian
    result = solve_ivp(
        checked_derivative,
        (start_s, stop_s),
        y0,
        **solve_kwargs,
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
