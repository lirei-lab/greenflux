"""Simulation helpers for greenhouse components."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from greenflux.components.air import GreenhouseAir


HeatFlowSchedule = Callable[[float], float]
RadiationSchedule = Callable[[float], list[float] | tuple[float, ...]]


@dataclass(frozen=True)
class AirSimulationResult:
    time_s: list[float]
    temperature_k: list[float]


def simulate_air_temperature_euler(
    air: GreenhouseAir,
    *,
    initial_temperature_k: float,
    start_s: float,
    stop_s: float,
    dt_s: float,
    sensible_heat_flow_w: HeatFlowSchedule,
    radiation_fluxes_w_m2: RadiationSchedule | None = None,
) -> AirSimulationResult:
    """Simulate air temperature with explicit Euler stepping."""

    if dt_s <= 0:
        raise ValueError("dt_s must be positive")
    if stop_s < start_s:
        raise ValueError("stop_s must be greater than or equal to start_s")

    radiation_fluxes_w_m2 = radiation_fluxes_w_m2 or (lambda _time_s: ())
    time = [start_s]
    temperature = [initial_temperature_k]

    current_time = start_s
    current_temperature = initial_temperature_k
    while current_time < stop_s:
        step = min(dt_s, stop_s - current_time)
        current_temperature = air.step_temperature(
            current_temperature,
            step,
            sensible_heat_flow_w=sensible_heat_flow_w(current_time),
            radiation_fluxes_w_m2=radiation_fluxes_w_m2(current_time),
        )
        current_time += step
        time.append(current_time)
        temperature.append(current_temperature)

    return AirSimulationResult(time_s=time, temperature_k=temperature)
