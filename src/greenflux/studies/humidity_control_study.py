"""Chance-constrained vs deterministic humidity control, as a first-class study.

This analysis lived in `examples/humidity_chance_constraint.py` while every other study lived
under `studies/`. That was an accident of history -- it was written last, as a rescue experiment
once the margin-based findings had collapsed -- and it left the repository's only robust control
result outside the layer that indexes and reproduces results.

It is the one finding whose sign, magnitude and significance all survived the July 2026 physics
corrections, and it grew rather than shrank (6.33 -> 19.50 violation hours avoided per week). The
reason is structural and worth stating: it measures **constraint satisfaction**, which barely
depends on the plant's absolute calibration, where the others measured **expected margin**, which
depends on it entirely.
"""

from __future__ import annotations

import statistics as st
from dataclasses import replace

import numpy as np

from greenflux.analysis.humidity_control import choose_roof_opening
from greenflux.constants import celsius_to_kelvin, kelvin_to_celsius
from greenflux.control.heating_actuator import HeatingActuator
from greenflux.control.heating_setpoint import ConstantSetpoint
from greenflux.control.pi_controller import PIControllerParameters
from greenflux.equations.psychrometrics import saturated_vapour_pressure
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


def _actuator(rated_w_m2: float) -> HeatingActuator:
    return HeatingActuator(
        rated_capacity_w_m2=rated_w_m2,
        efficiency=0.9,
        controller=PIControllerParameters(
            proportional_gain=150.0, integral_gain=0.25, output_max=rated_w_m2
        ),
    )


def _relative_humidity_percent(state) -> float:
    return 100.0 * state.vapour_pressure_pa / saturated_vapour_pressure(
        kelvin_to_celsius(state.air_temperature_k)
    )


def run_humidity_chance_constraint_study(project, params: dict, *, data_root) -> dict:
    """Compare five roof-opening policies on hours spent above a relative-humidity limit.

    The metric is **violations, not margin**. Measuring expected margin is precisely how this
    repository previously concluded, wrongly, that uncertainty modelling bought nothing:
    stochastic optimisation pays where uncertainty threatens something irreversible, and the
    quantity that shows it is constraint satisfaction.
    """

    limit = float(params.get("humidity_limit_percent", 85.0))
    epsilon = float(params.get("epsilon", 0.10))
    hours = int(params.get("hours", 168))
    start_day = int(params.get("start_day", 40))
    seed = int(params.get("seed", 7))
    n_scenarios = int(params.get("n_scenarios", 8))
    setpoint_c = float(params.get("setpoint_c", 18.0))
    rated_w_m2 = float(params.get("rated_heat_w_m2", 300.0))
    dt_s = float(params.get("dt_s", 900.0))
    candidates = tuple(params.get("roof_candidates", (0.0, 0.01, 0.02, 0.03, 0.05, 0.07, 0.1, 0.15, 0.2, 0.35, 0.6)))
    temp_sigma = float(params.get("forecast_temperature_sigma_c", 1.0))
    solar_sigma = float(params.get("forecast_solar_sigma_log", 0.25))

    unit = _build_study_unit(project)
    profile = _study_calibration_profile(project)
    weather = _resolve_weather(project, data_root=data_root)
    t0 = weather.records[0].time_s + start_day * 86400.0

    def schedule_for(roof, temperature_offset_k=0.0, solar_scale=1.0):
        base = greenhouse_unit_weather_input_schedule(
            weather,
            controls=GreenhouseUnitWeatherControls(roof_opening=roof),
            project=project,
            calibration_profile=profile,
        )

        def schedule(time_s, state):
            inputs = base(time_s, state)
            if temperature_offset_k or solar_scale != 1.0:
                inputs = replace(
                    inputs,
                    outside_temperature_k=inputs.outside_temperature_k + temperature_offset_k,
                    global_radiation_w_m2=inputs.global_radiation_w_m2 * solar_scale,
                )
            return inputs

        return schedule

    def step(state, hour, roof, temperature_offset_k=0.0, solar_scale=1.0):
        start_s = t0 + hour * 3600.0
        return simulate_forward(
            unit,
            input_schedule=schedule_for(roof, temperature_offset_k, solar_scale),
            setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(setpoint_c)),
            heating_actuator=_actuator(rated_w_m2),
            initial_state=state,
            start_s=start_s,
            stop_s=start_s + 3600.0,
            dt_s=dt_s,
            solver="ivp",
        )

    rng = np.random.default_rng(seed)
    # ONE forecast realisation per hour, shared by every policy: they see the same information
    # and differ only in whether they treat it as certain.
    forecast = [
        (float(rng.normal(0.0, temp_sigma)), float(np.exp(rng.normal(0.0, solar_sigma))))
        for _ in range(hours)
    ]
    ensemble = [
        [
            (float(rng.normal(0.0, temp_sigma)), float(np.exp(rng.normal(0.0, solar_sigma))))
            for _ in range(n_scenarios)
        ]
        for _ in range(hours)
    ]

    def _predict_rh(state, hour, offsets):
        def predict(roof):
            return [
                _relative_humidity_percent(
                    step(state, hour, roof, offset, scale).states()[-1]
                )
                for offset, scale in offsets
            ]

        return predict

    def deterministic(state, hour):
        return choose_roof_opening(
            candidates, _predict_rh(state, hour, [forecast[hour]]), limit=limit, epsilon=0.0
        )

    def chance_constrained(state, hour):
        return choose_roof_opening(
            candidates, _predict_rh(state, hour, ensemble[hour]), limit=limit, epsilon=epsilon
        )

    def reactive(state, _hour):
        return 0.2 if _relative_humidity_percent(state) > limit else 0.0

    policies = {
        "always_closed": lambda _s, _h: 0.0,
        "always_open": lambda _s, _h: max(candidates),
        "reactive_rule": reactive,
        "deterministic_mpc": deterministic,
        "chance_constrained_mpc": chance_constrained,
    }

    results = {}
    for name, pick in policies.items():
        state, violations, gas, openings = _initial_crop_state(setpoint_c), 0.0, 0.0, []
        for hour in range(hours):
            roof = pick(state, hour)
            outcome = step(state, hour, roof)   # the PLANT always runs on the REAL weather
            state = outcome.states()[-1]
            openings.append(roof)
            gas += outcome.ledger.fuel_gas_kwh_m2
            if _relative_humidity_percent(state) > limit:
                violations += 1.0
        results[name] = {
            "violation_hours": violations,
            "violation_fraction": violations / hours,
            "gas_kwh_m2": gas,
            "mean_roof_opening": st.mean(openings),
        }

    cc = results["chance_constrained_mpc"]
    dt = results["deterministic_mpc"]
    return {
        "humidity_limit_percent": limit,
        "epsilon": epsilon,
        "hours": hours,
        "per_policy": results,
        "violation_hours_avoided_vs_deterministic": dt["violation_hours"] - cc["violation_hours"],
        "extra_gas_vs_deterministic_percent": 100.0 * (cc["gas_kwh_m2"] / dt["gas_kwh_m2"] - 1.0),
        "gas_fraction_of_always_open": cc["gas_kwh_m2"] / results["always_open"]["gas_kwh_m2"],
        "epsilon_realised": cc["violation_fraction"],
    }
