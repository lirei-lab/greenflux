"""Reusable climate controllers ported from Modelica climate control blocks."""

from __future__ import annotations

from dataclasses import dataclass


SECONDS_PER_DAY = 24.0 * 3600.0


def clamp(value: float, lower: float = 0.0, upper: float = 1.0) -> float:
    return max(lower, min(upper, value))


def ramp(
    time_s: float,
    *,
    height: float = 1.0,
    duration_s: float = 2.0,
    offset: float = 0.0,
    start_time_s: float = 0.0,
) -> float:
    """Modelica ``Ramp`` source with step behavior when duration is zero."""

    if duration_s < 0:
        raise ValueError("duration_s must be non-negative")
    if time_s < start_time_s:
        return offset
    if duration_s == 0:
        return offset + height
    if time_s < start_time_s + duration_s:
        return offset + (time_s - start_time_s) * height / duration_s
    return offset + height


_WARM_OPEN_PROFILE = (
    (0.0, -0.01),
    (4.0 * 60.0, -0.02),
    (8.0 * 60.0, -0.03),
    (12.0 * 60.0, -0.04),
    (16.0 * 60.0, -0.04),
    (20.0 * 60.0, -0.05),
    (24.0 * 60.0, -0.05),
    (28.0 * 60.0, -0.06),
    (32.0 * 60.0, -0.70),
)

_COLD_OPEN_PROFILE = (
    (0.0, -0.01),
    (4.0 * 60.0, -0.01),
    (8.0 * 60.0, -0.01),
    (12.0 * 60.0, -0.01),
    (16.0 * 60.0, -0.02),
    (20.0 * 60.0, -0.02),
    (24.0 * 60.0, -0.02),
    (28.0 * 60.0, -0.03),
    (32.0 * 60.0, -0.03),
    (36.0 * 60.0, -0.04),
    (40.0 * 60.0, -0.04),
    (44.0 * 60.0, -0.04),
    (48.0 * 60.0, -0.04),
    (52.0 * 60.0, -0.68),
)


def _profile_value(elapsed_s: float, profile: tuple[tuple[float, float], ...]) -> float:
    return sum(ramp(elapsed_s, height=height, duration_s=60.0, start_time_s=start) for start, height in profile)


def sc_opening_closing(elapsed_s: float, *, warm_day: bool = True, opening: bool = True) -> float:
    """Thermal-screen opening/closing profile from ``SC_opening_closing``.

    The signal is screen closure fraction: ``1`` is fully closed and ``0`` is
    fully open.
    """

    profile = _WARM_OPEN_PROFILE if warm_day else _COLD_OPEN_PROFILE
    opening_value = 1.0 + _profile_value(max(0.0, elapsed_s), profile)
    if opening:
        return clamp(opening_value)
    return clamp(1.0 - opening_value)


@dataclass
class SCClosingValue:
    """Stateful wrapper for ``SC_closing_value`` rising-edge timing."""

    warm_day: bool = True
    opening: bool = True
    entry_time_s: float = 0.0
    was_active: bool = False

    def step(self, *, active: bool, time_s: float) -> float:
        if active and not self.was_active:
            self.entry_time_s = time_s
        self.was_active = active
        if not active:
            return 0.0
        return sc_opening_closing(time_s - self.entry_time_s, warm_day=self.warm_day, opening=self.opening)


@dataclass
class SCCrack:
    """Stateful ``SC_crack`` equivalent with a constant crack value."""

    sc_value: float

    def step(self, *, active: bool) -> float:
        return clamp(self.sc_value) if active else 0.0


def is_hour_in_window(hour: float, start_hour: float, end_hour: float) -> bool:
    hour = hour % 24.0
    start_hour = start_hour % 24.0
    end_hour = end_hour % 24.0
    if start_hour <= end_hour:
        return start_hour <= hour <= end_hour
    return hour >= start_hour or hour <= end_hour


@dataclass
class IlluminationOutput:
    control_signal: float
    state: str
    accumulated_par_ws_m2: float
    par_total_w_m2: float


@dataclass
class IlluminationControl:
    """Simplified explicit-state port of ``Control_Illu``."""

    r_illu_w_m2: float = 100.0
    window_start_hour: float = 6.0
    window_end_hour: float = 22.0
    low_par_w_m2: float = 40.0
    high_par_w_m2: float = 120.0
    daily_light_limit_ws_m2: float = 1.2 * 1000.0 * 3600.0
    proving_time_s: float = 30.0 * 60.0
    minimum_on_time_s: float = 120.0 * 60.0
    lamp_par_fraction: float = 0.25
    state: str = "off"
    state_time_s: float = 0.0
    accumulated_par_ws_m2: float = 0.0
    previous_hour: float | None = None

    def _set_state(self, state: str, *, elapsed_s: float = 0.0) -> None:
        if state != self.state:
            self.state = state
            self.state_time_s = elapsed_s

    def reset_daily_accumulation_if_needed(self, hour: float) -> None:
        if self.previous_hour is not None and hour < self.previous_hour:
            self.accumulated_par_ws_m2 = 0.0
        self.previous_hour = hour

    def step(self, *, hour: float, par_w_m2: float, dt_s: float) -> IlluminationOutput:
        if dt_s <= 0:
            raise ValueError("dt_s must be positive")
        if par_w_m2 < 0:
            raise ValueError("par_w_m2 must be non-negative")

        self.reset_daily_accumulation_if_needed(hour)
        in_window = is_hour_in_window(hour, self.window_start_hour, self.window_end_hour)
        can_start = in_window and self.accumulated_par_ws_m2 < self.daily_light_limit_ws_m2

        self.state_time_s += dt_s
        if self.state == "off":
            if can_start and par_w_m2 < self.low_par_w_m2:
                self._set_state("proving", elapsed_s=dt_s)
        elif self.state == "proving":
            if not can_start or par_w_m2 >= self.low_par_w_m2:
                self._set_state("off")
            elif self.state_time_s >= self.proving_time_s:
                self._set_state("on")
        elif self.state == "on" and self.state_time_s >= self.minimum_on_time_s:
            if (not in_window) or par_w_m2 > self.high_par_w_m2 or self.accumulated_par_ws_m2 >= self.daily_light_limit_ws_m2:
                self._set_state("off")
        else:
            raise ValueError(f"unknown illumination state: {self.state}")

        control_signal = 1.0 if self.state == "on" else 0.0
        par_total = par_w_m2 + control_signal * self.lamp_par_fraction * self.r_illu_w_m2
        self.accumulated_par_ws_m2 += par_total * dt_s
        return IlluminationOutput(control_signal, self.state, self.accumulated_par_ws_m2, par_total)


@dataclass
class ThermalScreenOutput:
    closure_fraction: float
    state: str


@dataclass
class ThermalScreenControl:
    """Reusable climate screen controller based on ``Control_ThScreen``.

    The output is the screen closure fraction. ``1`` means closed; ``0`` means
    fully open. Humidity crack control is enabled by default and can be disabled
    to approximate ``Control_ThScreen_basic``.
    """

    r_glob_can_min_w_m2: float = 32.0
    cold_day_delta_k: float = 7.0
    open_warm_duration_s: float = 32.0 * 60.0
    open_cold_duration_s: float = 52.0 * 60.0
    close_cold_duration_s: float = 52.0 * 60.0
    closing_hold_s: float = 2.0 * 3600.0
    humidity_crack_threshold: float = 0.83
    humidity_crack2_threshold: float = 0.85
    humidity_clear_threshold: float = 0.70
    humidity_crack2_wait_s: float = 15.0 * 60.0
    enable_humidity_crack: bool = True
    state: str = "closed"
    state_time_s: float = 0.0
    closing_condition_time_s: float = 0.0

    def _set_state(self, state: str, *, elapsed_s: float = 0.0) -> None:
        if state != self.state:
            self.state = state
            self.state_time_s = elapsed_s
            if state != "open":
                self.closing_condition_time_s = 0.0

    def _opening_state(self, *, r_glob_can_w_m2: float, t_out_k: float, t_air_sp_k: float) -> str | None:
        if r_glob_can_w_m2 <= self.r_glob_can_min_w_m2:
            return None
        if t_out_k <= t_air_sp_k - self.cold_day_delta_k:
            return "opening_cold"
        return "opening_warm"

    def step(
        self,
        *,
        t_out_k: float,
        t_air_sp_k: float,
        sc_usable: float,
        r_glob_can_w_m2: float,
        rh_air: float = 0.0,
        dt_s: float,
    ) -> ThermalScreenOutput:
        if dt_s <= 0:
            raise ValueError("dt_s must be positive")
        if not 0.0 <= rh_air <= 1.0:
            raise ValueError("rh_air must be in [0, 1]")

        remaining_s = dt_s
        for _ in range(8):
            if remaining_s <= 0.0:
                break

            opening_state = self._opening_state(
                r_glob_can_w_m2=r_glob_can_w_m2,
                t_out_k=t_out_k,
                t_air_sp_k=t_air_sp_k,
            )

            if self.state == "closed":
                if opening_state is not None:
                    self._set_state(opening_state)
                    continue
                if self.enable_humidity_crack and rh_air > self.humidity_crack_threshold:
                    self._set_state("crack")
                    continue
                self.state_time_s += remaining_s
                remaining_s = 0.0
            elif self.state == "crack":
                if opening_state is not None:
                    self._set_state(opening_state)
                    continue
                if rh_air < self.humidity_clear_threshold:
                    self._set_state("closed")
                    continue
                if rh_air > self.humidity_crack2_threshold:
                    time_to_crack2 = max(0.0, self.humidity_crack2_wait_s - self.state_time_s)
                    consumed_s = min(remaining_s, time_to_crack2)
                    self.state_time_s += consumed_s
                    remaining_s -= consumed_s
                    if self.state_time_s >= self.humidity_crack2_wait_s:
                        self._set_state("crack2")
                    continue
                self.state_time_s += remaining_s
                remaining_s = 0.0
            elif self.state == "crack2":
                if opening_state is not None:
                    self._set_state(opening_state)
                    continue
                if rh_air < self.humidity_clear_threshold:
                    self._set_state("closed")
                    continue
                self.state_time_s += remaining_s
                remaining_s = 0.0
            elif self.state == "opening_warm":
                remaining_to_open_s = max(0.0, self.open_warm_duration_s - self.state_time_s)
                consumed_s = min(remaining_s, remaining_to_open_s)
                self.state_time_s += consumed_s
                remaining_s -= consumed_s
                if self.state_time_s >= self.open_warm_duration_s:
                    self._set_state("open")
                else:
                    remaining_s = 0.0
            elif self.state == "opening_cold":
                remaining_to_open_s = max(0.0, self.open_cold_duration_s - self.state_time_s)
                consumed_s = min(remaining_s, remaining_to_open_s)
                self.state_time_s += consumed_s
                remaining_s -= consumed_s
                if self.state_time_s >= self.open_cold_duration_s:
                    self._set_state("open")
                else:
                    remaining_s = 0.0
            elif self.state == "open":
                close_condition = sc_usable > 0.0 and t_out_k < t_air_sp_k - self.cold_day_delta_k
                if close_condition:
                    remaining_to_close_s = max(0.0, self.closing_hold_s - self.closing_condition_time_s)
                    consumed_s = min(remaining_s, remaining_to_close_s)
                    self.state_time_s += consumed_s
                    self.closing_condition_time_s += consumed_s
                    remaining_s -= consumed_s
                    if self.closing_condition_time_s >= self.closing_hold_s:
                        self._set_state("closing_cold")
                    else:
                        remaining_s = 0.0
                else:
                    self.state_time_s += remaining_s
                    self.closing_condition_time_s = 0.0
                    remaining_s = 0.0
            elif self.state == "closing_cold":
                remaining_to_closed_s = max(0.0, self.close_cold_duration_s - self.state_time_s)
                consumed_s = min(remaining_s, remaining_to_closed_s)
                self.state_time_s += consumed_s
                remaining_s -= consumed_s
                if self.state_time_s >= self.close_cold_duration_s:
                    self._set_state("closed")
                else:
                    remaining_s = 0.0
            else:
                raise ValueError(f"unknown thermal screen state: {self.state}")
        else:
            raise RuntimeError("thermal screen state did not converge within the time step")

        return ThermalScreenOutput(self._closure_fraction(), self.state)

    def _closure_fraction(self) -> float:
        if self.state == "closed":
            return 1.0
        if self.state == "open":
            return 0.0
        if self.state == "opening_warm":
            return sc_opening_closing(self.state_time_s, warm_day=True, opening=True)
        if self.state == "opening_cold":
            return sc_opening_closing(self.state_time_s, warm_day=False, opening=True)
        if self.state == "closing_cold":
            return sc_opening_closing(self.state_time_s, warm_day=False, opening=False)
        if self.state == "crack":
            return 0.98
        if self.state == "crack2":
            return 0.96
        raise ValueError(f"unknown thermal screen state: {self.state}")


@dataclass
class ThermalScreenControl2(ThermalScreenControl):
    """Stateful port of ``Control_ThScreen_2``.

    This variant keeps the state-graph opening/closing behaviour and applies
    humidity/temperature cracks while the screen is otherwise closed.
    """

    humidity_setpoint: float = 0.85
    humidity_crack_closure: float = 0.96
    temperature_crack_delta_k: float = 1.5
    temperature_crack_closure: float = 0.98
    last_t_air_k: float = 293.15
    last_t_air_sp_k: float = 293.15
    last_rh_air: float = 0.0

    def step(
        self,
        *,
        t_out_k: float,
        t_air_k: float,
        t_air_sp_k: float,
        sc_usable: float,
        r_glob_can_w_m2: float,
        rh_air: float = 0.0,
        dt_s: float,
    ) -> ThermalScreenOutput:
        self.last_t_air_k = t_air_k
        self.last_t_air_sp_k = t_air_sp_k
        self.last_rh_air = rh_air
        original_humidity_crack = self.enable_humidity_crack
        self.enable_humidity_crack = False
        try:
            output = super().step(
                t_out_k=t_out_k,
                t_air_sp_k=t_air_sp_k,
                sc_usable=sc_usable,
                r_glob_can_w_m2=r_glob_can_w_m2,
                rh_air=rh_air,
                dt_s=dt_s,
            )
        finally:
            self.enable_humidity_crack = original_humidity_crack
        return ThermalScreenOutput(self._closure_fraction(), output.state)

    def _closure_fraction(self) -> float:
        base = super()._closure_fraction()
        if self.state != "closed":
            return base
        humidity_closure = self.humidity_crack_closure if self.last_rh_air > self.humidity_setpoint else 1.0
        temperature_closure = (
            self.temperature_crack_closure
            if self.last_t_air_k > self.last_t_air_sp_k + self.temperature_crack_delta_k
            else 1.0
        )
        return min(base, humidity_closure, temperature_closure)
