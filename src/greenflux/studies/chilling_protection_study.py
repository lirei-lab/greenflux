"""Chilling protection under a capacity-limited boiler: the second constraint case.

Designed in the second-constraint case design note (internal), which pre-registers what would falsify the
rule this tests. That rule -- **constraint satisfaction survives a change of plant, expected
margin does not** -- currently rests on the humidity study alone. This puts it on a different
state (temperature), different actuators (heating and screen) and a different physical channel
(sensible rather than vapour).

Why the boiler is capacity-limited rather than the obvious "keep the crop warm" setup: measured on
the GreenLight LED season the real grower's heating was ample and the indoor air never fell below
12 C in 8279 hours, so an unconstrained version would be satisfied by every policy and would
measure nothing. Making capacity the binding scarcity is what makes it a problem, and it is the
post-2022 Dutch situation rather than a contrivance.

**Only the DIFFERENCE between policies is quotable.** The model's cold window is its weakest
region -- a documented cold bias, an unclosed heat-balance residual, and condensation latent heat
still unrouted, which fires precisely in cold closed humid windows. A paired comparison survives a
shared bias; the absolute hours below the limit do not.
"""

from __future__ import annotations

import statistics as st
from dataclasses import replace

import numpy as np

from greenflux.analysis.humidity_control import choose_actuation_for_lower_bound
from greenflux.constants import celsius_to_kelvin, kelvin_to_celsius
from greenflux.control.heating_actuator import HeatingActuator
from greenflux.control.heating_setpoint import ConstantSetpoint
from greenflux.control.pi_controller import PIControllerParameters
from greenflux.projects.builder import (
    GreenhouseUnitWeatherControls,
    greenhouse_unit_weather_input_schedule,
)
from greenflux.simulators.forward import simulate_forward
from greenflux.studies.planning_common import (
    _build_study_unit,
    _initial_crop_state,
    _resolve_weather,
    _study_calibration_profile,
)


def run_chilling_protection_study(project, params: dict, *, data_root) -> dict:
    """Sweep the boiler capacity and compare four policies on hours below a chilling limit."""

    limit_c = float(params.get("chilling_limit_c", 12.0))
    epsilon = float(params.get("epsilon", 0.10))
    hours = int(params.get("hours", 168))
    start_day = int(params.get("start_day", 40))
    seed = int(params.get("seed", 7))
    n_scenarios = int(params.get("n_scenarios", 8))
    setpoint_c = float(params.get("setpoint_c", 18.0))
    dt_s = float(params.get("dt_s", 900.0))
    capacities = tuple(params.get("rated_heat_w_m2_sweep", (20.0, 30.0, 45.0, 65.0, 100.0)))
    # ACTUATION IS THE HEATING SETPOINT, not the screen. The screen route is closed: measured
    # 2026-08-03, the screen has no thermal authority here and giving it any makes validation
    # worse, because its effect is already inside the fitted envelope_u. See the study README.
    setpoints = tuple(params.get("setpoint_candidates_c", (12.0, 13.0, 14.0, 15.0, 16.0, 18.0)))
    temp_sigma = float(params.get("forecast_temperature_sigma_c", 1.5))

    unit = _build_study_unit(project)
    profile = _study_calibration_profile(project)
    weather = _resolve_weather(project, data_root=data_root)
    t0 = weather.records[0].time_s + start_day * 86400.0

    def step(state, hour, setpoint, rated_w_m2, temperature_offset_k=0.0):
        base = greenhouse_unit_weather_input_schedule(
            weather,
            controls=GreenhouseUnitWeatherControls(),
            project=project,
            calibration_profile=profile,
        )

        def schedule(time_s, inner_state):
            inputs = base(time_s, inner_state)
            if temperature_offset_k:
                inputs = replace(
                    inputs, outside_temperature_k=inputs.outside_temperature_k + temperature_offset_k
                )
            return inputs

        start_s = t0 + hour * 3600.0
        return simulate_forward(
            unit,
            input_schedule=schedule,
            setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(setpoint)),
            heating_actuator=HeatingActuator(
                rated_capacity_w_m2=rated_w_m2,
                efficiency=0.9,
                controller=PIControllerParameters(
                    proportional_gain=150.0, integral_gain=0.25, output_max=rated_w_m2
                ),
            ),
            initial_state=state,
            start_s=start_s,
            stop_s=start_s + 3600.0,
            dt_s=dt_s,
            solver="ivp",
        )

    rng = np.random.default_rng(seed)
    forecast = [float(rng.normal(0.0, temp_sigma)) for _ in range(hours)]
    ensemble = [
        [float(rng.normal(0.0, temp_sigma)) for _ in range(n_scenarios)] for _ in range(hours)
    ]

    def _predict(state, hour, rated, offsets):
        # A lower setpoint is the CHEAP actuation, so "smallest feasible" is the least pre-heating
        # that holds the limit. With setpoint == limit the controller tracks the limit itself and
        # violates about half the time; the margin it buys above that is the whole question.
        def predict(setpoint):
            return [
                kelvin_to_celsius(step(state, hour, setpoint, rated, off).states()[-1].air_temperature_k)
                for off in offsets
            ]

        return predict

    def _run(pick, rated):
        state, below, gas, chosen = _initial_crop_state(setpoint_c), 0.0, 0.0, []
        for hour in range(hours):
            setpoint = pick(state, hour, rated)
            outcome = step(state, hour, setpoint, rated)   # plant on the REAL weather
            state = outcome.states()[-1]
            chosen.append(setpoint)
            gas += outcome.ledger.fuel_gas_kwh_m2
            if kelvin_to_celsius(state.air_temperature_k) < limit_c:
                below += 1.0
        return {
            "hours_below_limit": below,
            "violation_fraction": below / hours,
            "gas_kwh_m2": gas,
            "mean_setpoint_c": st.mean(chosen),
        }

    policies = {
        "setpoint_at_limit": lambda _s, _h, _r: min(setpoints),
        "setpoint_max": lambda _s, _h, _r: max(setpoints),
        "deterministic_mpc": lambda s, h, r: choose_actuation_for_lower_bound(
            setpoints, _predict(s, h, r, [forecast[h]]), limit=limit_c, epsilon=0.0
        ),
        "chance_constrained_mpc": lambda s, h, r: choose_actuation_for_lower_bound(
            setpoints, _predict(s, h, r, ensemble[h]), limit=limit_c, epsilon=epsilon
        ),
    }

    sweep = {}
    for rated in capacities:
        per_policy = {name: _run(pick, rated) for name, pick in policies.items()}
        cc = per_policy["chance_constrained_mpc"]
        det = per_policy["deterministic_mpc"]
        sweep[str(rated)] = {
            "per_policy": per_policy,
            "hours_avoided_vs_deterministic": det["hours_below_limit"] - cc["hours_below_limit"],
            "extra_gas_vs_deterministic_percent": (
                100.0 * (cc["gas_kwh_m2"] / det["gas_kwh_m2"] - 1.0) if det["gas_kwh_m2"] else 0.0
            ),
        }

    # The binding band is where the constraint is neither trivially met nor hopeless; it is the
    # only region where the comparison carries information, so name it rather than leaving a
    # reader to infer it from the table.
    binding = [
        cap for cap, block in sweep.items()
        if 0.0 < block["per_policy"]["deterministic_mpc"]["violation_fraction"] < 0.9
    ]
    return {
        "chilling_limit_c": limit_c,
        "epsilon": epsilon,
        "hours": hours,
        "capacity_sweep_w_m2": list(capacities),
        "sweep": sweep,
        "binding_capacities": binding,
        "note": (
            "Only the DIFFERENCE between policies is quotable. The model's cold window carries a "
            "documented bias and an unrouted condensation latent-heat term, so absolute hours "
            "below the limit are not trustworthy."
        ),
    }
