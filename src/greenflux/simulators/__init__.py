"""Reusable simulation engines."""

from greenflux.simulators.core import (
    InputSchedule,
    ModelProtocol,
    SimulationRecord,
    SimulationResult,
    Stepper,
    simulate_fixed_step,
)
from greenflux.simulators.air import AirSimulationResult, simulate_air_temperature_euler
from greenflux.simulators.scipy import ScipyIVPOptions, ScipyIVPResult, ScipyResidualOptions, ScipyResidualResult, simulate_ivp, solve_residual_graph

__all__ = [
    "AirSimulationResult",
    "InputSchedule",
    "ModelProtocol",
    "ScipyIVPOptions",
    "ScipyIVPResult",
    "ScipyResidualOptions",
    "ScipyResidualResult",
    "SimulationRecord",
    "SimulationResult",
    "Stepper",
    "simulate_air_temperature_euler",
    "simulate_fixed_step",
    "simulate_ivp",
    "solve_residual_graph",
]
