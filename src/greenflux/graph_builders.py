"""Reusable equation-graph assembly helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from greenflux.graph import PortConnection, Residual, Variable


@dataclass(frozen=True)
class TwoPortFlowSpec:
    component_name: str
    flow_variable: str
    source_potential_variable: str
    sink_potential_variable: str
    source_node: str
    sink_node: str
    potential_suffix: str
    flow_suffix: str
    flow_scale: float = 1.0


@dataclass(frozen=True)
class TwoPortFlowAssembly:
    variables: tuple[Variable, ...]
    residuals: tuple[Residual, ...]
    connections: tuple[PortConnection, ...]


def assemble_two_port_flow(spec: TwoPortFlowSpec, *, values: Mapping[str, float]) -> TwoPortFlowAssembly:
    """Create variables and residuals for a signed two-port component flow."""

    required = (spec.flow_variable, spec.source_potential_variable, spec.sink_potential_variable)
    missing = tuple(name for name in required if name not in values)
    if missing:
        raise KeyError(f"missing graph variables for two-port flow: {', '.join(missing)}")

    flow_value = values[spec.flow_variable] * spec.flow_scale
    source_node_potential = f"{spec.source_node}.port.{spec.component_name}.{spec.potential_suffix}"
    sink_node_potential = f"{spec.sink_node}.port.{spec.component_name}.{spec.potential_suffix}"
    source_component_potential = f"{spec.component_name}.{spec.source_node}.{spec.potential_suffix}"
    sink_component_potential = f"{spec.component_name}.{spec.sink_node}.{spec.potential_suffix}"
    source_node_flow = f"{spec.source_node}.port.{spec.component_name}.{spec.flow_suffix}"
    sink_node_flow = f"{spec.sink_node}.port.{spec.component_name}.{spec.flow_suffix}"
    source_component_flow = f"{spec.component_name}.{spec.source_node}.{spec.flow_suffix}"
    sink_component_flow = f"{spec.component_name}.{spec.sink_node}.{spec.flow_suffix}"

    variables = (
        Variable(source_node_potential, values[spec.source_potential_variable], "algebraic"),
        Variable(sink_node_potential, values[spec.sink_potential_variable], "algebraic"),
        Variable(source_component_potential, values[spec.source_potential_variable], "algebraic"),
        Variable(sink_component_potential, values[spec.sink_potential_variable], "algebraic"),
        Variable(source_node_flow, flow_value, "algebraic"),
        Variable(sink_node_flow, -flow_value, "algebraic"),
        Variable(source_component_flow, -flow_value, "algebraic"),
        Variable(sink_component_flow, flow_value, "algebraic"),
    )
    connections = (
        PortConnection(
            f"connect.{spec.source_node}.{spec.component_name}",
            (source_node_potential, source_component_potential),
            (source_node_flow, source_component_flow),
        ),
        PortConnection(
            f"connect.{spec.sink_node}.{spec.component_name}",
            (sink_node_potential, sink_component_potential),
            (sink_node_flow, sink_component_flow),
        ),
    )
    residuals = (
        Residual(
            f"{spec.component_name}.{spec.source_node}_flow",
            lambda values, source_component_flow=source_component_flow, flow_variable=spec.flow_variable, flow_scale=spec.flow_scale: values[
                source_component_flow
            ]
            + values[flow_variable] * flow_scale,
        ),
        Residual(
            f"{spec.component_name}.{spec.sink_node}_flow",
            lambda values, sink_component_flow=sink_component_flow, flow_variable=spec.flow_variable, flow_scale=spec.flow_scale: values[
                sink_component_flow
            ]
            - values[flow_variable] * flow_scale,
        ),
        Residual(
            f"{spec.component_name}.component_balance",
            lambda values, source_component_flow=source_component_flow, sink_component_flow=sink_component_flow: values[source_component_flow]
            + values[sink_component_flow],
        ),
    )
    return TwoPortFlowAssembly(variables=variables, residuals=residuals, connections=connections)
