"""Minimal equation-graph primitives for connected simulations."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Mapping, Sequence


@dataclass(frozen=True)
class Variable:
    name: str
    value: float
    kind: Literal["state", "derivative", "algebraic", "input", "parameter"] = "algebraic"


@dataclass(frozen=True)
class FlowPort:
    name: str
    potential: float
    flow: float = 0.0


ResidualFunction = Callable[[dict[str, float]], float]


@dataclass(frozen=True)
class Residual:
    name: str
    evaluate: ResidualFunction


@dataclass(frozen=True)
class Component:
    name: str
    residuals: tuple[Residual, ...]


@dataclass(frozen=True)
class Connection:
    name: str
    ports: tuple[str, ...]


@dataclass(frozen=True)
class PortConnection:
    """Connection metadata over named potential/flow variables."""

    name: str
    potential_variables: tuple[str, ...]
    flow_variables: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.potential_variables:
            raise ValueError("potential_variables must contain at least one variable")
        if len(self.potential_variables) != len(self.flow_variables):
            raise ValueError("potential_variables and flow_variables must have the same length")

    @property
    def port_names(self) -> tuple[str, ...]:
        return tuple(f"p{index}" for index in range(len(self.potential_variables)))

    def residuals(self) -> tuple[Residual, ...]:
        reference = self.potential_variables[0]
        residuals: list[Residual] = []
        for index, variable_name in enumerate(self.potential_variables[1:], start=1):
            residuals.append(
                Residual(
                    f"{self.port_names[index]}.potential",
                    lambda values, variable_name=variable_name, reference=reference: values[variable_name] - values[reference],
                )
            )
        residuals.append(
            Residual(
                "flow_balance",
                lambda values, flow_variables=self.flow_variables: sum(values[variable_name] for variable_name in flow_variables),
            )
        )
        return tuple(residuals)

    def as_component(self) -> Component:
        return Component(self.name, self.residuals())


@dataclass(frozen=True)
class EquationGraph:
    variables: tuple[Variable, ...]
    components: tuple[Component, ...] = ()
    connections: tuple[Connection, ...] = ()

    def values(self) -> dict[str, float]:
        return {variable.name: variable.value for variable in self.variables}

    def variable_names(self, kind: str | None = None) -> tuple[str, ...]:
        if kind is None:
            return tuple(variable.name for variable in self.variables)
        return tuple(variable.name for variable in self.variables if variable.kind == kind)

    def variable_vector(self, kind: str | None = None) -> VariableVector:
        variables = self.variables if kind is None else tuple(variable for variable in self.variables if variable.kind == kind)
        return VariableVector(
            names=tuple(variable.name for variable in variables),
            values=tuple(variable.value for variable in variables),
            kinds=tuple(variable.kind for variable in variables),
        )

    def with_values(self, values: Mapping[str, float] | Sequence[float], variable_names: Sequence[str] | None = None) -> EquationGraph:
        if isinstance(values, Mapping):
            updates = dict(values)
        else:
            names = tuple(variable_names) if variable_names is not None else self.variable_names()
            if len(names) != len(values):
                raise ValueError("variable_names and values must have the same length")
            updates = dict(zip(names, values, strict=True))

        variables = tuple(
            Variable(name=variable.name, value=updates.get(variable.name, variable.value), kind=variable.kind) for variable in self.variables
        )
        return EquationGraph(variables=variables, components=self.components, connections=self.connections)

    def residuals(self) -> dict[str, float]:
        values = self.values()
        output: dict[str, float] = {}
        for component in self.components:
            for residual in component.residuals:
                output[f"{component.name}.{residual.name}"] = residual.evaluate(values)
        return output

    def residual_vector(self) -> ResidualVector:
        residuals = self.residuals()
        return ResidualVector(names=tuple(residuals), values=tuple(residuals.values()))

    def evaluate_residual_vector(
        self,
        values: Mapping[str, float] | Sequence[float] | None = None,
        variable_names: Sequence[str] | None = None,
    ) -> ResidualVector:
        if values is None:
            return self.residual_vector()
        return self.with_values(values, variable_names=variable_names).residual_vector()

    def max_abs_residual(self) -> float:
        return self.residual_vector().max_abs()

    def finite_difference_jacobian(
        self,
        variable_names: Sequence[str] | None = None,
        *,
        step: float = 1.0e-6,
        relative_step: bool = True,
        central: bool = True,
    ) -> JacobianMatrix:
        """Return a numerical Jacobian of residuals with respect to variables."""

        if step <= 0.0:
            raise ValueError("step must be positive")
        names = tuple(variable_names) if variable_names is not None else self.variable_names()
        base_values = self.values()
        base_residuals = self.residual_vector()
        rows: list[tuple[float, ...]] = []
        for residual_index, _residual_name in enumerate(base_residuals.names):
            row: list[float] = []
            for variable_name in names:
                x0 = base_values[variable_name]
                delta = step * max(1.0, abs(x0)) if relative_step else step
                plus = dict(base_values)
                plus[variable_name] = x0 + delta
                plus_value = self.evaluate_residual_vector(plus).values[residual_index]
                if central:
                    minus = dict(base_values)
                    minus[variable_name] = x0 - delta
                    minus_value = self.evaluate_residual_vector(minus).values[residual_index]
                    row.append((plus_value - minus_value) / (2.0 * delta))
                else:
                    row.append((plus_value - base_residuals.values[residual_index]) / delta)
            rows.append(tuple(row))
        return JacobianMatrix(residual_names=base_residuals.names, variable_names=names, values=tuple(rows))

    def jacobian_sparsity(
        self,
        variable_names: Sequence[str] | None = None,
        *,
        tolerance: float = 1.0e-12,
        step: float = 1.0e-6,
    ) -> tuple[tuple[int, int], ...]:
        return self.finite_difference_jacobian(variable_names, step=step).sparsity_pattern(tolerance=tolerance)


@dataclass(frozen=True)
class VariableVector:
    names: tuple[str, ...]
    values: tuple[float, ...]
    kinds: tuple[str, ...]

    def __post_init__(self) -> None:
        if len(self.names) != len(self.values) or len(self.names) != len(self.kinds):
            raise ValueError("names, values and kinds must have the same length")

    def as_dict(self) -> dict[str, float]:
        return dict(zip(self.names, self.values, strict=True))

    def index(self, name: str) -> int:
        return self.names.index(name)


@dataclass(frozen=True)
class JacobianMatrix:
    residual_names: tuple[str, ...]
    variable_names: tuple[str, ...]
    values: tuple[tuple[float, ...], ...]

    def __post_init__(self) -> None:
        if len(self.values) != len(self.residual_names):
            raise ValueError("jacobian row count must match residual_names")
        for row in self.values:
            if len(row) != len(self.variable_names):
                raise ValueError("jacobian column count must match variable_names")

    @property
    def shape(self) -> tuple[int, int]:
        return (len(self.residual_names), len(self.variable_names))

    def as_dense(self) -> tuple[tuple[float, ...], ...]:
        return self.values

    def sparsity_pattern(self, tolerance: float = 1.0e-12) -> tuple[tuple[int, int], ...]:
        if tolerance < 0.0:
            raise ValueError("tolerance must be non-negative")
        return tuple(
            (row_index, column_index)
            for row_index, row in enumerate(self.values)
            for column_index, value in enumerate(row)
            if abs(value) > tolerance
        )


@dataclass(frozen=True)
class ResidualVector:
    names: tuple[str, ...]
    values: tuple[float, ...]

    def __post_init__(self) -> None:
        if len(self.names) != len(self.values):
            raise ValueError("names and values must have the same length")

    def as_dict(self) -> dict[str, float]:
        return dict(zip(self.names, self.values, strict=True))

    def max_abs(self) -> float:
        if not self.values:
            return 0.0
        return max(abs(value) for value in self.values)


def connection_residuals(*, potentials: dict[str, float], flows: dict[str, float], connection: Connection) -> dict[str, float]:
    """Return Modelica-style residuals for a connection set."""

    if not connection.ports:
        raise ValueError("connection must contain at least one port")
    reference = connection.ports[0]
    residuals: dict[str, float] = {}
    for port in connection.ports[1:]:
        residuals[f"{connection.name}.{port}.potential"] = potentials[port] - potentials[reference]
    residuals[f"{connection.name}.flow_balance"] = sum(flows[port] for port in connection.ports)
    return residuals
