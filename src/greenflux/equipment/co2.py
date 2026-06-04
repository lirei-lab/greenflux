"""CO2 supply equipment models."""

from __future__ import annotations

from dataclasses import dataclass
from math import exp


@dataclass(frozen=True)
class CO2SupplyOutput:
    co2_flow_mg_m2_s: float
    contaminant_flow_mg_m2_s: float = 0.0
    fuel_power_w_m2: float = 0.0


@dataclass(frozen=True)
class CO2DosingMemoryOutput:
    effective_control: float
    memory_control: float


@dataclass(frozen=True)
class CO2DosingMemory:
    """Short-term dosing memory for pulsed or locally mixed CO2 supply."""

    pulse_gain: float = 0.0
    time_constant_s: float = 300.0

    def __post_init__(self) -> None:
        if self.pulse_gain < 0.0:
            raise ValueError("pulse_gain must be non-negative")
        if self.time_constant_s <= 0.0:
            raise ValueError("time_constant_s must be positive")

    def step(self, *, control: float, memory_control: float, dt_s: float) -> CO2DosingMemoryOutput:
        if control < 0.0:
            raise ValueError("control must be non-negative")
        if memory_control < 0.0:
            raise ValueError("memory_control must be non-negative")
        if dt_s <= 0.0:
            raise ValueError("dt_s must be positive")
        decay = exp(-dt_s / self.time_constant_s)
        next_memory = decay * memory_control + (1.0 - decay) * control
        return CO2DosingMemoryOutput(
            effective_control=control + self.pulse_gain * next_memory,
            memory_control=next_memory,
        )


@dataclass(frozen=True)
class CO2Tank:
    capacity_mg_m2_s: float
    purity: float = 0.999

    def __post_init__(self) -> None:
        if self.capacity_mg_m2_s < 0.0:
            raise ValueError("capacity_mg_m2_s must be non-negative")
        if not 0.0 < self.purity <= 1.0:
            raise ValueError("purity must be in (0, 1]")

    def dose(self, control: float) -> CO2SupplyOutput:
        control = max(0.0, min(1.0, control))
        gross = self.capacity_mg_m2_s * control
        co2 = gross * self.purity
        return CO2SupplyOutput(co2_flow_mg_m2_s=co2, contaminant_flow_mg_m2_s=gross - co2)


@dataclass(frozen=True)
class FlueGasCO2Source:
    co2_yield_mg_j: float
    max_fuel_power_w_m2: float
    capture_efficiency: float = 0.85
    contaminant_fraction: float = 0.0

    def __post_init__(self) -> None:
        if self.co2_yield_mg_j < 0.0:
            raise ValueError("co2_yield_mg_j must be non-negative")
        if self.max_fuel_power_w_m2 < 0.0:
            raise ValueError("max_fuel_power_w_m2 must be non-negative")
        if not 0.0 <= self.capture_efficiency <= 1.0:
            raise ValueError("capture_efficiency must be in [0, 1]")
        if not 0.0 <= self.contaminant_fraction <= 1.0:
            raise ValueError("contaminant_fraction must be in [0, 1]")

    def dose(self, control: float) -> CO2SupplyOutput:
        control = max(0.0, min(1.0, control))
        fuel = control * self.max_fuel_power_w_m2
        captured = fuel * self.co2_yield_mg_j * self.capture_efficiency
        return CO2SupplyOutput(
            co2_flow_mg_m2_s=captured * (1.0 - self.contaminant_fraction),
            contaminant_flow_mg_m2_s=captured * self.contaminant_fraction,
            fuel_power_w_m2=fuel,
        )


__all__ = ["CO2DosingMemory", "CO2DosingMemoryOutput", "CO2SupplyOutput", "CO2Tank", "FlueGasCO2Source"]
