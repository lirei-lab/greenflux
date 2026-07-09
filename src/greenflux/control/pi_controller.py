"""Proportional-integral controller with conditional-integration anti-windup."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, kw_only=True)
class PIControllerParameters:
    """PI gains and output saturation bounds (output units: W/m²)."""

    proportional_gain_w_m2_per_k: float
    integral_gain_w_m2_per_k_s: float
    output_max_w_m2: float
    output_min_w_m2: float = 0.0

    def __post_init__(self) -> None:
        if self.proportional_gain_w_m2_per_k < 0.0:
            raise ValueError("proportional_gain_w_m2_per_k must be non-negative")
        if self.integral_gain_w_m2_per_k_s < 0.0:
            raise ValueError("integral_gain_w_m2_per_k_s must be non-negative")
        if self.output_max_w_m2 < self.output_min_w_m2:
            raise ValueError("output_max_w_m2 must be >= output_min_w_m2")


@dataclass(frozen=True)
class PIControllerState:
    """Accumulated integral term (W/m²)."""

    integral_w_m2: float = 0.0


@dataclass(frozen=True)
class PIControllerStep:
    """Controller output for one control interval."""

    output_w_m2: float
    state: PIControllerState
    saturated: bool


def pi_control_step(
    *,
    parameters: PIControllerParameters,
    state: PIControllerState,
    error_k: float,
    dt_s: float,
) -> PIControllerStep:
    """Advance the PI controller one interval.

    ``error_k`` is (setpoint - measurement) in K. Anti-windup uses conditional
    integration: the integral term is frozen whenever the output saturates and the
    error would push it further into saturation, so windup cannot accumulate.
    """

    if dt_s <= 0.0:
        raise ValueError("dt_s must be positive")

    proportional = parameters.proportional_gain_w_m2_per_k * error_k
    integral_increment = parameters.integral_gain_w_m2_per_k_s * error_k * dt_s
    candidate_integral = state.integral_w_m2 + integral_increment
    unclamped = proportional + candidate_integral

    clamped_high = unclamped > parameters.output_max_w_m2
    clamped_low = unclamped < parameters.output_min_w_m2
    saturated = clamped_high or clamped_low

    winding_up = (clamped_high and error_k > 0.0) or (clamped_low and error_k < 0.0)
    new_integral = state.integral_w_m2 if winding_up else candidate_integral

    # Output is the clamped full PI demand: at the upper bound this commands the
    # actuator to its maximum (the physically desired response when demand exceeds
    # capacity), while the frozen integral prevents windup. Recomputing the output
    # from the frozen integral would under-command at saturation.
    output = min(max(unclamped, parameters.output_min_w_m2), parameters.output_max_w_m2)
    return PIControllerStep(
        output_w_m2=output,
        state=PIControllerState(integral_w_m2=new_integral),
        saturated=saturated,
    )
