"""Capacity- and efficiency-limited heating actuator.

Combines a PI controller (temperature error -> heat demand) with the existing
``Boiler`` capacity/efficiency model. The ``Boiler`` is instantiated per floor area
(unit-agnostic), so every quantity here is W/m².

Under-capacity is reported via ``saturated``: because the PI output is clamped to the
controller's ``output_max_w_m2``, which must not exceed the boiler's rated capacity,
the boiler never sees a request above capacity, so its own unmet term is always zero
and is not surfaced. Saturation is the honest under-capacity signal here.
"""

from __future__ import annotations

from dataclasses import dataclass

from greenflux.control.pi_controller import (
    PIControllerParameters,
    PIControllerState,
    pi_control_step,
)
from greenflux.equipment.heating import Boiler


@dataclass(frozen=True)
class HeatingActuatorStep:
    """One control interval of the heating actuator."""

    delivered_heat_w_m2: float
    fuel_gas_w_m2: float
    saturated: bool
    controller_state: PIControllerState


@dataclass(frozen=True, kw_only=True)
class HeatingActuator:
    """PI-controlled boiler with rated capacity, efficiency and optional ramp limit."""

    rated_capacity_w_m2: float
    controller: PIControllerParameters
    efficiency: float = 0.9
    ramp_limit_w_m2_s: float | None = None

    def __post_init__(self) -> None:
        if self.rated_capacity_w_m2 < 0.0:
            raise ValueError("rated_capacity_w_m2 must be non-negative")
        if self.ramp_limit_w_m2_s is not None and self.ramp_limit_w_m2_s < 0.0:
            raise ValueError("ramp_limit_w_m2_s must be non-negative")
        if self.controller.output_max_w_m2 > self.rated_capacity_w_m2:
            raise ValueError("controller.output_max_w_m2 must not exceed rated_capacity_w_m2")

    def demand(
        self,
        *,
        setpoint_k: float,
        air_temperature_k: float,
        state: PIControllerState,
        previous_output_w_m2: float,
        dt_s: float,
    ) -> HeatingActuatorStep:
        """Compute delivered heat for one control interval.

        Heating only: demand is floored at 0 by the controller's ``output_min_w_m2``
        (cooling is out of scope) — intentional, not a silent guard.
        """

        error_k = setpoint_k - air_temperature_k
        control = pi_control_step(
            parameters=self.controller, state=state, error_k=error_k, dt_s=dt_s
        )
        requested = control.output_w_m2
        if self.ramp_limit_w_m2_s is not None:
            max_delta = self.ramp_limit_w_m2_s * dt_s
            upper = previous_output_w_m2 + max_delta
            lower = previous_output_w_m2 - max_delta
            requested = min(upper, max(lower, requested))

        boiler = Boiler(nominal_heat_power_w=self.rated_capacity_w_m2, efficiency=self.efficiency)
        result = boiler.meet_load(requested)
        return HeatingActuatorStep(
            delivered_heat_w_m2=result.delivered_heat_w,
            fuel_gas_w_m2=result.fuel_power_w,
            saturated=control.saturated,
            controller_state=control.state,
        )
