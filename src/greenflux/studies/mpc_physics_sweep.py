"""Parallel full-physics Monte Carlo over realized weather paths for the stochastic_mpc study.

The macro sweep (`analysis/receding_horizon.monte_carlo_modes`) is cheap but executes the linear
surrogate as the plant. This module runs the same `MODES` over realized paths with the FULL
simulator, one path per process, so the expectation is measured with plant-model mismatch present.
"""

from __future__ import annotations

import math
import statistics

# re-exported, NOT redefined: this module used to carry its own copy of the tuple, which is the
# same desync hazard that let the physics sweep run 3 modes while the macro sweep ran 4.
# `receding_horizon` is stdlib-light, so the worker's deferred-import discipline is unaffected.
from greenflux.analysis.receding_horizon import MODES


def aggregate_physics_results(per_path: dict) -> dict:
    """Aggregate per-path realized outcomes into means, tails and PAIRED standard errors.

    Modes are compared on the *same* paths (common random numbers), so the differences are paired
    — which is what makes a modest number of expensive physics paths informative.

    Each ``per_path[i][mode]`` is either a bare margin (the legacy single-number payload) or the
    flattened season record of :func:`_picklable_outcome`; the richer payload additionally yields
    the cost decomposition and the delivery-reliability view.
    """

    if not per_path:
        raise ValueError("per_path must be non-empty")
    order = sorted(per_path)
    # aggregate only the modes actually present in the payload, so the legacy 3-mode fixtures and
    # the 4-mode physics runs both work. `_run_one_path` always runs all of MODES, so a shipped
    # sweep is always 4-mode; the tolerance (plus the `skipped_modes` passthrough below) is what
    # keeps a future partial payload a NAMED omission rather than a KeyError at the end of an
    # hour-long parallel sweep.
    first = per_path[order[0]]
    present = [m for m in MODES if m in first]
    outcomes = {mode: [per_path[i][mode] for i in order] for mode in present}
    margins = {
        mode: [v if isinstance(v, (int, float)) else v["realized_margin"] for v in values]
        for mode, values in outcomes.items()
    }

    def _mean(xs):
        return sum(xs) / len(xs)

    def _se(xs):
        return statistics.pstdev(xs) / math.sqrt(len(xs)) if len(xs) > 1 else 0.0

    feedback = [
        s - o
        for s, o in zip(margins["stochastic_mpc"], margins["open_loop"])
    ]
    stochastic = [
        s - d
        for s, d in zip(margins["stochastic_mpc"], margins["deterministic_mpc"])
    ]
    wins = sum(1 for x in stochastic if x >= 0.0)
    aggregated = {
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
    configurations = _plan_configurations(outcomes)
    if configurations:
        aggregated["per_mode_plan_configuration"] = configurations
    skipped = first.get("skipped_modes") if isinstance(first, dict) else None
    if skipped:
        aggregated["skipped_modes"] = dict(skipped)
    economics = {m: _mean_economics(v) for m, v in outcomes.items()}
    reliability = {m: _reliability(v) for m, v in outcomes.items()}
    if any(economics.values()):
        aggregated["per_mode_economics"] = economics
    if any(reliability.values()):
        aggregated["per_mode_reliability"] = reliability
        aggregated["shortfall_probability_gain"] = (
            reliability["deterministic_mpc"]["delivery_shortfall_probability"]
            - reliability["stochastic_mpc"]["delivery_shortfall_probability"]
        )
    return aggregated


_COST_KEYS = ("revenue", "penalty", "gas_cost", "electricity_cost", "co2_cost")


def _plan_configurations(outcomes: dict) -> dict:
    """Per-mode planner configuration, asserted identical across the paired paths.

    Modes are compared on the same paths, so a mode configured differently on different paths
    would make the paired difference measure configuration as much as weather. That is a defect,
    not a caveat, so it raises rather than being averaged away.
    """

    out = {}
    for mode, values in outcomes.items():
        records = [
            v["plan_configuration"]
            for v in values
            if isinstance(v, dict) and v.get("plan_configuration")
        ]
        if not records:
            continue
        statics = [{k: v for k, v in r.items() if k != "replans"} for r in records]
        if any(s != statics[0] for s in statics[1:]):
            raise ValueError(
                f"mode '{mode}' was planned with different configurations across physics paths: "
                f"{statics[0]} vs {next(s for s in statics[1:] if s != statics[0])}"
            )
        out[mode] = dict(statics[0])
        # the per-replan diagnostics (including the disturbance spread the affine rule was fitted
        # against) are path-specific; the first path's are carried as the representative record
        out[mode]["replans_first_path"] = records[0].get("replans", [])
    return out


def _mean_economics(values) -> dict:
    records = [v for v in values if isinstance(v, dict) and v.get("revenue") is not None]
    if not records:
        return {}
    out = {key: sum(r[key] for r in records) / len(records) for key in _COST_KEYS}
    out["resource_cost"] = out["gas_cost"] + out["electricity_cost"] + out["co2_cost"]
    return out


def _reliability(values) -> dict:
    """The constraint-satisfaction view: how often a delivery date is missed, and by how much."""

    seasons = [v for v in values if isinstance(v, dict) and v.get("deliveries")]
    if not seasons:
        return {}
    events = [d for s in seasons for d in s["deliveries"]]
    return {
        "n_delivery_events": len(events),
        "delivery_shortfall_probability": sum(
            1 for d in events if d["shortfall_kg_m2"] > 0.0
        )
        / len(events),
        "season_shortfall_probability": sum(
            1 for s in seasons if any(d["shortfall_kg_m2"] > 0.0 for d in s["deliveries"])
        )
        / len(seasons),
        "mean_absolute_delivery_deviation_kg_m2": sum(
            abs(d["realized"] - d["target"]) for d in events
        )
        / len(events),
        "mean_shortfall_kg_m2": sum(d["shortfall_kg_m2"] for d in events) / len(events),
    }


def _run_one_path(payload):
    """Worker: run the applicable `MODES` on ONE realized path with the full-physics plant.

    Module-level (picklable) and self-contained: it rebuilds the project, unit and weather in the
    child process, regenerates its assigned path deterministically, and returns realized margins.
    """

    (project_id, projects_root, data_root, params_mapping, coeffs, yield_response,
     path_index, n_paths, seed) = payload

    # imported here so the parent does not pay for them at module import time
    from greenflux.analysis.receding_horizon import (
        StepOutcome,
        WeekSetpoints,
        raising_plan_remaining,
        run_closed_loop,
    )
    from greenflux.analysis.scenarios import (
        aggregate_weather_to_periods,
        estimate_weather_variability,
        sample_scenarios,
    )
    from greenflux.analysis.stochastic_planning import solve_stochastic_plan
    from greenflux.analysis.weather_paths import perturb_weather_to_path
    from greenflux.constants import celsius_to_kelvin
    from greenflux.control.heating_actuator import HeatingActuator
    from greenflux.control.heating_setpoint import ConstantSetpoint
    from greenflux.control.pi_controller import PIControllerParameters
    from greenflux.projects.builder import (
        GreenhouseUnitWeatherControls,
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
        _resolve_weather,
        _sample_planning_scenarios,
        _build_study_unit,
        _study_calibration_profile,
        make_mode_plan_remaining,
    )

    p = PlanningStudyParams.from_mapping(params_mapping)
    project = _resolve_project(project_id, projects_root=projects_root)
    weather = _resolve_weather(project, data_root=data_root, forcing_source=p.forcing_source)
    days = aggregate_weather_to_periods(weather, period_days=1.0)[: p.horizon_days]
    unit = _build_study_unit(project)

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

    # the planner never sees the realized weather it will be scored on: it re-plans from its own
    # belief (`days`) plus the banked state, with `forecast_path` supplying only the conditioning
    # / forecast centre. The builder is the shared one, so this worker and the sequential runner
    # cannot drift apart.
    def make_plan_remaining(mode, forecast_path=None):
        return make_mode_plan_remaining(
            p, coeffs, days, mode=mode, path=forecast_path, yield_response=yield_response
        )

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
        contracts=p.contracts,
        settlement=p.settlement,
        spot_price_per_kg=p.spot_price_per_kg,
        gas_price_per_kwh=path.gas_price_per_kwh,
        electricity_price_per_kwh=p.electricity_price_per_kwh,
        light_kwh_per_w=p.light_kwh_per_w,
        co2_price_per_kg=p.co2_price_per_kg,
        co2_kg_per_ppm=p.co2_kg_per_ppm,
        week_days=float(p.regime_length_days),
    )
    # EVERY mode in MODES runs, unconditionally. With both options off the adaptive arm is
    # byte-identical to stochastic_mpc and skipping it would save ~33% of this worker, but the
    # macro sweep (`analysis.receding_horizon.monte_carlo_modes`) has no way to skip in step:
    # `analysis` must not read study toggles, so the two mode sets would diverge and every
    # per-mode dict downstream (`surrogate_bias`, economics, reliability) would be keyed 4-vs-3.
    # A compute saving is not worth a shape asymmetry between paired sweeps. The degenerate
    # comparison is handled where it belongs — in the REPORT (`_adaptive_divergence`), which
    # says "cannot be True" instead of "False".
    outcomes = {}
    for mode in MODES:
        if mode == "open_loop":
            plan_remaining, configuration = raising_plan_remaining(mode), None
        else:
            plan_remaining, configuration = make_plan_remaining(mode, path)
        outcomes[mode] = _picklable_outcome(
            run_closed_loop(
                mode=mode,
                n_weeks=n_weeks,
                initial_state=_initial_crop_state(),
                plan_open_loop=plan_open_loop,
                plan_remaining=plan_remaining,
                step_week=step_week,
                **economics,
            ),
            configuration=configuration,
        )
    return path_index, outcomes


def _picklable_outcome(result, *, configuration=None) -> dict:
    """Flatten one executed season into plain data to cross the process boundary.

    ``configuration`` is the arm's ``PlanConfiguration``; its mapping travels with the season so
    the aggregator (and therefore the study JSON) can say whether the adaptive arm was actually
    conditioned and actually affine, rather than leaving the reader to guess.

    KNOWN LIMITATION, recorded rather than worked around: ``result.weekly_setpoints`` is NOT
    carried. The committed plans therefore do not cross the process-pool boundary, so a
    physics-side ``mode_divergence`` — "did adaptive_mpc commit a different plan from
    stochastic_mpc?" — cannot be computed from this payload, and ROADMAP criterion 2 is a
    SURROGATE-ONLY claim. ``plan_configuration.replans`` does cross, so per-replan diagnostics
    (including ``solve_status`` and the disturbance spread the rule was fitted against) are
    available; the setpoints are not. Adding them would change every consumer's payload size and
    the study JSON's shape, which is not a Phase 5 change.
    """

    payload = {
        "realized_margin": result.realized_margin,
        "realized_biomass_kg_m2": result.realized_biomass_kg_m2,
        "revenue": None if result.economics is None else result.economics.revenue,
        "penalty": None if result.economics is None else result.economics.penalty,
        "gas_cost": None if result.economics is None else result.economics.gas_cost,
        "electricity_cost": None if result.economics is None else result.economics.light_cost,
        "co2_cost": None if result.economics is None else result.economics.co2_cost,
        "deliveries": [
            {
                "due_day": d.due_period,
                "target": d.cumulative_target_kg_m2,
                "realized": d.cumulative_yield_kg_m2,
                "shortfall_kg_m2": d.shortfall_kg_m2,
            }
            for d in result.per_delivery
        ],
    }
    if configuration is not None:
        payload["plan_configuration"] = configuration.to_mapping()
    return payload


def run_physics_sweep(
    *,
    project_id,
    projects_root,
    data_root,
    params_mapping,
    coefficients,
    yield_response,
    n_physics_paths,
    n_realized_paths,
    seed,
    max_workers=None,
    return_per_path: bool = False,
) -> dict | tuple[dict, dict]:
    """Run ``n_physics_paths`` full-physics paths in parallel and aggregate them.

    With ``return_per_path=True`` the un-aggregated rows are returned alongside the aggregate as
    ``(aggregate, per_path)``, where ``per_path[path_index][mode]`` is one
    :func:`_picklable_outcome` season record. The default return is the aggregate dict alone and
    is unchanged.

    The rows are needed because :func:`aggregate_physics_results` computes no ``adaptive_mpc``
    paired difference — it pairs ``stochastic_mpc`` against ``open_loop`` and
    ``deterministic_mpc`` only — so the physics half of the R6 measurement is not reachable
    through the aggregate. Pairing is by ``path_index``: every mode ran on the same realized path
    (common random numbers), which is what makes a modest number of expensive paths informative.
    See :func:`_picklable_outcome` for what a row does NOT carry.
    """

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
            yield_response,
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
    aggregated = aggregate_physics_results(per_path)
    if return_per_path:
        return aggregated, per_path
    return aggregated
