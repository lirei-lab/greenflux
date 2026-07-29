"""Parallel full-physics Monte Carlo over realized weather paths for the stochastic_mpc study.

The macro sweep (`analysis/receding_horizon.monte_carlo_modes`) is cheap but executes the linear
surrogate as the plant. This module runs the same three modes over realized paths with the FULL
simulator, one path per process, so the expectation is measured with plant-model mismatch present.
"""

from __future__ import annotations

import math
import statistics

MODES = ("open_loop", "stochastic_mpc", "deterministic_mpc")


def aggregate_physics_results(per_path: dict) -> dict:
    """Aggregate per-path realized margins into means, tails and PAIRED standard errors.

    Modes are compared on the *same* paths (common random numbers), so the differences are paired
    — which is what makes a modest number of expensive physics paths informative.
    """

    if not per_path:
        raise ValueError("per_path must be non-empty")
    order = sorted(per_path)
    margins = {mode: [per_path[i][mode] for i in order] for mode in MODES}

    def _mean(xs):
        return sum(xs) / len(xs)

    def _se(xs):
        return statistics.pstdev(xs) / math.sqrt(len(xs)) if len(xs) > 1 else 0.0

    feedback = [s - o for s, o in zip(margins["stochastic_mpc"], margins["open_loop"])]
    stochastic = [s - d for s, d in zip(margins["stochastic_mpc"], margins["deterministic_mpc"])]
    wins = sum(1 for x in stochastic if x >= 0.0)
    return {
        "n_paths": len(order),
        "per_mode_mean": {m: _mean(v) for m, v in margins.items()},
        "per_mode_std": {
            m: (statistics.pstdev(v) if len(v) > 1 else 0.0) for m, v in margins.items()
        },
        "per_mode_worst": {m: min(v) for m, v in margins.items()},
        "value_of_feedback_mean": _mean(feedback),
        "value_of_feedback_se": _se(feedback),
        "value_of_stochastic_in_loop_mean": _mean(stochastic),
        "value_of_stochastic_in_loop_se": _se(stochastic),
        "stochastic_win_rate": wins / len(order),
    }


def _run_one_path(payload):
    """Worker: run the three modes on ONE realized path with the full-physics plant.

    Module-level (picklable) and self-contained: it rebuilds the project, unit and weather in the
    child process, regenerates its assigned path deterministically, and returns realized margins.
    """

    (project_id, projects_root, data_root, params_mapping, coeffs, path_index, n_paths, seed) = (
        payload
    )

    # imported here so the parent does not pay for them at module import time
    from dataclasses import replace

    from greenflux.analysis.receding_horizon import StepOutcome, WeekSetpoints, run_closed_loop
    from greenflux.analysis.scenarios import (
        aggregate_weather_to_periods,
        estimate_weather_variability,
        sample_scenarios,
    )
    from greenflux.analysis.stochastic_planning import _mean_scenario, solve_stochastic_plan
    from greenflux.analysis.weather_paths import perturb_weather_to_path
    from greenflux.constants import celsius_to_kelvin
    from greenflux.control.heating_actuator import HeatingActuator
    from greenflux.control.heating_setpoint import ConstantSetpoint
    from greenflux.control.pi_controller import PIControllerParameters
    from greenflux.projects.builder import (
        GreenhouseUnitWeatherControls,
        build_greenhouse_unit,
        greenhouse_unit_weather_input_schedule,
    )
    from greenflux.simulators.forward import simulate_forward
    from greenflux.studies.params import PlanningStudyParams
    from greenflux.studies.planning_common import (
        _biomass_kg_m2,
        _degree_days,
        _initial_crop_state,
        _planning_inputs,
        _resolve_project,
        _forecast_center,
        _resolve_weather,
        _sample_planning_scenarios,
        _study_calibration_profile,
    )

    p = PlanningStudyParams.from_mapping(params_mapping)
    project = _resolve_project(project_id, projects_root=projects_root)
    weather = _resolve_weather(project, data_root=data_root)
    days = aggregate_weather_to_periods(weather, period_days=1.0)[: p.horizon_days]
    unit = build_greenhouse_unit(project)

    # regenerate the SAME draw the macro sweep used, and take this worker's path
    tsig, ssig = estimate_weather_variability(days)
    paths = sample_scenarios(
        days,
        n_scenarios=n_paths,
        seed=seed,
        temperature_season_sigma_c=p.temperature_season_sigma_c,
        temperature_ar1_rho=p.temperature_ar1_rho,
        temperature_daily_sigma_c=tsig,
        solar_relative_sigma=ssig,
        solar_season_sigma=p.solar_season_sigma,
        gas_price_mean=p.gas_price_mean,
        gas_price_sigma_log=p.gas_price_sigma_log,
    )
    path = paths[path_index]
    realized_weather = perturb_weather_to_path(
        weather, base_days=days, path=path, horizon_days=p.horizon_days
    )
    t0 = realized_weather.records[0].time_s
    n_weeks = p.horizon_days // p.regime_length_days
    contract = p.contracts[0]

    def step_week(sim_state, setpoints, week):
        week_start = t0 + week * p.regime_length_days * 86400.0
        schedule = greenhouse_unit_weather_input_schedule(
            realized_weather,
            controls=GreenhouseUnitWeatherControls(lighting_power_w_m2=setpoints.light_w_m2),
            project=project,
            calibration_profile=_study_calibration_profile(project),
        )
        actuator = HeatingActuator(
            rated_capacity_w_m2=p.rated_heat_w_m2,
            efficiency=p.boiler_efficiency,
            controller=PIControllerParameters(
                proportional_gain=150.0, integral_gain=0.25, output_max=p.rated_heat_w_m2
            ),
        )
        res = simulate_forward(
            unit,
            input_schedule=schedule,
            setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(setpoints.temperature_c)),
            heating_actuator=actuator,
            initial_state=sim_state,
            start_s=week_start,
            stop_s=week_start + p.regime_length_days * 86400.0,
            dt_s=p.calibration_dt_s,
            solver="ivp",
        )
        states = res.states()
        return StepOutcome(
            new_state=states[-1],
            biomass_gain_kg_m2=_biomass_kg_m2(states[-1]) - _biomass_kg_m2(states[0]),
            gas_kwh_m2=res.ledger.fuel_gas_kwh_m2,
            degree_days=_degree_days(states, res.times_s, p.base_temperature_c),
        )

    # the planner never sees the realized path: it re-plans from its own belief + banked state
    def make_plan_remaining(stochastic, forecast_path=None):
        def plan_remaining(week, banked_biomass, banked_dd):
            remaining = days[week * p.regime_length_days :]
            centre = _forecast_center(remaining, forecast_path, week, p)
            scenarios = _sample_planning_scenarios(centre, p, seed=p.seed + week)
            if not stochastic:
                scenarios = (_mean_scenario(scenarios),)
            due = min(len(remaining), max(1, contract.due_period - week * p.regime_length_days))
            plan = solve_stochastic_plan(
                _planning_inputs(
                    p,
                    coeffs,
                    scenarios,
                    n_days=len(remaining),
                    contracts=(replace(contract, due_period=due),),
                    cdd_required_per_contract={due: p.cdd_required},
                    initial_biomass_kg_m2=banked_biomass,
                    initial_degree_days=banked_dd,
                )
            )
            return WeekSetpoints(plan.temperature_c[0], plan.light_w_m2[0], plan.co2_ppm[0])

        return plan_remaining

    def plan_open_loop():
        scenarios = _sample_planning_scenarios(days, p, seed=p.seed)
        plan = solve_stochastic_plan(
            _planning_inputs(
                p,
                coeffs,
                scenarios,
                n_days=p.horizon_days,
                contracts=p.contracts,
                cdd_required_per_contract={c.due_period: p.cdd_required for c in p.contracts},
            )
        )
        return tuple(
            WeekSetpoints(plan.temperature_c[i], plan.light_w_m2[i], plan.co2_ppm[i])
            for i in range(n_weeks)
        )

    economics = dict(
        contract=contract,
        spot_price_per_kg=p.spot_price_per_kg,
        gas_price_per_kwh=path.gas_price_per_kwh,
        electricity_price_per_kwh=p.electricity_price_per_kwh,
        light_kwh_per_w=p.light_kwh_per_w,
        co2_price_per_kg=p.co2_price_per_kg,
        co2_kg_per_ppm=p.co2_kg_per_ppm,
        week_days=float(p.regime_length_days),
    )
    margins = {}
    for mode, stochastic in (
        ("open_loop", True),
        ("stochastic_mpc", True),
        ("deterministic_mpc", False),
    ):
        margins[mode] = run_closed_loop(
            mode=mode,
            n_weeks=n_weeks,
            initial_state=_initial_crop_state(),
            plan_open_loop=plan_open_loop,
            plan_remaining=make_plan_remaining(stochastic, path),
            step_week=step_week,
            **economics,
        ).realized_margin
    return path_index, margins


def run_physics_sweep(
    *,
    project_id,
    projects_root,
    data_root,
    params_mapping,
    coefficients,
    n_physics_paths,
    n_realized_paths,
    seed,
    max_workers=None,
) -> dict:
    """Run ``n_physics_paths`` full-physics paths in parallel and aggregate them."""

    import os
    from concurrent.futures import ProcessPoolExecutor

    if n_physics_paths <= 0:
        raise ValueError("n_physics_paths must be positive")
    workers = max_workers or min(os.cpu_count() or 1, n_physics_paths)
    payloads = [
        (
            project_id,
            str(projects_root),
            str(data_root),
            params_mapping,
            coefficients,
            index,
            n_realized_paths,
            seed,
        )
        for index in range(n_physics_paths)
    ]
    per_path = {}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for index, margins in pool.map(_run_one_path, payloads):
            per_path[index] = margins
    return aggregate_physics_results(per_path)
