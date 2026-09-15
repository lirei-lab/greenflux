"""Forward (predictive) simulation driver.

Runs an outer control loop: at each control interval the heating flux is computed
once from the state at the interval start, then the greenhouse physics is integrated
over the interval with that flux held constant (zero-order hold). Control state (the
PI integral) lives here, never in the frozen ODE state vector, so the mode composes
with both the fixed-step and IVP integrators without touching parity.
"""

from __future__ import annotations

import math

from dataclasses import dataclass, replace
from typing import Callable

from greenflux.constants import co2_mg_m3_to_ppm, kelvin_to_celsius
from greenflux.sensors.seeding import SensorRNGBundle
from greenflux.sensors.suite import SensorSample, SensorSuite
from greenflux.control.climate_setpoint import (
    CO2Setpoint,
    HumiditySetpoint,
    VentilationSetpoint,
)
from greenflux.control.co2_actuator import CO2Actuator
from greenflux.control.heating_actuator import HeatingActuator, HeatingActuatorStep
from greenflux.control.heating_setpoint import HeatingSetpoint
from greenflux.control.pi_controller import PIControllerState
from greenflux.control.ventilation_actuator import VentilationActuator
from greenflux.equations.psychrometrics import water_vapour_pressure
from greenflux.systems.greenhouse_unit import (
    GreenhouseUnit,
    GreenhouseUnitInputs,
    GreenhouseUnitState,
)

InputSchedule = Callable[[float, GreenhouseUnitState], GreenhouseUnitInputs]


@dataclass(frozen=True)
class ForwardConsumptionLedger:
    """Accumulated consumption over a forward run (kWh/m² and hours).

    Heating and ventilation contributions. Natural roof venting is free (its use is
    tracked via ``ventilation_open_hours``); the fan draws ``fan_electricity_kwh_m2``.
    """

    heat_delivered_kwh_m2: float
    fuel_gas_kwh_m2: float
    heating_hours_at_capacity: float
    fan_electricity_kwh_m2: float
    ventilation_open_hours: float
    ventilation_hours_at_capacity: float
    co2_dosed_kg_m2: float
    co2_source_fuel_kwh_m2: float
    co2_dosing_hours: float


@dataclass(frozen=True)
class ForwardRecord:
    """One recorded sample of the forward run.

    ``state`` is always the TRUE state. ``measurement`` is what the declared sensors read, taken at
    the start of the interval that ended at ``time_s`` -- the same convention as ``actuator`` and
    ``inputs``, which it decided -- so a detector reads ``measurement`` and a score reads ``state``.
    """

    time_s: float
    state: GreenhouseUnitState
    actuator: HeatingActuatorStep | None
    inputs: GreenhouseUnitInputs | None = None
    measurement: SensorSample | None = None


@dataclass(frozen=True)
class ForwardResult:
    """Trajectory + consumption ledger for a forward run."""

    records: tuple[ForwardRecord, ...]
    ledger: ForwardConsumptionLedger
    saturated_step_count: int
    ventilation_saturated_step_count: int = 0
    co2_saturated_step_count: int = 0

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
    ventilation_actuator: VentilationActuator | None = None,
    ventilation_setpoint: VentilationSetpoint | None = None,
    humidity_setpoint: HumiditySetpoint | None = None,
    co2_actuator: CO2Actuator | None = None,
    co2_setpoint: CO2Setpoint | None = None,
    sensor_suite: SensorSuite | None = None,
    sensor_seed: int | None = None,
    control_dt_s: float | None = None,
) -> ForwardResult:
    """Closed-loop forward simulation of heating and (optionally) ventilation control.

    ``input_schedule`` supplies base forcing (weather + non-controlled actuators);
    ``heating_power_w_m2`` is overridden each interval with the heating actuator's
    delivered flux. When ``ventilation_actuator`` is given (with its two setpoints),
    ``roof_opening`` and ``forced_ventilation_control`` are overridden too; otherwise the
    base forcing's ventilation is left untouched (heating-only, increment-1 behaviour).
    ``solver`` is ``"ivp"`` (default) or ``"fixed"``.

    ``sensor_suite`` measures the state once per interval, before any controller decides. A sensor
    with ``role="control"`` is what its controller reads, so its errors move the plant; a
    ``monitor`` sensor is only recorded. With no suite the run takes exactly the branches it took
    before sensors existed and draws from no random stream. ``sensor_seed`` is required when any
    declared sensor has a stochastic stage. Drift and freeze onsets count from ``start_s`` of this
    call, and sensor state does not carry across calls: a run chained from several calls restarts
    its sensors at each one.

    ``control_dt_s`` is how often the controllers act. By default they act once per ``dt_s``,
    which is also the step the physics is recorded at -- and a controller that holds its command
    for a whole recording step can be unstable: a proportional gain that is sensible at a few
    seconds overshoots every interval when held for 300 s on a fast air node, and the loop
    limit-cycles instead of regulating. Setting ``control_dt_s`` below ``dt_s`` runs the
    controllers and the physics on that shorter interval while records stay on the ``dt_s``
    grid. Each record then carries the interval MEAN of the controlled inputs and delivered heat
    (so the recorded series integrate to the ledger), the first measurement of the interval, and
    the controller state at its end. The ledger integrates every control interval exactly, and
    the saturation counts count control intervals. Unset, the run is identical to one without
    the option.
    """

    if dt_s <= 0.0:
        raise ValueError("dt_s must be positive")
    if stop_s < start_s:
        raise ValueError("stop_s must be greater than or equal to start_s")
    if solver not in {"fixed", "ivp"}:
        raise ValueError("solver must be 'fixed' or 'ivp'")
    if ventilation_actuator is not None and (
        ventilation_setpoint is None or humidity_setpoint is None
    ):
        raise ValueError(
            "ventilation_actuator requires both ventilation_setpoint and humidity_setpoint"
        )
    if co2_actuator is not None and co2_setpoint is None:
        raise ValueError("co2_actuator requires co2_setpoint")
    if control_dt_s is not None and not 0.0 < control_dt_s <= dt_s:
        raise ValueError("control_dt_s must be positive and no longer than dt_s")
    if sensor_suite is not None:
        sensor_suite.validate()
        if sensor_suite.has_stochastic_stage and sensor_seed is None:
            raise ValueError(
                "sensor_suite has a stochastic stage (noise or dropout); sensor_seed is required "
                "so the run is reproducible"
            )

    state = initial_state
    controller_state = PIControllerState()
    vent_temp_state = PIControllerState()
    vent_hum_state = PIControllerState()
    co2_state = PIControllerState()
    previous_output_w_m2 = 0.0
    time_s = start_s
    sensor_state = None if sensor_suite is None else sensor_suite.initial_state()
    rng_bundle = (
        SensorRNGBundle.from_seed(sensor_seed, sensor_suite.channels())
        if sensor_suite is not None and sensor_seed is not None
        else None
    )

    records: list[ForwardRecord] = [ForwardRecord(time_s=time_s, state=state, actuator=None)]
    heat_kwh = fuel_kwh = capacity_hours = 0.0
    fan_kwh = vent_open_hours = vent_capacity_hours = 0.0
    co2_dosed_kg = co2_fuel_kwh = co2_dosing_hours = 0.0
    saturated_step_count = 0
    ventilation_saturated_step_count = 0
    co2_saturated_step_count = 0

    while time_s < stop_s:
        step_dt = min(dt_s, stop_s - time_s)
        # the controllers act on their own interval; the physics is still recorded every dt_s. With
        # no control_dt_s one control interval spans the whole step, which is exactly the loop as
        # it was before the option existed.
        n_control = 1 if control_dt_s is None else max(1, math.ceil(step_dt / control_dt_s - 1e-9))
        control_dt = step_dt / n_control
        control_time_s = time_s
        first_inputs = None
        first_sample = None
        heat_sum = fuel_sum = roof_sum = forced_sum = dose_sum = 0.0
        heating_saturated_in_interval = False
        for _ in range(n_control):
            setpoint_k = setpoint.setpoint_k(control_time_s)
            # what each controller reads: the true state, unless a control-role sensor stands between
            sample = None
            read_air_temperature_k = state.air_temperature_k
            read_vapour_pressure_pa = state.vapour_pressure_pa
            read_co2_mg_m3 = state.co2_mg_m3
            if sensor_suite is not None:
                sample = sensor_suite.measure(
                    state,
                    sensor_state=sensor_state,
                    elapsed_s=control_time_s - start_s,
                    dt_s=control_dt,
                    rng_bundle=rng_bundle,
                )
                sensor_state = sample.sensor_state()
                read_air_temperature_k = sensor_suite.value_for_control(
                    sample, "air_temperature_k", state.air_temperature_k
                )
                read_vapour_pressure_pa = sensor_suite.value_for_control(
                    sample, "vapour_pressure_pa", state.vapour_pressure_pa
                )
                read_co2_mg_m3 = sensor_suite.value_for_control(sample, "co2_mg_m3", state.co2_mg_m3)
            actuator_step = heating_actuator.demand(
                setpoint_k=setpoint_k,
                air_temperature_k=read_air_temperature_k,
                state=controller_state,
                previous_output_w_m2=previous_output_w_m2,
                dt_s=control_dt,
            )
            base_inputs = input_schedule(control_time_s, state)

            roof_opening = base_inputs.roof_opening
            forced_control = base_inputs.forced_ventilation_control
            vent_step = None
            if ventilation_actuator is not None:
                outside_vapour_pressure_pa = water_vapour_pressure(
                    kelvin_to_celsius(base_inputs.outside_temperature_k),
                    base_inputs.outside_relative_humidity_percent,
                )
                vent_step = ventilation_actuator.demand(
                    ventilation_setpoint_k=ventilation_setpoint.setpoint_k(control_time_s),
                    humidity_setpoint_percent=humidity_setpoint.setpoint_percent(control_time_s),
                    air_temperature_k=read_air_temperature_k,
                    vapour_pressure_pa=read_vapour_pressure_pa,
                    outside_temperature_k=base_inputs.outside_temperature_k,
                    outside_vapour_pressure_pa=outside_vapour_pressure_pa,
                    temperature_state=vent_temp_state,
                    humidity_state=vent_hum_state,
                    floor_area_m2=model.parameters.floor_area_m2,
                    dt_s=control_dt,
                )
                roof_opening = vent_step.roof_opening
                forced_control = vent_step.forced_ventilation_control

            co2_injection = base_inputs.co2_injection_mg_m2_s
            co2_step = None
            if co2_actuator is not None:
                co2_step = co2_actuator.demand(
                    co2_setpoint_ppm=co2_setpoint.setpoint_ppm(control_time_s),
                    current_co2_ppm=co2_mg_m3_to_ppm(read_co2_mg_m3),
                    roof_opening=roof_opening,
                    state=co2_state,
                    dt_s=control_dt,
                )
                co2_injection = co2_step.co2_injection_mg_m2_s

            inputs = replace(
                base_inputs,
                heating_power_w_m2=actuator_step.delivered_heat_w_m2,
                roof_opening=roof_opening,
                forced_ventilation_control=forced_control,
                co2_injection_mg_m2_s=co2_injection,
            )
            state = _advance_state(
                model,
                state,
                inputs,
                dt_s=control_dt,
                time_s=control_time_s,
                solver=solver,
                ivp_options=ivp_options,
            )

            hours = control_dt / 3600.0
            heat_kwh += actuator_step.delivered_heat_w_m2 * hours / 1000.0
            fuel_kwh += actuator_step.fuel_gas_w_m2 * hours / 1000.0
            # Capacity saturation is the under-capacity signal: the PI output is clamped
            # to rated capacity, so the boiler never sees a request above capacity. When
            # the greenhouse needs more heat than capacity, the actuator saturates and the
            # deficit shows up as a persistent setpoint-tracking error in the state trajectory.
            if actuator_step.saturated:
                capacity_hours += hours
                saturated_step_count += 1

            if vent_step is not None:
                fan_kwh += vent_step.fan_electric_power_w_m2 * hours / 1000.0
                if vent_step.roof_opening > 0.0 or vent_step.forced_ventilation_control > 0.0:
                    vent_open_hours += hours
                if vent_step.saturated:
                    vent_capacity_hours += hours
                    ventilation_saturated_step_count += 1
                vent_temp_state = vent_step.temperature_controller_state
                vent_hum_state = vent_step.humidity_controller_state

            if co2_step is not None:
                co2_dosed_kg += co2_step.co2_injection_mg_m2_s * control_dt / 1e6
                co2_fuel_kwh += co2_step.fuel_power_w_m2 * hours / 1000.0
                if co2_step.co2_injection_mg_m2_s > 0.0:
                    co2_dosing_hours += hours
                if co2_step.saturated:
                    co2_saturated_step_count += 1
                co2_state = co2_step.controller_state

            controller_state = actuator_step.controller_state
            previous_output_w_m2 = actuator_step.delivered_heat_w_m2
            if first_inputs is None:
                first_inputs, first_sample = inputs, sample
            if n_control > 1:
                heat_sum += actuator_step.delivered_heat_w_m2
                fuel_sum += actuator_step.fuel_gas_w_m2
                roof_sum += roof_opening
                forced_sum += forced_control
                dose_sum += co2_injection
                heating_saturated_in_interval = heating_saturated_in_interval or actuator_step.saturated
            control_time_s += control_dt

        time_s += step_dt
        if n_control == 1:
            record_actuator, record_inputs, record_sample = actuator_step, inputs, sample
        else:
            # interval means for what the controllers set, so the recorded series integrate to the
            # ledger; the forcing is the interval's opening value, as it is for an undivided step
            record_actuator = HeatingActuatorStep(
                delivered_heat_w_m2=heat_sum / n_control,
                fuel_gas_w_m2=fuel_sum / n_control,
                saturated=heating_saturated_in_interval,
                controller_state=actuator_step.controller_state,
            )
            record_inputs = replace(
                first_inputs,
                heating_power_w_m2=heat_sum / n_control,
                roof_opening=roof_sum / n_control,
                forced_ventilation_control=forced_sum / n_control,
                co2_injection_mg_m2_s=dose_sum / n_control,
            )
            record_sample = first_sample
        records.append(
            ForwardRecord(
                time_s=time_s,
                state=state,
                actuator=record_actuator,
                inputs=record_inputs,
                measurement=record_sample,
            )
        )

    ledger = ForwardConsumptionLedger(
        heat_delivered_kwh_m2=heat_kwh,
        fuel_gas_kwh_m2=fuel_kwh,
        heating_hours_at_capacity=capacity_hours,
        fan_electricity_kwh_m2=fan_kwh,
        ventilation_open_hours=vent_open_hours,
        ventilation_hours_at_capacity=vent_capacity_hours,
        co2_dosed_kg_m2=co2_dosed_kg,
        co2_source_fuel_kwh_m2=co2_fuel_kwh,
        co2_dosing_hours=co2_dosing_hours,
    )
    return ForwardResult(
        records=tuple(records),
        ledger=ledger,
        saturated_step_count=saturated_step_count,
        ventilation_saturated_step_count=ventilation_saturated_step_count,
        co2_saturated_step_count=co2_saturated_step_count,
    )
