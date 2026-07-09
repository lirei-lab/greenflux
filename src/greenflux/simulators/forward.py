"""Forward (predictive) simulation driver.

Runs an outer control loop: at each control interval the heating flux is computed
once from the state at the interval start, then the greenhouse physics is integrated
over the interval with that flux held constant (zero-order hold). Control state (the
PI integral) lives here, never in the frozen ODE state vector, so the mode composes
with both the fixed-step and IVP integrators without touching parity.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable

from greenflux.control.heating_actuator import HeatingActuator, HeatingActuatorStep
from greenflux.control.heating_setpoint import HeatingSetpoint
from greenflux.control.pi_controller import PIControllerState
from greenflux.systems.greenhouse_unit import (
    GreenhouseUnit,
    GreenhouseUnitInputs,
    GreenhouseUnitState,
)

InputSchedule = Callable[[float, GreenhouseUnitState], GreenhouseUnitInputs]


@dataclass(frozen=True)
class ForwardConsumptionLedger:
    """Accumulated heating consumption over a forward run (kWh/m² and hours)."""

    heat_delivered_kwh_m2: float
    fuel_gas_kwh_m2: float
    hours_at_capacity: float


@dataclass(frozen=True)
class ForwardRecord:
    """One recorded sample of the forward run."""

    time_s: float
    state: GreenhouseUnitState
    actuator: HeatingActuatorStep | None


@dataclass(frozen=True)
class ForwardResult:
    """Trajectory + consumption ledger for a forward run."""

    records: tuple[ForwardRecord, ...]
    ledger: ForwardConsumptionLedger
    saturated_step_count: int

    @property
    def times_s(self) -> tuple[float, ...]:
        return tuple(record.time_s for record in self.records)

    def states(self) -> tuple[GreenhouseUnitState, ...]:
        return tuple(record.state for record in self.records)


def _advance_state(
    model: GreenhouseUnit,
    state: GreenhouseUnitState,
    inputs: GreenhouseUnitInputs,
    *,
    dt_s: float,
    time_s: float,
    solver: str,
    ivp_options,
) -> GreenhouseUnitState:
    if solver == "fixed":
        return model.step(state, inputs, dt_s=dt_s, time_s=time_s).state
    # solver == "ivp": integrate one interval with the inputs held constant.
    from greenflux.simulators.scipy import ScipyIVPOptions
    from greenflux.systems.greenhouse_unit_ode import simulate_greenhouse_unit_ivp

    options = ivp_options or ScipyIVPOptions()
    result = simulate_greenhouse_unit_ivp(
        model,
        initial_state=state,
        input_schedule=lambda _t, _s: inputs,
        start_s=time_s,
        stop_s=time_s + dt_s,
        t_eval_s=(time_s, time_s + dt_s),
        options=options,
    )
    return result.states[-1]


def simulate_forward(
    model: GreenhouseUnit,
    *,
    input_schedule: InputSchedule,
    setpoint: HeatingSetpoint,
    heating_actuator: HeatingActuator,
    initial_state: GreenhouseUnitState,
    start_s: float,
    stop_s: float,
    dt_s: float,
    solver: str = "ivp",
    ivp_options=None,
) -> ForwardResult:
    """Closed-loop forward simulation of heating control.

    ``input_schedule`` supplies base forcing (weather + non-heating actuators);
    ``heating_power_w_m2`` is overridden each interval with the actuator's delivered
    flux. ``solver`` is ``"ivp"`` (default, matches the project default) or ``"fixed"``.
    """

    if dt_s <= 0.0:
        raise ValueError("dt_s must be positive")
    if stop_s < start_s:
        raise ValueError("stop_s must be greater than or equal to start_s")
    if solver not in {"fixed", "ivp"}:
        raise ValueError("solver must be 'fixed' or 'ivp'")

    state = initial_state
    controller_state = PIControllerState()
    previous_output_w_m2 = 0.0
    time_s = start_s

    records: list[ForwardRecord] = [ForwardRecord(time_s=time_s, state=state, actuator=None)]
    heat_kwh = fuel_kwh = capacity_hours = 0.0
    saturated_step_count = 0

    while time_s < stop_s:
        step_dt = min(dt_s, stop_s - time_s)
        setpoint_k = setpoint.setpoint_k(time_s)
        actuator_step = heating_actuator.demand(
            setpoint_k=setpoint_k,
            air_temperature_k=state.air_temperature_k,
            state=controller_state,
            previous_output_w_m2=previous_output_w_m2,
            dt_s=step_dt,
        )
        base_inputs = input_schedule(time_s, state)
        inputs = replace(base_inputs, heating_power_w_m2=actuator_step.delivered_heat_w_m2)
        state = _advance_state(
            model,
            state,
            inputs,
            dt_s=step_dt,
            time_s=time_s,
            solver=solver,
            ivp_options=ivp_options,
        )

        hours = step_dt / 3600.0
        heat_kwh += actuator_step.delivered_heat_w_m2 * hours / 1000.0
        fuel_kwh += actuator_step.fuel_gas_w_m2 * hours / 1000.0
        # Capacity saturation is the under-capacity signal: the PI output is clamped
        # to rated capacity, so the boiler never sees a request above capacity. When
        # the greenhouse needs more heat than capacity, the actuator saturates and the
        # deficit shows up as a persistent setpoint-tracking error in the state trajectory.
        if actuator_step.saturated:
            capacity_hours += hours
            saturated_step_count += 1

        controller_state = actuator_step.controller_state
        previous_output_w_m2 = actuator_step.delivered_heat_w_m2
        time_s += step_dt
        records.append(ForwardRecord(time_s=time_s, state=state, actuator=actuator_step))

    ledger = ForwardConsumptionLedger(
        heat_delivered_kwh_m2=heat_kwh,
        fuel_gas_kwh_m2=fuel_kwh,
        hours_at_capacity=capacity_hours,
    )
    return ForwardResult(
        records=tuple(records),
        ledger=ledger,
        saturated_step_count=saturated_step_count,
    )
