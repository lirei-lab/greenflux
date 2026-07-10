"""Staged ventilation actuator: natural roof vents + forced fans.

Two PI demands (temperature above a ventilation setpoint, humidity above a max-RH
setpoint), each gated so ventilation is never counterproductive (cooling only when
outside is cooler; dehumidifying only when outside is drier). The larger demand drives
a split-range command in [0, 2]: [0, 1] opens the roof, [1, 2] ramps the fan. Command 2
means fully open and fan maxed while a setpoint is still exceeded -> saturated.
"""

from __future__ import annotations

from dataclasses import dataclass

from greenflux.constants import kelvin_to_celsius
from greenflux.control.pi_controller import (
    PIControllerParameters,
    PIControllerState,
    pi_control_step,
)
from greenflux.equations.psychrometrics import relative_humidity_from_vapour_pressure


@dataclass(frozen=True)
class VentilationActuatorStep:
    roof_opening: float
    forced_ventilation_control: float
    fan_electric_power_w_m2: float
    saturated: bool
    temperature_controller_state: PIControllerState
    humidity_controller_state: PIControllerState


@dataclass(frozen=True, kw_only=True)
class VentilationActuator:
    """Both PI controllers output a split-range command in ``[0, 2]`` (``[0,1]`` roof,
    ``[1,2]`` fan), so their ``output_max`` must be ``>= 2.0`` for the fan stage to be
    reachable and for saturation to be detectable. For a natural-vents-only greenhouse
    set ``forced_ventilation_flow_m3_s = 0`` (not a smaller ``output_max``).

    ``forced_ventilation_flow_m3_s`` here (used for the fan-electricity ledger) must match
    the unit's ``GreenhouseUnitParameters.forced_ventilation_flow_m3_s`` (which moves the
    air) — the forward driver is responsible for keeping them consistent.
    """

    temperature_controller: PIControllerParameters
    humidity_controller: PIControllerParameters
    forced_ventilation_flow_m3_s: float = 0.0
    fan_specific_power_w_per_m3_s: float = 0.0

    def __post_init__(self) -> None:
        if self.forced_ventilation_flow_m3_s < 0.0:
            raise ValueError("forced_ventilation_flow_m3_s must be non-negative")
        if self.fan_specific_power_w_per_m3_s < 0.0:
            raise ValueError("fan_specific_power_w_per_m3_s must be non-negative")
        if self.temperature_controller.output_max < 2.0 or self.humidity_controller.output_max < 2.0:
            raise ValueError(
                "ventilation controllers' output_max must be >= 2.0 (split-range command range)"
            )

    def demand(
        self,
        *,
        ventilation_setpoint_k: float,
        humidity_setpoint_percent: float,
        air_temperature_k: float,
        vapour_pressure_pa: float,
        outside_temperature_k: float,
        outside_vapour_pressure_pa: float,
        temperature_state: PIControllerState,
        humidity_state: PIControllerState,
        floor_area_m2: float,
        dt_s: float,
    ) -> VentilationActuatorStep:
        # Temperature-cooling demand, gated: ventilating only cools when outside is cooler.
        if outside_temperature_k < air_temperature_k:
            temp = pi_control_step(
                parameters=self.temperature_controller,
                state=temperature_state,
                error_k=air_temperature_k - ventilation_setpoint_k,
                dt_s=dt_s,
            )
            command_t = temp.output
            temperature_controller_state = temp.state
        else:
            command_t = 0.0
            temperature_controller_state = temperature_state  # frozen (no windup)

        # Humidity demand, gated: ventilating only dehumidifies when outside is drier.
        relative_humidity_percent = 100.0 * relative_humidity_from_vapour_pressure(
            kelvin_to_celsius(air_temperature_k), vapour_pressure_pa
        )
        if outside_vapour_pressure_pa < vapour_pressure_pa:
            hum = pi_control_step(
                parameters=self.humidity_controller,
                state=humidity_state,
                error_k=relative_humidity_percent - humidity_setpoint_percent,
                dt_s=dt_s,
            )
            command_h = hum.output
            humidity_controller_state = hum.state
        else:
            command_h = 0.0
            humidity_controller_state = humidity_state  # frozen

        command = max(command_t, command_h)
        roof_opening = min(command, 1.0)
        forced_ventilation_control = min(max(command - 1.0, 0.0), 1.0)
        fan_electric_power_w_m2 = (
            forced_ventilation_control
            * self.forced_ventilation_flow_m3_s
            * self.fan_specific_power_w_per_m3_s
            / floor_area_m2
        )
        return VentilationActuatorStep(
            roof_opening=roof_opening,
            forced_ventilation_control=forced_ventilation_control,
            fan_electric_power_w_m2=fan_electric_power_w_m2,
            saturated=command >= 2.0,
            temperature_controller_state=temperature_controller_state,
            humidity_controller_state=humidity_controller_state,
        )
