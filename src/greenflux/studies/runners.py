"""Study runners: resolve a project + weather, then run the typed analysis."""

from __future__ import annotations

import statistics
from dataclasses import replace
from pathlib import Path

import numpy as np

from greenflux.analysis.anomaly.classify import classify_anomaly
from greenflux.analysis.anomaly.detectors import cusum_first_alarm
from greenflux.analysis.anomaly.faults import SensorDrift
from greenflux.analysis.anomaly.residuals import build_residuals
from greenflux.analysis.planning_surrogate import MacroObservation, fit_macro_coefficients
from greenflux.analysis.scenarios import (
    PeriodWeather,
    aggregate_weather_to_periods,
    blend_forecast_center,
    estimate_weather_variability,
    sample_scenarios,
)
from greenflux.analysis.macro_plant import (
    macro_week_outcome,
    macro_yield_gain_from_response,
)
from greenflux.analysis.receding_horizon import (
    MODES,
    MonteCarloResult,
    StepOutcome,
    WeekSetpoints,
    monte_carlo_modes,
    run_closed_loop,
)
from greenflux.analysis.stochastic_planning import (
    PlanningInputs,
    _mean_scenario,
    solve_stochastic_plan,
    stochastic_value_metrics,
)
from greenflux.constants import celsius_to_kelvin, kelvin_to_celsius
from greenflux.control.heating_actuator import HeatingActuator
from greenflux.control.heating_setpoint import ConstantSetpoint
from greenflux.control.pi_controller import PIControllerParameters
from greenflux.crop.model import StagedTomatoCropModel
from greenflux.projects.builder import (
    GreenhouseUnitWeatherControls,
    _resolve_forcing_source,
    greenhouse_unit_weather_input_schedule,
    resolve_project_weather,
)
from greenflux.projects.store import load_project
from greenflux.provenance import RunProvenance
from greenflux.simulators.forward import ForwardRecord, simulate_forward
from greenflux.studies.params import AnomalyStudyParams, PlanningStudyParams
from greenflux.studies.planning_common import (
    _biomass_kg_m2,
    _calibrate_macro,
    _degree_days,
    _forecast_center,
    _initial_crop_state,
    _mean_air_temperature_c,
    _planning_forward,
    _banked_light_mol,
    _measure_yield_response,
    _planning_inputs,
    _remaining_offtake,
    _resolve_project,
    _resolve_weather,
    _sample_planning_scenarios,
    _build_study_unit,
    _study_calibration_profile,
    _weather_process,
    conditioned_state_at_week,
    sample_conditioned_ensemble,
)
from greenflux.studies.schema import StudyDefinition
from greenflux.systems.greenhouse_unit import GreenhouseUnitState


def _study_metrics(study_type: str, result: dict) -> dict:
    """A few headline scalars from a study result, for the provenance envelope."""

    if study_type == "stochastic_planning":
        return {k: result.get(k) for k in ("status", "expected_margin") if k in result}
    if study_type == "anomaly_detection":
        return {k: result.get(k) for k in ("correct", "total") if k in result}
    return {}


def run_study(study: StudyDefinition, *, projects_root, data_root, run_id=None) -> dict:
    """Validate, resolve the project, dispatch, and wrap the analysis in a run-record.

    Returns a run-record ``{"provenance": {...}, "result": {...}}`` whose provenance block is
    the same envelope emitted by the experiment framework — one shared run-record shape.
    """

    study.validate()
    project = _resolve_project(study.project_id, projects_root=projects_root)
    if study.type == "stochastic_planning":
        result = run_planning_study(project, study.params, data_root=data_root)
    elif study.type == "anomaly_detection":
        result = run_anomaly_study(project, study.params, data_root=data_root)
    elif study.type == "chance_constrained_control":
        from greenflux.studies.humidity_control_study import (
            run_humidity_chance_constraint_study,
        )

        result = run_humidity_chance_constraint_study(project, study.params, data_root=data_root)
    elif study.type == "chilling_protection":
        from greenflux.studies.chilling_protection_study import run_chilling_protection_study

        result = run_chilling_protection_study(project, study.params, data_root=data_root)
    elif study.type == "stochastic_mpc":
        result = run_stochastic_mpc_study(
            project,
            study.params,
            data_root=data_root,
            project_id=study.project_id,
            projects_root=projects_root,
        )
    else:
        raise ValueError(f"unknown study type '{study.type}'")
    provenance = RunProvenance.create(
        kind="study",
        run_id=study.study_id,
        project_id=study.project_id,
        metrics=_study_metrics(study.type, result),
    )
    return {"provenance": provenance.to_dict(), "result": result}


# --- planning runner (ported from the stochastic-planning example) ---

def run_planning_study(project, params, *, data_root) -> dict:
    p = PlanningStudyParams.from_mapping(params)
    if p.affine_rule or p.use_weather_process:
        # the affine rule and the conditioned ensemble are closed-loop (stochastic_mpc) features;
        # the open-loop stochastic_planning study solves one LP over the whole horizon and cannot
        # consume them. Reject loudly rather than silently ignoring the options.
        raise ValueError(
            "affine_rule / use_weather_process apply only to the stochastic_mpc study; "
            "the stochastic_planning study does not consume them"
        )
    weather = _resolve_weather(project, data_root=data_root, forcing_source=p.forcing_source)
    # Daily-resolution dynamics: aggregate weather to one bucket per day.
    days = aggregate_weather_to_periods(weather, period_days=1.0)
    if len(days) < p.horizon_days:
        raise ValueError(f"weather covers {len(days)} days; study needs {p.horizon_days}")
    days = days[: p.horizon_days]
    unit = _build_study_unit(project)
    t0 = weather.records[0].time_s

    coeffs, calib_start, calib_stop, calib_outdoor = _calibrate_macro(
        unit, weather, days, p, t0, project=project
    )
    scenarios = _sample_planning_scenarios(days, p, seed=p.seed)
    inputs = _planning_inputs(
        p,
        coeffs,
        scenarios,
        n_days=p.horizon_days,
        contracts=p.contracts,
        cdd_required_per_contract={c.due_period: p.cdd_required for c in p.contracts},
    )
    plan = solve_stochastic_plan(inputs)
    value = stochastic_value_metrics(inputs)

    # Validate: run the first committed weekly regime through the simulator over the
    # calibration window; compare realized gas/degree-days to the macro prediction.
    planned_regime0 = plan.temperature_c[0] if plan.temperature_c else 18.0
    val = _planning_forward(
        unit, weather, planned_regime0, 0.0, calib_start, calib_stop, p, project=project
    )
    dd_sim = _degree_days(val.states(), val.times_s, p.base_temperature_c)
    return {
        "status": plan.status,
        "expected_margin": plan.expected_margin,
        "regime_length_days": p.regime_length_days,
        "stochastic_value": {
            "rp_stochastic_margin": value.rp,
            "eev_mean_forecast_margin": value.eev,
            "ws_wait_and_see_margin": value.ws,
            "vss": value.vss,
            "evpi": value.evpi,
        },
        "plan_temperature_c": list(plan.temperature_c),  # one value per weekly regime
        "plan_light_w_m2": list(plan.light_w_m2),
        "plan_co2_ppm": list(plan.co2_ppm),
        "committed_contract_quantity_kg_m2": list(plan.contract_quantity_kg_m2),
        "coefficients": {
            "gas_kwh_per_degreeday_m2": coeffs.gas_kwh_per_degreeday_m2,
            "biomass_kg_per_light_mol": coeffs.biomass_kg_per_light_mol,
            "biomass_kg_per_co2_ppm": coeffs.biomass_kg_per_co2_ppm,
        },
        "validation": {
            "planned_regime0_temperature_c": planned_regime0,
            "gas_macro_at_realized_dd_kwh_m2": coeffs.gas_kwh_per_degreeday_m2 * dd_sim,
            "gas_simulator_kwh_m2": val.ledger.fuel_gas_kwh_m2,
            "degree_days_planned_setpoint_basis": max(planned_regime0 - calib_outdoor, 0.0)
            * p.calibration_window_days,
            "degree_days_simulator_realized": dd_sim,
        },
    }


# --- stochastic MPC runner (receding horizon over the full-physics plant) ---

def _mode_summary(result) -> dict:
    """One executed season, reported the way the off-take literature reports it."""

    summary = {
        "realized_margin": result.realized_margin,
        "realized_biomass_kg_m2": result.realized_biomass_kg_m2,
        "shortfall_kg_m2": result.shortfall_kg_m2,
        "weekly_light_w_m2": [round(s.light_w_m2, 1) for s in result.weekly_setpoints],
    }
    if result.economics is not None:
        summary["economics"] = {
            "revenue": result.economics.revenue,
            "penalty": result.economics.penalty,
            "gas_cost": result.economics.gas_cost,
            "electricity_cost": result.economics.light_cost,
            "co2_cost": result.economics.co2_cost,
        }
    if result.per_delivery:
        summary["deliveries"] = [
            {
                "due_day": d.due_period,
                "cumulative_target_kg_m2": d.cumulative_target_kg_m2,
                "cumulative_yield_kg_m2": d.cumulative_yield_kg_m2,
                "shortfall_kg_m2": d.shortfall_kg_m2,
                "surplus_kg_m2": d.surplus_kg_m2,
                "penalty": d.penalty,
            }
            for d in result.per_delivery
        ]
        summary["delivery_shortfall_count"] = result.delivery_shortfall_count()
        summary["mean_absolute_delivery_deviation_kg_m2"] = (
            result.mean_absolute_delivery_deviation_kg_m2()
        )
    return summary


def _mode_divergence(results: dict) -> dict:
    """Did the three modes actually commit different plans?

    A planning objective that pays for produce drives any lever whose marginal output outsells
    its cost to saturation *regardless of the contract*, and then every mode emits the same plan
    and `value_of_stochastic_in_loop` is zero by construction rather than by physics. Nothing
    else in the result would say so, so it is reported explicitly: a study whose modes agree has
    measured its own configuration, not its control question.
    """

    plans = {
        mode: [(round(s.temperature_c, 6), round(s.light_w_m2, 6), round(s.co2_ppm, 6))
               for s in result.weekly_setpoints]
        for mode, result in results.items()
    }
    pairs = {
        f"{a}__vs__{b}": plans[a] != plans[b]
        for a, b in (
            ("stochastic_mpc", "deterministic_mpc"),
            ("stochastic_mpc", "open_loop"),
            ("deterministic_mpc", "open_loop"),
            ("adaptive_mpc", "stochastic_mpc"),
            ("adaptive_mpc", "deterministic_mpc"),
        )
        if a in plans and b in plans
    }
    stochastic = plans.get("stochastic_mpc", [])
    saturated = sum(1 for _, light, _ in stochastic if light > 0.0)
    adaptive_differs = (
        "adaptive_mpc" in plans
        and "stochastic_mpc" in plans
        and plans["adaptive_mpc"] != plans["stochastic_mpc"]
    )
    return {
        "plans_differ": pairs,
        "all_modes_identical": bool(pairs) and not any(pairs.values()),
        "adaptive_vs_stochastic_mpc_differ": adaptive_differs,
        "committed_light_regimes_nonzero": saturated,
        "n_regimes": len(stochastic),
    }


def run_stochastic_mpc_study(
    project, params, *, data_root, project_id=None, projects_root=None
) -> dict:
    p = PlanningStudyParams.from_mapping(params)
    weather = _resolve_weather(project, data_root=data_root, forcing_source=p.forcing_source)
    all_days = aggregate_weather_to_periods(weather, period_days=1.0)
    needed = p.start_day_offset + p.horizon_days
    if len(all_days) < needed:
        raise ValueError(
            f"weather covers {len(all_days)} days; study needs {needed} "
            f"(start_day_offset {p.start_day_offset} + horizon {p.horizon_days})"
        )
    days = all_days[p.start_day_offset : needed]
    unit = _build_study_unit(project)
    t0 = weather.records[0].time_s + p.start_day_offset * 86400.0
    coeffs, _cs, _ce, _co = _calibrate_macro(unit, weather, days, p, t0, project=project)
    # measured concave response, or None to stay on the legacy linear production model
    yield_response = _measure_yield_response(
        unit, weather, days, p, t0, project=project,
        project_id=project_id, projects_root=projects_root, data_root=data_root,
        params_mapping=params,
    )
    n_weeks = p.horizon_days // p.regime_length_days

    def step_week(sim_state, setpoints: WeekSetpoints, week: int) -> StepOutcome:
        # advance the FULL simulator one week under the real weather, from the carried state
        week_start = t0 + week * p.regime_length_days * 86400.0
        week_stop = week_start + p.regime_length_days * 86400.0
        schedule = greenhouse_unit_weather_input_schedule(
            weather,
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
            stop_s=week_stop,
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

    def make_plan_remaining(mode: str, path=None):
        if mode not in ("stochastic_mpc", "deterministic_mpc", "adaptive_mpc"):
            raise ValueError(
                f"unknown replanning mode '{mode}'; expected one of stochastic_mpc, "
                "deterministic_mpc, adaptive_mpc"
            )
        committed: list[WeekSetpoints] = []
        # The conditioned path carries the Phase 3 weather process (built once from the full
        # calibration season so the same sigmas govern state advance and ensemble draw).
        process = _weather_process(p, days) if p.use_weather_process else None
        adaptive = mode == "adaptive_mpc"
        stochastic = mode != "deterministic_mpc"
        # per-arm configuration — what actually ran, surfaced by _mode_summary, never silent
        effective = {"conditioned": False, "adaptive_effective": "n/a"}

        def plan_remaining(week, initial_biomass, initial_degree_days) -> WeekSetpoints:
            remaining_days = days[week * p.regime_length_days :]
            n_remaining = len(remaining_days)
            disturbances = None
            if p.use_weather_process:
                # the conditioned ensemble: raw remaining days as the process base (the process's
                # own offset_hat + carried deviation provide the near-term centring, resolving the
                # _forecast_center double-count), recomputed state per replan. path=None falls
                # back to the incumbent sampler with conditioned=False — explicit, never silent.
                state = conditioned_state_at_week(process, days, p, week=week, path=path)
                scenarios, disturbances, conditioned = sample_conditioned_ensemble(
                    process, state, remaining_days, p, seed=p.seed + week, path=path
                )
                effective["conditioned"] = conditioned
            else:
                forecast_days = _forecast_center(remaining_days, path, week, p)
                scenarios = _sample_planning_scenarios(forecast_days, p, seed=p.seed + week)
            if not stochastic:
                scenarios = (_mean_scenario(scenarios),)
                # the mean-collapse cannot carry affine disturbances; _planning_inputs then
                # deactivates affine_rule (the branch-selection rule)
                disturbances = None
            if adaptive:
                # report what the adaptive mode actually used: "full" only when the affine LP,
                # the conditioned ensemble, AND a realized path (conditioning) are all active.
                if not p.affine_rule:
                    effective["adaptive_effective"] = "plain_lp"
                elif not p.use_weather_process or not effective["conditioned"]:
                    effective["adaptive_effective"] = "incumbent_ensemble"
                else:
                    effective["adaptive_effective"] = "full"
            remaining = _remaining_offtake(
                p.contracts,
                week=week,
                regime_length_days=p.regime_length_days,
                n_remaining=n_remaining,
            )
            inputs = _planning_inputs(
                p,
                coeffs,
                scenarios,
                n_days=n_remaining,
                contracts=remaining,
                cdd_required_per_contract={remaining[0].due_period: p.cdd_required},
                initial_biomass_kg_m2=initial_biomass,
                initial_degree_days=initial_degree_days,
                yield_response=yield_response,
                initial_light_mol=_banked_light_mol(
                    days, committed,
                    regime_length_days=p.regime_length_days,
                    light_w_to_mol_m2_day=p.light_w_to_mol_m2_day,
                ),
                replan_day=week * p.regime_length_days,
                # the branch-selection rule: affine + disturbances apply ONLY on adaptive_mpc;
                # the other modes use the conditioned ensemble (when configured) but never affine.
                affine_rule=p.affine_rule if adaptive else False,
                scenario_disturbances=disturbances if adaptive else None,
            )
            plan = solve_stochastic_plan(inputs)
            setpoints = WeekSetpoints(
                temperature_c=plan.temperature_c[0] if plan.temperature_c else p.min_temperature_c,
                light_w_m2=plan.light_w_m2[0] if plan.light_w_m2 else 0.0,
                co2_ppm=plan.co2_ppm[0] if plan.co2_ppm else 0.0,
            )
            committed.append(setpoints)
            return setpoints

        # record the per-arm configuration so callers can report whether the process was active
        # and what the adaptive mode actually used (never silently assumed).
        plan_remaining.effective = effective
        return plan_remaining

    def plan_open_loop():
        scenarios = _sample_planning_scenarios(days, p, seed=p.seed)
        inputs = _planning_inputs(
            p,
            coeffs,
            scenarios,
            n_days=p.horizon_days,
            contracts=p.contracts,
            cdd_required_per_contract={c.due_period: p.cdd_required for c in p.contracts},
        )
        plan = solve_stochastic_plan(inputs)
        return tuple(
            WeekSetpoints(plan.temperature_c[i], plan.light_w_m2[i], plan.co2_ppm[i])
            for i in range(n_weeks)
        )

    economics = dict(
        contracts=p.contracts,
        settlement=p.settlement,
        spot_price_per_kg=p.spot_price_per_kg,
        gas_price_per_kwh=p.gas_price_mean,  # realized gas price = the true mean
        electricity_price_per_kwh=p.electricity_price_per_kwh,
        light_kwh_per_w=p.light_kwh_per_w,
        co2_price_per_kg=p.co2_price_per_kg,
        co2_kg_per_ppm=p.co2_kg_per_ppm,
        week_days=float(p.regime_length_days),
    )

    modes = {}
    raw = {}
    for mode in MODES:
        plan_builder = make_plan_remaining(
            "stochastic_mpc" if mode == "open_loop" else mode
        )
        r = run_closed_loop(
            mode=mode,
            n_weeks=n_weeks,
            initial_state=_initial_crop_state(),
            plan_open_loop=plan_open_loop,
            plan_remaining=plan_builder,
            step_week=step_week,
            **economics,
        )
        raw[mode] = r
        modes[mode] = _mode_summary(r)
        # surface what actually ran (conditioned / adaptive_effective) per arm — never silent,
        # so a path=None arm cannot be misreported as fully adaptive.
        if hasattr(plan_builder, "effective"):
            modes[mode]["plan_configuration"] = dict(plan_builder.effective)

    vof = modes["stochastic_mpc"]["realized_margin"] - modes["open_loop"]["realized_margin"]
    vos = (
        modes["stochastic_mpc"]["realized_margin"]
        - modes["deterministic_mpc"]["realized_margin"]
    )
    result = {
        "single_physics_path": {
            "modes": modes,
            "value_of_feedback": vof,
            "value_of_stochastic_in_loop": vos,
            "mode_divergence": _mode_divergence(raw),
        },
        "coefficients": {"biomass_kg_per_light_mol": coeffs.biomass_kg_per_light_mol},
    }
    if p.n_realized_paths > 1:
        result["monte_carlo"] = _mpc_monte_carlo(
            p, coeffs, days, n_weeks, plan_open_loop, make_plan_remaining, yield_response
        )
    if p.evaluation_forcing_source:
        result["cross_season"] = _run_cross_season(
            p, project, coeffs, days, n_weeks, plan_open_loop, make_plan_remaining, data_root
        )
    if p.n_physics_paths > 0:
        if project_id is None or projects_root is None:
            raise ValueError(
                "n_physics_paths > 0 requires project_id and projects_root (the parallel "
                "workers rebuild the project in their own process)"
            )
        from greenflux.studies.mpc_physics_sweep import run_physics_sweep

        physics = run_physics_sweep(
            project_id=project_id,
            projects_root=projects_root,
            data_root=data_root,
            params_mapping=params,
            coefficients=coeffs,
            yield_response=yield_response,
            n_physics_paths=p.n_physics_paths,
            n_realized_paths=p.n_realized_paths,
            seed=p.seed + 10_000,  # same "truth" draw the macro sweep uses -> paths are paired
        )
        result["physics_monte_carlo"] = physics
        if "monte_carlo" in result:
            macro = result["monte_carlo"]["per_mode_mean"]
            result["surrogate_bias"] = {
                mode: macro[mode] - physics["per_mode_mean"][mode] for mode in macro
            }
    return result


def _mpc_monte_carlo(
    p, coeffs, days, n_weeks, plan_open_loop, make_plan_remaining, yield_response=None
) -> dict:
    """Macro-plant Monte Carlo over realized paths sampled from the planner's own model."""

    tsig, ssig = estimate_weather_variability(days)
    realized_paths = sample_scenarios(
        days,
        n_scenarios=p.n_realized_paths,
        seed=p.seed + 10_000,  # a distinct "truth" seed, independent of the planner's belief
        temperature_season_sigma_c=p.temperature_season_sigma_c,
        temperature_ar1_rho=p.temperature_ar1_rho,
        temperature_daily_sigma_c=tsig,
        solar_relative_sigma=ssig,
        solar_season_sigma=p.solar_season_sigma,
        gas_price_mean=p.gas_price_mean,
        gas_price_sigma_log=p.gas_price_sigma_log,
    )

    def make_step_week(path):
        outdoor = path.period_outdoor_temperature_c
        solar = path.period_solar_light_sum_mol_m2_day
        # the macro plant must follow the SAME production model as the planner, or this sweep
        # measures a model mismatch instead of the value of information it is meant to measure
        banked = {"light_mol": 0.0, "yield_kg_m2": 0.0}

        def step_week(state, setpoints: WeekSetpoints, week: int) -> StepOutcome:
            lo = week * p.regime_length_days
            hi = lo + p.regime_length_days
            if week == 0:
                # monte_carlo_modes builds ONE step_week per path and reuses it for all three
                # modes, so this cumulative state must reset when a season restarts; carrying it
                # across modes starves every mode after the first
                banked["light_mol"] = 0.0
                banked["yield_kg_m2"] = 0.0
            biomass, gas, dd = macro_week_outcome(
                temperature_c=setpoints.temperature_c,
                light_w_m2=setpoints.light_w_m2,
                co2_ppm=setpoints.co2_ppm,
                outdoor_temperature_c=outdoor[lo:hi],
                solar_dli=solar[lo:hi],
                coefficients=coeffs,
                base_temperature_c=p.base_temperature_c,
                light_w_to_mol_m2_day=p.light_w_to_mol_m2_day,
            )
            if yield_response is not None:
                banked["light_mol"] += sum(solar[lo:hi]) + (
                    p.light_w_to_mol_m2_day * setpoints.light_w_m2 * p.regime_length_days
                )
                biomass = macro_yield_gain_from_response(
                    response=yield_response,
                    day=hi,
                    cumulative_light_mol=banked["light_mol"],
                    banked_yield_kg_m2=banked["yield_kg_m2"],
                )
                banked["yield_kg_m2"] += biomass
            return StepOutcome(
                new_state=None, biomass_gain_kg_m2=biomass, gas_kwh_m2=gas, degree_days=dd
            )

        return step_week

    def economics_for_path(path):
        return dict(
            contracts=p.contracts,
            settlement=p.settlement,
            spot_price_per_kg=p.spot_price_per_kg,
            gas_price_per_kwh=path.gas_price_per_kwh,  # this path's realized gas price
            electricity_price_per_kwh=p.electricity_price_per_kwh,
            light_kwh_per_w=p.light_kwh_per_w,
            co2_price_per_kg=p.co2_price_per_kg,
            co2_kg_per_ppm=p.co2_kg_per_ppm,
            week_days=float(p.regime_length_days),
        )

    mc: MonteCarloResult = monte_carlo_modes(
        realized_paths=realized_paths,
        make_step_week=make_step_week,
        make_plan_remaining=make_plan_remaining,
        plan_open_loop=plan_open_loop,
        economics_for_path=economics_for_path,
        n_weeks=n_weeks,
        initial_state=None,
    )
    return {
        "n_paths": mc.n_paths,
        "per_mode_mean": mc.per_mode_mean,
        "per_mode_std": mc.per_mode_std,
        "per_mode_worst": mc.per_mode_worst,
        "value_of_feedback_mean": mc.value_of_feedback_mean,
        "value_of_feedback_se": mc.value_of_feedback_se,
        "value_of_stochastic_in_loop_mean": mc.value_of_stochastic_in_loop_mean,
        "value_of_stochastic_in_loop_se": mc.value_of_stochastic_in_loop_se,
        "stochastic_win_rate": mc.stochastic_win_rate,
        "per_mode_economics": mc.per_mode_economics,
        "per_mode_reliability": mc.per_mode_reliability,
    }


def _run_cross_season(
    p, project, coeffs, days, n_weeks, plan_open_loop, make_plan_remaining, data_root
) -> dict:
    """Execute the three modes on an UNSEEN season while the planner keeps its own belief.

    Calibration and the planner's scenarios come from the calibration season (``days``); only the
    plant is driven by ``evaluation_forcing_source``. This is the out-of-sample seasonal test:
    plan on year A, execute on year B.
    """

    eval_weather = _resolve_forcing_source(
        p.evaluation_forcing_source, data_root=Path(data_root)
    )
    if eval_weather is None:
        raise ValueError(f"could not resolve evaluation weather '{p.evaluation_forcing_source}'")
    eval_days = aggregate_weather_to_periods(eval_weather, period_days=1.0)
    needed = p.evaluation_start_day_offset + p.horizon_days
    if len(eval_days) < needed:
        raise ValueError(
            f"evaluation weather covers {len(eval_days)} days; study needs {needed}"
        )
    eval_t0 = eval_weather.records[0].time_s + p.evaluation_start_day_offset * 86400.0
    unit = _build_study_unit(project)

    def step_week(sim_state, setpoints: WeekSetpoints, week: int) -> StepOutcome:
        week_start = eval_t0 + week * p.regime_length_days * 86400.0
        schedule = greenhouse_unit_weather_input_schedule(
            eval_weather,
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

    economics = dict(
        contracts=p.contracts,
        settlement=p.settlement,
        spot_price_per_kg=p.spot_price_per_kg,
        gas_price_per_kwh=p.gas_price_mean,
        electricity_price_per_kwh=p.electricity_price_per_kwh,
        light_kwh_per_w=p.light_kwh_per_w,
        co2_price_per_kg=p.co2_price_per_kg,
        co2_kg_per_ppm=p.co2_kg_per_ppm,
        week_days=float(p.regime_length_days),
    )
    modes = {}
    for mode in MODES:
        plan_builder = make_plan_remaining(
            "stochastic_mpc" if mode == "open_loop" else mode
        )
        r = run_closed_loop(
            mode=mode,
            n_weeks=n_weeks,
            initial_state=_initial_crop_state(),
            plan_open_loop=plan_open_loop,
            plan_remaining=plan_builder,
            step_week=step_week,
            **economics,
        )
        modes[mode] = _mode_summary(r)
        if hasattr(plan_builder, "effective"):
            modes[mode]["plan_configuration"] = dict(plan_builder.effective)
    return {
        "evaluation_forcing_source": p.evaluation_forcing_source,
        "modes": modes,
        "value_of_feedback": modes["stochastic_mpc"]["realized_margin"]
        - modes["open_loop"]["realized_margin"],
        "value_of_stochastic_in_loop": modes["stochastic_mpc"]["realized_margin"]
        - modes["deterministic_mpc"]["realized_margin"],
    }


# --- anomaly runner (ported from the anomaly-detection example) ---

def _anomaly_forward(unit, schedule, rated, setpoint_c, dt_s, start_s, stop_s):
    actuator = HeatingActuator(
        rated_capacity_w_m2=rated,
        efficiency=0.9,
        controller=PIControllerParameters(
            proportional_gain=150.0, integral_gain=0.25, output_max=rated
        ),
    )
    state0 = GreenhouseUnitState(
        air_temperature_k=celsius_to_kelvin(18.0),
        vapour_pressure_pa=1200.0,
        co2_mg_m3=700.0,
        crop=StagedTomatoCropModel().initial_state(),
    )
    return simulate_forward(
        unit,
        input_schedule=schedule,
        setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(setpoint_c)),
        heating_actuator=actuator,
        initial_state=state0,
        start_s=start_s,
        stop_s=stop_s,
        dt_s=dt_s,
        solver="ivp",
    )


def _apply_sensor_drift(records, drift: SensorDrift, window_start_s):
    out = []
    for r in records:
        offset = drift.offset_at(time_s=r.time_s - window_start_s)
        new_state = replace(r.state, **{drift.channel: getattr(r.state, drift.channel) + offset})
        out.append(
            ForwardRecord(time_s=r.time_s, state=new_state, actuator=r.actuator, inputs=r.inputs)
        )
    return tuple(out)


def _daytime_vent_schedule(base_schedule, day_opening):
    def schedule(time_s, state):
        base = base_schedule(time_s, state)
        tod = time_s % 86400.0
        return replace(base, roof_opening=day_opening if 8 * 3600 <= tod < 18 * 3600 else 0.0)

    return schedule


def run_anomaly_study(project, params, *, data_root) -> dict:
    p = AnomalyStudyParams.from_mapping(params)
    
    unit = _build_study_unit(project)
    t0 = weather.records[0].time_s
    start_s = t0 + p.window_start_day * 86400.0
    stop_s = start_s + p.window_days * 86400.0
    base_schedule = greenhouse_unit_weather_input_schedule(
        weather,
        controls=GreenhouseUnitWeatherControls(),
        project=project,
        calibration_profile=_study_calibration_profile(project),
    )
    expected = _anomaly_forward(
        unit, base_schedule, p.rated_heat_w_m2, p.setpoint_c, p.dt_s, start_s, stop_s
    ).records

    scenarios = [("none", expected)]
    for fault in p.faults:
        if fault.type == "sensor_drift":
            drift = SensorDrift(
                channel=fault.fields["channel"],
                rate_per_hour=float(fault.fields["rate_per_hour"]),
                start_hour=float(fault.fields.get("start_hour", 0.0)),
            )
            scenarios.append(("sensor_drift", _apply_sensor_drift(expected, drift, start_s)))
        elif fault.type == "equipment_degradation":
            rated = p.rated_heat_w_m2 * float(fault.fields["capacity_fraction"])
            observed = _anomaly_forward(
                unit, base_schedule, rated, p.setpoint_c, p.dt_s, start_s, stop_s
            ).records
            scenarios.append(("equipment_degradation", observed))
        elif fault.type == "ventilation_overexchange":
            sched = _daytime_vent_schedule(base_schedule, float(fault.fields["day_opening"]))
            observed = _anomaly_forward(
                unit, sched, p.rated_heat_w_m2, p.setpoint_c, p.dt_s, start_s, stop_s
            ).records
            scenarios.append(("ventilation_overexchange", observed))

    results = []
    for injected, observed in scenarios:
        bundle = build_residuals(expected=expected, observed=observed)
        diag = classify_anomaly(bundle)
        dominant = max(bundle.residual, key=lambda ch: bundle.channel_drift_magnitude(ch))
        alarm = cusum_first_alarm(
            bundle.residual[dominant], slack=p.cusum_slack, threshold=p.cusum_threshold
        )
        latency_h = None if alarm is None else bundle.times_s[alarm] / 3600.0 - start_s / 3600.0
        results.append(
            {
                "injected": injected,
                "classified": diag.anomaly_type,
                "subject": diag.subject,
                "correct": diag.anomaly_type == injected,
                "detected": (alarm is not None) if injected != "none" else (alarm is None),
                "latency_hours": latency_h,
                "dominant_channel": dominant,
                "observed_saturation": bundle.observed_saturation,
                "expected_saturation": bundle.expected_saturation,
            }
        )
    return {
        "scenarios": results,
        "correct": sum(1 for r in results if r["correct"]),
        "total": len(results),
    }
