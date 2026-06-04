"""Reusable port/state objects mirroring Greenhouses interfaces."""

from __future__ import annotations

from dataclasses import dataclass

from greenflux.graph import Connection, connection_residuals


@dataclass(frozen=True)
class HeatPort:
    temperature_k: float
    heat_flow_w: float = 0.0


@dataclass(frozen=True)
class VapourPort:
    vapour_pressure_pa: float
    mass_flow_kg_m2_s: float = 0.0


@dataclass(frozen=True)
class CO2Port:
    concentration_mg_m3: float
    mass_flow_mg_m2_s: float = 0.0


@dataclass(frozen=True)
class ThermalPort:
    temperatures_k: tuple[float, ...]
    heat_fluxes_w_m2: tuple[float, ...]

    def __post_init__(self) -> None:
        if len(self.temperatures_k) != len(self.heat_fluxes_w_m2):
            raise ValueError("temperatures_k and heat_fluxes_w_m2 must have the same length")


@dataclass(frozen=True)
class HeatPorts:
    ports: tuple[HeatPort, ...]

    @property
    def temperatures_k(self) -> tuple[float, ...]:
        return tuple(port.temperature_k for port in self.ports)

    @property
    def heat_flows_w(self) -> tuple[float, ...]:
        return tuple(port.heat_flow_w for port in self.ports)


@dataclass(frozen=True)
class Element1DResidual:
    potential_delta: float
    flow_balance: float


def heat_delta(port_a: HeatPort, port_b: HeatPort) -> float:
    return port_a.temperature_k - port_b.temperature_k


def vapour_delta(port_a: VapourPort, port_b: VapourPort) -> float:
    return port_a.vapour_pressure_pa - port_b.vapour_pressure_pa


def co2_delta(port_a: CO2Port, port_b: CO2Port) -> float:
    return port_a.concentration_mg_m3 - port_b.concentration_mg_m3


def heat_connection_residual(port_a: HeatPort, port_b: HeatPort) -> Element1DResidual:
    residuals = connection_residuals(
        potentials={"a": port_a.temperature_k, "b": port_b.temperature_k},
        flows={"a": port_a.heat_flow_w, "b": port_b.heat_flow_w},
        connection=Connection("heat", ("a", "b")),
    )
    return Element1DResidual(residuals["heat.b.potential"], residuals["heat.flow_balance"])


def vapour_connection_residual(port_a: VapourPort, port_b: VapourPort) -> Element1DResidual:
    residuals = connection_residuals(
        potentials={"a": port_a.vapour_pressure_pa, "b": port_b.vapour_pressure_pa},
        flows={"a": port_a.mass_flow_kg_m2_s, "b": port_b.mass_flow_kg_m2_s},
        connection=Connection("vapour", ("a", "b")),
    )
    return Element1DResidual(residuals["vapour.b.potential"], residuals["vapour.flow_balance"])


def co2_connection_residual(port_a: CO2Port, port_b: CO2Port) -> Element1DResidual:
    residuals = connection_residuals(
        potentials={"a": port_a.concentration_mg_m3, "b": port_b.concentration_mg_m3},
        flows={"a": port_a.mass_flow_mg_m2_s, "b": port_b.mass_flow_mg_m2_s},
        connection=Connection("co2", ("a", "b")),
    )
    return Element1DResidual(residuals["co2.b.potential"], residuals["co2.flow_balance"])


def heat_port_to_thermal_port(port: HeatPort, *, area_m2: float) -> ThermalPort:
    if area_m2 <= 0:
        raise ValueError("area_m2 must be positive")
    return ThermalPort((port.temperature_k,), (-port.heat_flow_w / area_m2,))


def thermal_port_to_heat_ports(port: ThermalPort, *, area_m2: float, parallel_ports: int = 1) -> HeatPorts:
    if area_m2 <= 0:
        raise ValueError("area_m2 must be positive")
    if parallel_ports <= 0:
        raise ValueError("parallel_ports must be positive")
    return HeatPorts(
        tuple(
            HeatPort(temperature_k=temperature, heat_flow_w=-flux * area_m2 / len(port.temperatures_k) * parallel_ports)
            for temperature, flux in zip(port.temperatures_k, port.heat_fluxes_w_m2)
        )
    )
