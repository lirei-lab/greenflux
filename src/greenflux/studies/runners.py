"""Study runners: resolve a project + weather, then run the typed analysis."""

from __future__ import annotations

import statistics
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import numpy as np

from greenflux.analysis.rank_statistics import spearman_rank_correlation
from greenflux.analysis.anomaly.classify import classify_anomaly
from greenflux.analysis.anomaly.detectors import cusum_first_alarm
from greenflux.analysis.anomaly.faults import SensorDrift
from greenflux.analysis.anomaly.residuals import build_residuals
from greenflux.analysis.planning_surrogate import (
    MacroCoefficients,
    MacroObservation,
    fit_macro_coefficients,
)
from greenflux.analysis.scenarios import (
    PeriodWeather,
    PlanningScenario,
    aggregate_weather_to_periods,
    blend_forecast_center,
    estimate_weather_variability,
    sample_scenarios,
)
from greenflux.analysis.macro_plant import (
    macro_week_outcome,
    macro_yield_gain_from_response,
)
from greenflux.analysis.yield_response import DailyYieldResponse
from greenflux.analysis.receding_horizon import (
    MODES,
    MonteCarloResult,
    StepOutcome,
    WeekSetpoints,
    monte_carlo_modes,
    raising_plan_remaining,
    run_closed_loop,
)
from greenflux.analysis.stochastic_planning import (
    PlanningInputs,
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
    _initial_crop_state,
    _mean_air_temperature_c,
    _planning_forward,
    _measure_yield_response,
    _planning_inputs,
    _resolve_project,
    _resolve_weather,
    _sample_planning_scenarios,
    _build_study_unit,
    _study_calibration_profile,
    make_mode_plan_remaining,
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


def _adaptive_pair_is_structural(adaptive_configuration) -> bool:
    """True when ``adaptive_mpc`` is byte-identical to ``stochastic_mpc`` BY CONSTRUCTION.

    The single predicate behind both the ``plans_differ`` entry and
    :func:`_adaptive_divergence`. They used to disagree: the dedicated key correctly reported
    ``null`` while its sibling in the same object still reported the structurally-impossible
    ``false`` from an unconditional pairwise sweep.
    """

    return adaptive_configuration is not None and not adaptive_configuration.get("affine_active")


def _adaptive_divergence(plans: dict, adaptive_configuration) -> tuple:
    """(differ, reason) for the adaptive-vs-stochastic pair — never a boolean that cannot be True.

    ``adaptive_mpc`` differs from ``stochastic_mpc`` by exactly one thing: the affine rule. Both
    arms share the sampler (``use_weather_process`` selects the conditioned ensemble for both),
    so when the affine rule is not active the two LPs are byte-identical inputs and a ``False``
    here is a property of the configuration, not a measurement. Reporting that ``False`` under
    the same key the Phase 4 gate reports ``True`` for would be a reporting trap, so this returns
    ``None`` plus the reason instead.
    """

    if "adaptive_mpc" not in plans or "stochastic_mpc" not in plans:
        return None, "adaptive_mpc or stochastic_mpc was not run; there is nothing to compare"
    if _adaptive_pair_is_structural(adaptive_configuration):
        return None, (
            "the adaptive arm is byte-identical to stochastic_mpc by construction "
            f"(adaptive_state={adaptive_configuration.get('adaptive_state')!r}); the comparison "
            "cannot be True and is not reported as False"
        )
    if adaptive_configuration is None:
        reason = "compared (planner configuration not supplied by the caller)"
    else:
        reason = (
            "compared with the affine rule active "
            f"(adaptive_state={adaptive_configuration.get('adaptive_state')!r})"
        )
    return plans["adaptive_mpc"] != plans["stochastic_mpc"], reason


def _mode_divergence(results: dict, *, adaptive_configuration=None) -> dict:
    """Did the modes in :data:`MODES` actually commit different plans?

    A planning objective that pays for produce drives any lever whose marginal output outsells
    its cost to saturation *regardless of the contract*, and then every mode emits the same plan
    and `value_of_stochastic_in_loop` is zero by construction rather than by physics. Nothing
    else in the result would say so, so it is reported explicitly: a study whose modes agree has
    measured its own configuration, not its control question.

    ``adaptive_configuration`` is the adaptive arm's ``PlanConfiguration.to_mapping()``; supply
    it so a structurally impossible comparison is reported as ``null``, not as ``false``.
    """

    plans = {
        mode: [(round(s.temperature_c, 6), round(s.light_w_m2, 6), round(s.co2_ppm, 6))
               for s in result.weekly_setpoints]
        for mode, result in results.items()
    }
    # the adaptive/stochastic pair is omitted entirely when the affine rule is off: the two LPs
    # take byte-identical inputs, so a `false` there would be a property of the configuration.
    # Reporting it next to the `null` that _adaptive_divergence emits for the SAME comparison is
    # the reporting trap one key over, and `all_modes_identical` would reduce over it too.
    structural = _adaptive_pair_is_structural(adaptive_configuration)
    pairs = {
        f"{a}__vs__{b}": plans[a] != plans[b]
        for a, b in (
            ("stochastic_mpc", "deterministic_mpc"),
            ("stochastic_mpc", "open_loop"),
            ("deterministic_mpc", "open_loop"),
            ("adaptive_mpc", "stochastic_mpc"),
            ("adaptive_mpc", "deterministic_mpc"),
        )
        if a in plans
        and b in plans
        and not (structural and (a, b) == ("adaptive_mpc", "stochastic_mpc"))
    }
    stochastic = plans.get("stochastic_mpc", [])
    saturated = sum(1 for _, light, _ in stochastic if light > 0.0)
    adaptive_differs, adaptive_reason = _adaptive_divergence(plans, adaptive_configuration)
    return {
        "plans_differ": pairs,
        "all_modes_identical": bool(pairs) and not any(pairs.values()),
        "adaptive_vs_stochastic_mpc_differ": adaptive_differs,
        "adaptive_vs_stochastic_mpc_reason": adaptive_reason,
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
        """The shared builder, bound to this study's belief. Returns (callable, configuration)."""

        return make_mode_plan_remaining(
            p, coeffs, days, mode=mode, path=path, yield_response=yield_response
        )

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
    configurations = {}
    for mode in MODES:
        if mode == "open_loop":
            plan_builder, configuration = raising_plan_remaining(mode), None
        else:
            # this arm plans from the study's own belief with no realized path: the conditioned
            # process cannot advance, which the configuration records explicitly.
            plan_builder, configuration = make_plan_remaining(mode, None)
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
        # surface what actually ran per arm — never silent, so a path=None arm cannot be
        # misreported as fully adaptive, and a degenerate comparison is reported as null.
        if configuration is not None:
            configurations[mode] = configuration.to_mapping()
            modes[mode]["plan_configuration"] = configurations[mode]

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
            "mode_divergence": _mode_divergence(
                raw, adaptive_configuration=configurations.get("adaptive_mpc")
            ),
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

        physics, physics_per_path = run_physics_sweep(
            project_id=project_id,
            projects_root=projects_root,
            data_root=data_root,
            params_mapping=params,
            coefficients=coeffs,
            yield_response=yield_response,
            n_physics_paths=p.n_physics_paths,
            n_realized_paths=p.n_realized_paths,
            seed=p.seed + 10_000,  # same "truth" draw the macro sweep uses -> paths are paired
            return_per_path=True,
        )
        result["physics_monte_carlo"] = physics
        if "monte_carlo" in result:
            _attach_surrogate_bias(result, physics, physics_per_path=physics_per_path)
    return result


#: The mode whose cross-plant rank agreement gates ``surrogate_rank_fidelity``. ``open_loop``
#: commits one plan up front and never re-plans, so it runs the SAME schedule on every path: its
#: agreement between plants is the surrogate's own fidelity to the plant's weather response, with
#: no planner decision in it. Any re-planning mode mixes that fidelity with adaptivity.
SURROGATE_FIDELITY_CONTROL_MODE = "open_loop"

#: Control-mode rank correlation at or above which the surrogate is read as ordering paths the way
#: the plant does. 0.3 is a conventional weak-correlation boundary, and it was chosen AFTER seeing
#: the first cells this check was built for (+0.96, +0.93 and -0.06) -- nothing there turns on its
#: exact value, but a cell landing near it should not be adjudicated by a threshold picked in
#: hindsight.
SURROGATE_RANK_FIDELITY_FLOOR = 0.3


def _surrogate_rank_fidelity(
    macro_per_path: dict | None, physics_per_path: dict | None
) -> dict:
    """Per-mode rank agreement between the macro and physics sweeps over the paths both ran.

    Both sweeps draw the realized paths from the same ``seed + 10_000`` sample at
    ``n_realized_paths`` and index into it, so physics path ``i`` is macro path ``i``; the physics
    sweep covers a prefix of that draw. A mode skipped on a physics path is paired over the paths
    that did run it.

    This locates a disagreement about ORDERING. It does not say which of the two models is wrong.
    """

    if macro_per_path is None or physics_per_path is None:
        return {
            "available": False,
            "reason": (
                "per-path margins were not recorded for both sweeps, so the pairing that "
                "surrogate_bias averages away cannot be checked -- surrogate_bias alone does "
                "not establish that the surrogate and the plant agree"
            ),
        }

    per_mode = {}
    for mode, macro_margins in macro_per_path.items():
        xs: list[float] = []
        ys: list[float] = []
        for index in sorted(physics_per_path):
            if not 0 <= index < len(macro_margins):
                continue
            entry = physics_per_path[index].get(mode)
            margin = entry.get("realized_margin") if isinstance(entry, dict) else entry
            if margin is None:
                continue
            xs.append(float(macro_margins[index]))
            ys.append(float(margin))
        per_mode[mode] = {"spearman_rho": spearman_rank_correlation(xs, ys), "n_paired": len(xs)}

    rho = per_mode.get(SURROGATE_FIDELITY_CONTROL_MODE, {}).get("spearman_rho")
    return {
        "available": True,
        "control_mode": SURROGATE_FIDELITY_CONTROL_MODE,
        "control_spearman_rho": rho,
        "rank_fidelity_floor": SURROGATE_RANK_FIDELITY_FLOOR,
        # None, not False, when rho is undefined: fewer than three paired paths is no verdict
        "transfers": None if rho is None else rho >= SURROGATE_RANK_FIDELITY_FLOOR,
        "per_mode": per_mode,
    }


def _attach_surrogate_bias(
    result: dict, physics: dict, *, physics_per_path: dict | None = None
) -> None:
    """Macro-minus-physics mean margin, over the modes BOTH sweeps actually measured.

    Always attaches ``surrogate_rank_fidelity`` beside it. A per-mode mean discards the pairing,
    so the two plants can agree on every mean while disagreeing about which realized paths are
    the good ones -- ``surrogate_bias`` near zero is not evidence of agreement. On
    ``offtake_two_layer_agc`` it read 0.47 / 1.12 / -0.05 while the control-arm rank correlation
    was -0.06. The fidelity block is attached even when it cannot be computed, saying why, so no
    study reports the mean gap without the check that qualifies it.

    The two sweeps run the same :data:`MODES`, so a mode in one and not the other is a harness
    defect rather than a result. Taking the macro key set as gospel made it a ``KeyError`` raised
    AFTER the whole parallel physics sweep had completed, discarding every path. The pair is
    dropped from ``surrogate_bias`` and NAMED in ``surrogate_bias_skipped_modes`` instead: a
    stated omission beats a crash that throws the work away, and beats a silently shorter dict
    (which is all the bare intersection would give). ``physics['skipped_modes']`` supplies the
    sweep's own reason when it recorded one.
    """

    macro = result["monte_carlo"]["per_mode_mean"]
    measured = physics["per_mode_mean"]
    reasons = physics.get("skipped_modes") or {}
    result["surrogate_bias"] = {
        mode: macro[mode] - measured[mode] for mode in macro if mode in measured
    }
    omitted = {
        mode: reasons.get(mode, "absent from the physics sweep; no reason was recorded")
        for mode in macro
        if mode not in measured
    }
    if omitted:
        result["surrogate_bias_skipped_modes"] = omitted
    result["surrogate_rank_fidelity"] = _surrogate_rank_fidelity(
        result["monte_carlo"].get("per_path_margins"), physics_per_path
    )


def make_macro_step_week(
    *,
    path: PlanningScenario,
    p: PlanningStudyParams,
    coefficients: MacroCoefficients,
    yield_response: DailyYieldResponse | None = None,
) -> Callable[[object, WeekSetpoints, int], StepOutcome]:
    """Build the macro-surrogate ``step_week`` plant for ONE realized path.

    Extracted from :func:`_mpc_monte_carlo`, where it was a nested closure and therefore
    unimportable: every other consumer that wanted the macro plant had to re-implement it, and one
    inline copy already exists in ``examples/run_affine_parity_gate.py``. A third would be the
    drift hazard that made the Phase 4 gate prove a private copy of the planner instead of the
    shipped one.

    The plant must follow the SAME production model as the planner, or a sweep that executes it
    measures a model mismatch instead of the value of information it exists to measure.

    Returns ``step_week(state, setpoints, week) -> StepOutcome``, the callable
    :func:`greenflux.analysis.receding_horizon.run_closed_loop` expects. The returned callable
    carries cumulative light/yield state across weeks, so ONE instance is one season per mode —
    see the ``week == 0`` reset inside.
    """

    outdoor = path.period_outdoor_temperature_c
    solar = path.period_solar_light_sum_mol_m2_day
    banked = {"light_mol": 0.0, "yield_kg_m2": 0.0}

    def step_week(state, setpoints: WeekSetpoints, week: int) -> StepOutcome:
        lo = week * p.regime_length_days
        hi = lo + p.regime_length_days
        if week == 0:
            # monte_carlo_modes builds ONE step_week per path and reuses it for every mode in
            # MODES, so this cumulative state must reset when a season restarts; carrying it
            # across modes starves every mode after the first
            banked["light_mol"] = 0.0
            banked["yield_kg_m2"] = 0.0
        biomass, gas, dd = macro_week_outcome(
            temperature_c=setpoints.temperature_c,
            light_w_m2=setpoints.light_w_m2,
            co2_ppm=setpoints.co2_ppm,
            outdoor_temperature_c=outdoor[lo:hi],
            solar_dli=solar[lo:hi],
            coefficients=coefficients,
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
        return make_macro_step_week(
            path=path, p=p, coefficients=coeffs, yield_response=yield_response
        )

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
        # HOW each arm was planned (conditioned? affine actually active?) — without this a reader
        # of the aggregate cannot tell the adaptive arm from a duplicate of stochastic_mpc
        "per_mode_configuration": mc.per_mode_configuration,
        # per-path margins in realized-path order: what surrogate_rank_fidelity pairs against the
        # physics sweep, since the per-mode means above discard exactly that pairing
        "per_path_margins": mc.per_mode_margins,
    }


def _run_cross_season(
    p, project, coeffs, days, n_weeks, plan_open_loop, make_plan_remaining, data_root
) -> dict:
    """Execute every mode in :data:`MODES` on an UNSEEN season, planner belief unchanged.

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
        if mode == "open_loop":
            plan_builder, configuration = raising_plan_remaining(mode), None
        else:
            plan_builder, configuration = make_plan_remaining(mode, None)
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
        if configuration is not None:
            modes[mode]["plan_configuration"] = configuration.to_mapping()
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
    weather = _resolve_weather(project, data_root=data_root)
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
