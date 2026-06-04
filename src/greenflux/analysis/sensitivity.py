"""Small deterministic parameter-sweep utilities."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import product
from typing import Any, TypeVar


ParameterT = TypeVar("ParameterT")
ResultT = TypeVar("ResultT")


@dataclass(frozen=True)
class SweepCase:
    overrides: dict[str, float]
    metrics: dict[str, float]


def parameter_grid(grid: Mapping[str, Sequence[float]]) -> tuple[dict[str, float], ...]:
    """Expand a mapping of parameter values into deterministic grid cases."""

    keys = tuple(sorted(grid))
    if not keys:
        return ({},)
    for key in keys:
        if not grid[key]:
            raise ValueError(f"parameter grid for {key!r} must not be empty")
    return tuple(dict(zip(keys, values)) for values in product(*(grid[key] for key in keys)))


def dataclass_parameter_sweep(
    base_parameters: ParameterT,
    grid: Mapping[str, Sequence[float]],
    simulate: Callable[[ParameterT], ResultT],
    metrics: Mapping[str, Callable[[ResultT], float]],
) -> tuple[SweepCase, ...]:
    """Run simulations for a dataclass parameter grid and collect metrics."""

    if not metrics:
        raise ValueError("metrics must not be empty")
    cases: list[SweepCase] = []
    for overrides in parameter_grid(grid):
        parameters = replace(base_parameters, **overrides)
        result = simulate(parameters)
        cases.append(
            SweepCase(
                overrides=overrides,
                metrics={name: float(metric(result)) for name, metric in metrics.items()},
            )
        )
    return tuple(cases)
