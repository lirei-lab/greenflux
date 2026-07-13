"""Closed-loop CO2 doser: PI tracking of a CO2 concentration setpoint.

Wraps an existing CO2 source (tank or flue-gas) via its ``dose(control)`` interface. The
dose is reduced proportionally to roof-vent opening, because dosing into open vents wastes
gas (realistic climate-computer behaviour). The source clamps ``control`` to [0, 1], so its
capacity is always respected. Under-supply (source can't reach the setpoint) is surfaced as
``saturated``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from greenflux.control.pi_controller import (
    PIControllerParameters,
    PIControllerState,
    pi_control_step,
)
from greenflux.equipment.co2 import CO2SupplyOutput


class CO2Source(Protocol):
    def dose(self, control: float) -> CO2SupplyOutput: ...


@dataclass(frozen=True)
class CO2ActuatorStep:
    co2_injection_mg_m2_s: float
    fuel_power_w_m2: float
    contaminant_flow_mg_m2_s: float
    saturated: bool
    controller_state: PIControllerState


@dataclass(frozen=True, kw_only=True)
class CO2Actuator:
    controller: PIControllerParameters      # output = dose control 0..1 (output_max = 1.0)
    source: CO2Source                        # CO2Tank | FlueGasCO2Source (reused)
    ventilation_dose_reduction: float = 1.0  # dose *= max(0, 1 - this * roof_opening)

    def __post_init__(self) -> None:
        if not 0.0 <= self.ventilation_dose_reduction <= 1.0:
            raise ValueError("ventilation_dose_reduction must be in [0, 1]")

    def demand(
        self,
        *,
        co2_setpoint_ppm: float,
        current_co2_ppm: float,
        roof_opening: float,
        state: PIControllerState,
        dt_s: float,
    ) -> CO2ActuatorStep:
        control_step = pi_control_step(
            parameters=self.controller,
            state=state,
            error_k=co2_setpoint_ppm - current_co2_ppm,
            dt_s=dt_s,
        )
        # Cut the dose as the vents open — dosing into open vents wastes gas.
        control = control_step.output * max(0.0, 1.0 - self.ventilation_dose_reduction * roof_opening)
        out = self.source.dose(control)
        # Under-supply is the HIGH-side saturation only: the PI demand pinned at output_max
        # means the source cannot reach the setpoint. A low clamp (current CO2 already at or
        # above setpoint -> no dose needed) is not under-supply, so it is not reported.
        under_supply = control_step.output >= self.controller.output_max
        return CO2ActuatorStep(
            co2_injection_mg_m2_s=out.co2_flow_mg_m2_s,
            fuel_power_w_m2=out.fuel_power_w_m2,
            contaminant_flow_mg_m2_s=out.contaminant_flow_mg_m2_s,
            saturated=under_supply,
            controller_state=control_step.state,
        )
