"""HVAC controller helpers ported from ``Greenhouses.ControlSystems.HVAC``."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class HVACControlParameters:
    tank_max_temperature_k: float = 273.15 + 60.0
    tank_min_temperature_k: float = 273.15 + 50.0
    mass_flow_max_kg_s: float = 38.0
    hp_low_tes_limit_k: float = 333.15
    electrical_heater_delay_s: float = 1000.0

    def __post_init__(self) -> None:
        if self.tank_min_temperature_k >= self.tank_max_temperature_k:
            raise ValueError("tank_min_temperature_k must be below tank_max_temperature_k")
        if self.mass_flow_max_kg_s <= 0:
            raise ValueError("mass_flow_max_kg_s must be positive")
        if self.electrical_heater_delay_s < 0:
            raise ValueError("electrical_heater_delay_s must be non-negative")

    @property
    def low_mass_flow_threshold_kg_s(self) -> float:
        return 0.1 * self.mass_flow_max_kg_s

    @property
    def electrical_hysteresis_low_k(self) -> float:
        return self.tank_min_temperature_k - 5.0

    @property
    def electrical_hysteresis_high_k(self) -> float:
        return self.tank_max_temperature_k - 5.0


@dataclass(frozen=True)
class HVACControl1Inputs:
    time_s: float
    tank_temperature_k: float
    low_tes_temperature_k: float
    primary_mass_flow_kg_s: float
    high_tank_temperature_k: float = 273.15 + 90.0


@dataclass(frozen=True)
class HVACControl2Inputs:
    time_s: float
    tank_temperature_k: float
    low_tes_temperature_k: float
    supply_hx_temperature_k: float
    primary_mass_flow_kg_s: float = 30.0


@dataclass(frozen=True)
class HVACControlSignals:
    chp: bool
    heat_pump: bool
    electrical_heater: bool
    running: bool
    electrical_hysteresis_high: bool


class Hysteresis:
    """Modelica-style boolean hysteresis block."""

    def __init__(self, *, low: float, high: float, initial: bool = False) -> None:
        if low >= high:
            raise ValueError("low must be below high")
        self.low = low
        self.high = high
        self.value = initial

    def step(self, signal: float) -> bool:
        if signal > self.high:
            self.value = True
        elif signal < self.low:
            self.value = False
        return self.value


def control_1_start_condition(inputs: HVACControl1Inputs, parameters: HVACControlParameters) -> bool:
    """Transition ``T1`` in ``Control_1.mo``."""

    enough_flow = inputs.primary_mass_flow_kg_s > parameters.low_mass_flow_threshold_kg_s
    high_flow = inputs.primary_mass_flow_kg_s > parameters.mass_flow_max_kg_s
    return (
        inputs.tank_temperature_k < parameters.tank_min_temperature_k
        and inputs.high_tank_temperature_k < parameters.tank_max_temperature_k
        and enough_flow
    ) or (inputs.tank_temperature_k < parameters.tank_max_temperature_k - 10.0 and high_flow)


def control_1_stop_condition(inputs: HVACControl1Inputs, parameters: HVACControlParameters) -> bool:
    """Transition ``T2`` in ``Control_1.mo``."""

    return (
        inputs.tank_temperature_k > parameters.tank_max_temperature_k
        or inputs.primary_mass_flow_kg_s <= parameters.low_mass_flow_threshold_kg_s
        or inputs.high_tank_temperature_k > parameters.tank_max_temperature_k
    )


def control_2_start_condition(inputs: HVACControl2Inputs, parameters: HVACControlParameters) -> bool:
    """Transition ``T1`` in ``Control_2.mo``."""

    return (
        inputs.tank_temperature_k < parameters.tank_min_temperature_k
        and inputs.supply_hx_temperature_k < 363.15
        and inputs.primary_mass_flow_kg_s > parameters.low_mass_flow_threshold_kg_s
    )


def control_2_stop_condition(inputs: HVACControl2Inputs, parameters: HVACControlParameters) -> bool:
    """Transition ``T2`` in ``Control_2.mo`` before its 60 s timer."""

    return (
        inputs.tank_temperature_k > parameters.tank_max_temperature_k
        or inputs.supply_hx_temperature_k > 363.15
        or inputs.primary_mass_flow_kg_s < parameters.low_mass_flow_threshold_kg_s
    )


class HVACControl1:
    """Stateful helper for ``Control_1.mo``."""

    def __init__(self, parameters: HVACControlParameters = HVACControlParameters()) -> None:
        self.parameters = parameters
        self.running = False
        self._heater_hysteresis = Hysteresis(
            low=parameters.electrical_hysteresis_low_k,
            high=parameters.electrical_hysteresis_high_k,
            initial=False,
        )

    def step(self, inputs: HVACControl1Inputs) -> HVACControlSignals:
        if self.running and control_1_stop_condition(inputs, self.parameters):
            self.running = False
        elif not self.running and control_1_start_condition(inputs, self.parameters):
            self.running = True
        return _signals(
            running=self.running,
            low_tes_temperature_k=inputs.low_tes_temperature_k,
            tank_temperature_k=inputs.tank_temperature_k,
            time_s=inputs.time_s,
            parameters=self.parameters,
            heater_hysteresis=self._heater_hysteresis,
        )


class HVACControl2:
    """Stateful helper for ``Control_2.mo`` with its timed stop transition."""

    def __init__(
        self,
        parameters: HVACControlParameters = HVACControlParameters(),
        *,
        stop_wait_time_s: float = 60.0,
    ) -> None:
        if stop_wait_time_s < 0:
            raise ValueError("stop_wait_time_s must be non-negative")
        self.parameters = parameters
        self.stop_wait_time_s = stop_wait_time_s
        self.running = False
        self._stop_condition_time_s = 0.0
        self._last_time_s: float | None = None
        self._heater_hysteresis = Hysteresis(
            low=parameters.electrical_hysteresis_low_k,
            high=parameters.electrical_hysteresis_high_k,
            initial=False,
        )

    def step(self, inputs: HVACControl2Inputs) -> HVACControlSignals:
        dt_s = self._elapsed_time(inputs.time_s)
        if self.running:
            if control_2_stop_condition(inputs, self.parameters):
                self._stop_condition_time_s += dt_s
                if self._stop_condition_time_s >= self.stop_wait_time_s:
                    self.running = False
                    self._stop_condition_time_s = 0.0
            else:
                self._stop_condition_time_s = 0.0
        elif control_2_start_condition(inputs, self.parameters):
            self.running = True
            self._stop_condition_time_s = 0.0
        return _signals(
            running=self.running,
            low_tes_temperature_k=inputs.low_tes_temperature_k,
            tank_temperature_k=inputs.tank_temperature_k,
            time_s=inputs.time_s,
            parameters=self.parameters,
            heater_hysteresis=self._heater_hysteresis,
        )

    def _elapsed_time(self, time_s: float) -> float:
        if self._last_time_s is None:
            self._last_time_s = time_s
            return 0.0
        dt_s = time_s - self._last_time_s
        if dt_s < 0:
            raise ValueError("time_s must be monotonic")
        self._last_time_s = time_s
        return dt_s


def _signals(
    *,
    running: bool,
    low_tes_temperature_k: float,
    tank_temperature_k: float,
    time_s: float,
    parameters: HVACControlParameters,
    heater_hysteresis: Hysteresis,
) -> HVACControlSignals:
    heater_high = heater_hysteresis.step(tank_temperature_k)
    return HVACControlSignals(
        chp=running,
        heat_pump=running and low_tes_temperature_k < parameters.hp_low_tes_limit_k,
        electrical_heater=(not heater_high) and time_s > parameters.electrical_heater_delay_s,
        running=running,
        electrical_hysteresis_high=heater_high,
    )


__all__ = [
    "HVACControl1",
    "HVACControl1Inputs",
    "HVACControl2",
    "HVACControl2Inputs",
    "HVACControlParameters",
    "HVACControlSignals",
    "Hysteresis",
    "control_1_start_condition",
    "control_1_stop_condition",
    "control_2_start_condition",
    "control_2_stop_condition",
]
