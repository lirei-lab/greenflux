"""Control-system models ported from ``Greenhouses.ControlSystems``."""

from __future__ import annotations

from dataclasses import dataclass
from math import exp


def clamp(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, value))


@dataclass
class PIDController:
    """ISA PID controller with anti-windup and explicit state."""

    kp: float
    ti_s: float
    pv_min: float
    pv_max: float
    cs_min: float
    cs_max: float
    td_s: float = 0.0
    nd: float = 1.0
    ni: float = 1.0
    b: float = 1.0
    c: float = 0.0
    integral: float = 0.0
    derivative_state: float = 0.0

    def scaled_pv(self, value: float) -> float:
        return (value - self.pv_min) / (self.pv_max - self.pv_min)

    def unscale_cs(self, value: float) -> float:
        return self.cs_min + value * (self.cs_max - self.cs_min)

    def step(self, *, process_value: float, setpoint: float, dt_s: float) -> float:
        if dt_s <= 0:
            raise ValueError("dt_s must be positive")
        sp_s = self.scaled_pv(setpoint)
        pv_s = self.scaled_pv(process_value)
        proportional = self.b * sp_s - pv_s

        derivative = 0.0
        if self.td_s > 0:
            target = self.c * sp_s - pv_s
            tau = self.td_s / self.nd
            self.derivative_state += dt_s / tau * (target - self.derivative_state)
            derivative = self.nd * (target - self.derivative_state)

        before_saturation = self.kp * (proportional + self.integral + derivative)
        saturated = clamp(before_saturation, 0.0, 1.0)
        if self.ti_s > 0:
            track = (saturated - before_saturation) / (self.kp * self.ni)
            self.integral += dt_s / self.ti_s * (sp_s - pv_s + track)
        return self.unscale_cs(saturated)


def window_opening_t_mdot(
    *,
    temperature_air_k: float,
    temperature_air_setpoint_k: float,
    mass_flow_kg_s: float,
    u_max: float = 1.0,
    dt_s: float = 60.0,
) -> float:
    pid_heating = PIDController(kp=-0.5, ti_s=500.0, pv_min=285.15, pv_max=303.15, cs_min=0.0, cs_max=u_max)
    pid_no_heating = PIDController(kp=-0.5, ti_s=500.0, pv_min=285.15, pv_max=303.15, cs_min=0.0, cs_max=u_max)
    cs_heating = pid_heating.step(process_value=temperature_air_k, setpoint=299.15, dt_s=dt_s)
    cs_no_heating = pid_no_heating.step(
        process_value=temperature_air_k,
        setpoint=temperature_air_setpoint_k + 2.0,
        dt_s=dt_s,
    )
    heating_weight = 1 / (1 + exp(-200 * (mass_flow_kg_s - 0.05)))
    no_heating_weight = 1 / (1 + exp(200 * (mass_flow_kg_s - 0.05)))
    return heating_weight * cs_heating + no_heating_weight * cs_no_heating


def window_opening_rh_t_mdot(
    *,
    relative_humidity: float,
    temperature_air_k: float,
    temperature_air_setpoint_k: float,
    mass_flow_kg_s: float,
    u_max: float = 1.0,
    dt_s: float = 60.0,
) -> float:
    pid_rh = PIDController(kp=-0.5, ti_s=650.0, pv_min=0.1, pv_max=1.0, cs_min=0.0, cs_max=u_max)
    rh_cs = pid_rh.step(process_value=relative_humidity, setpoint=0.85, dt_s=dt_s)
    t_cs = window_opening_t_mdot(
        temperature_air_k=temperature_air_k,
        temperature_air_setpoint_k=temperature_air_setpoint_k,
        mass_flow_kg_s=mass_flow_kg_s,
        u_max=u_max,
        dt_s=dt_s,
    )
    return max(rh_cs, t_cs)


def dehumidifier_control(*, temperature_air_k: float, relative_humidity: float, dt_s: float = 60.0) -> tuple[bool, float]:
    pid = PIDController(kp=-0.9, ti_s=100.0, pv_min=0.0, pv_max=1.0, cs_min=0.0, cs_max=1.0)
    control_signal = pid.step(process_value=relative_humidity, setpoint=0.85, dt_s=dt_s)
    enabled = temperature_air_k < 293.15
    disabled = temperature_air_k > 295.15
    return enabled and not disabled, control_signal
