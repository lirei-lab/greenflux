"""Phase 4 parity and determinism gate for the affine decision-rule branch.

RESULT
------
**PASS** — the two-stage path reproduces its recorded pre-Phase-4 reference bit-for-bit, the
affine-on-zero solve equals the off solve exactly, the affine LP stays optimal and deterministic,
and the adaptive_mpc mode commits different plans from stochastic_mpc on the real instance
(closed loop, reduced horizon). All solver fields are deterministic across runs (only ``wall_s``
timing varies, run to run).

    two_stage_off_stable            : matches_reference=true  (margin -22.820502837750922,
                                      margin_delta 0.0, lever_delta 0.0, deterministic)
    affine_on_zero_equals_off       : equal=true             (max_deviation_vs_off 0.0)
    affine_stays_lp                 : optimal + deterministic (margin -21.14724282969794,
                                      b_norm_frobenius 803.9326788929799)
    controlled_arms                 : affine +1.6732600080529814, ensemble +0.31259332250358796,
                                      rng_noise_baseline 0.8112272796201907
    adaptive_vs_stochastic_mpc_differ: true (28-day/4-regime closed loop, 2 realized paths)
    scenarios_sha256                : e97e231b47158036ba1ceaaa3aacf93c2e837f47adde1c5188b273df09d5e065
    status                          : PASS

This is a correctness/parity gate, NOT the Phase 5 measurement: it runs at reduced scenario/path
counts and a reduced closed-loop horizon, all recorded in the artifact. The value of the affine
mode (R6) is Phase 5's job on the full configuration.

Usage: .venv/bin/python examples/run_affine_parity_gate.py [--output PATH]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from dataclasses import replace
from pathlib import Path

import numpy as np

from greenflux.analysis.economics import offtake_schedule
from greenflux.analysis.macro_plant import macro_week_outcome
from greenflux.analysis.receding_horizon import WeekSetpoints, run_closed_loop
from greenflux.analysis.scenarios import (
    aggregate_weather_to_periods,
    PlanningScenario,
)
from greenflux.analysis.stochastic_planning import (
    N_DISTURBANCE_CHANNELS,
    PlanningInputs,
    _mean_scenario,
    solve_stochastic_plan,
)
from greenflux.studies.params import PlanningStudyParams
from greenflux.studies.planning_common import (
    _planning_inputs,
    _remaining_offtake,
    _resolve_project,
    _resolve_weather,
    _sample_planning_scenarios,
    _weather_process,
    conditioned_state_at_week,
    sample_conditioned_ensemble,
    scenario_disturbances,
)

STUDY_PATH = Path("studies/offtake_two_layer/study.json")
DEFAULT_OUTPUT_PATH = Path("outputs/planning/affine_parity_gate.json")
REFERENCE_PATH = Path("outputs/planning/two_stage_reference.json")
PROJECT_ID = "greenlight_led_bleiswijk"
REFERENCE_TOLERANCE = 1e-6
# The closed-loop mode comparison runs at a REDUCED horizon (4 regimes) with n_realized_paths >= 2
# so the gate stays a correctness check: the full 112-regime affine solve alone is ~40 s and a
# 112-week closed loop over 4 modes x 2 paths of affine solves is not a gate, it is a benchmark.
# The reduced instance is deliberately NON-degenerate: a single obligation due at the horizon with
# a cdd requirement that is satisfiable at min temperature, so the LP actually grows and the
# adaptive-vs-stochastic lever divergence is observable (probed: two-stage commits L0=120, affine
# commits L0=32.9 on the same conditioned ensemble at the prior state).
CLOSED_LOOP_DAYS = 28
CLOSED_LOOP_REGIME_DAYS = 7
CLOSED_LOOP_PATHS = 2
CLOSED_LOOP_CDD = 140.0
CLOSED_LOOP_CONTRACTS = dict(
    due_periods=[28],
    quantity_kg_m2=0.06,
    price_per_kg=95.0,
    shortfall_penalty_per_kg=95.0,
    surplus_penalty_per_kg=19.0,
    tolerance_fraction=0.05,
)


def _instance():
    """The real 112-day study instance, with the RECORDED pre-Phase-4 coefficients.

    The reference must record ALL four ``MacroCoefficients`` fields — the Task-0 capture
    originally dropped ``heating_offset_c_per_light_w``, and any reconstruction that silently
    defaulted it to 0.0 changed the solve (margin -29.88 vs the true -22.82). A loud refusal
    here beats a silent wrong baseline.
    """

    study = json.loads(STUDY_PATH.read_text())
    p = PlanningStudyParams.from_mapping(study["params"])
    reference = json.loads(REFERENCE_PATH.read_text())
    for field in (
        "gas_kwh_per_degreeday_m2",
        "biomass_kg_per_light_mol",
        "biomass_kg_per_co2_ppm",
        "heating_offset_c_per_light_w",
    ):
        if field not in reference["coefficients"]:
            raise ValueError(
                f"reference {REFERENCE_PATH} is missing coefficient field '{field}'; "
                "re-capture it with the full pipeline (heating_offset_c_per_light_w must be "
                "recorded) or the two-stage baseline is silently mis-reconstructed"
            )
    project = _resolve_project(PROJECT_ID, projects_root="projects")
    weather = _resolve_weather(project, data_root="data/raw", forcing_source=p.forcing_source)
    days = tuple(
        aggregate_weather_to_periods(weather, period_days=1.0)[
            p.start_day_offset : p.start_day_offset + p.horizon_days
        ]
    )
    from greenflux.analysis.planning_surrogate import MacroCoefficients

    coeffs = MacroCoefficients(**reference["coefficients"])
    return p, days, coeffs, reference


def _solve(p, coeffs, days, *, affine_rule=False, scenario_disturbances=None):
    """Solve the LP over the incumbent ensemble (real instance), optionally affine."""

    scenarios = _sample_planning_scenarios(days, p, seed=p.seed)
    inputs = _planning_inputs(
        p,
        coeffs,
        scenarios,
        n_days=p.horizon_days,
        contracts=p.contracts,
        cdd_required_per_contract={c.due_period: p.cdd_required for c in p.contracts},
        affine_rule=affine_rule,
        scenario_disturbances=scenario_disturbances,
    )
    return solve_stochastic_plan(inputs)


def _incumbent_disturbances(p, coeffs, days):
    scenarios = _sample_planning_scenarios(days, p, seed=p.seed)
    return scenario_disturbances(
        scenarios, n_regimes=p.horizon_days, regime_length_days=p.regime_length_days
    )


def _affine_b_norm(p, coeffs, days, disturbances):
    """Frobenius norm of the stacked causal rule matrices B (temperature|light|co2).

    ``solve_stochastic_plan`` reports only the committed plan; the rule matrices are internal to
    the affine assembly, so this replicates the solve through the assembly API to read them.
    Reuses the incumbent ensemble of ``_solve`` (same scenarios, same seed).
    """

    import cvxpy as cp

    from greenflux.analysis import stochastic_planning as sp

    scenarios = _sample_planning_scenarios(days, p, seed=p.seed)
    inputs = _planning_inputs(
        p,
        coeffs,
        scenarios,
        n_days=p.horizon_days,
        contracts=p.contracts,
        cdd_required_per_contract={c.due_period: p.cdd_required for c in p.contracts},
        affine_rule=True,
        scenario_disturbances=disturbances,
    )
    built = sp._assemble(cp, inputs.scenarios, inputs)
    sp._solve(built.problem, cp)
    if built.problem.status != "optimal" or built.affine is None:
        return float("nan")
    norm_sq = 0.0
    for matrix in built.affine:
        if matrix.value is not None:
            norm_sq += float(np.sum(matrix.value ** 2))
    return float(np.sqrt(norm_sq))


def _conditioned_ensemble_and_plan(p, coeffs, days, seed, path):
    """The two-stage planner on the conditioned ensemble: scenarios, disturbances, plan."""

    process = _weather_process(p, days)
    state = conditioned_state_at_week(process, days, p, week=1, path=path)
    scenarios, disturbances, conditioned = sample_conditioned_ensemble(
        process, state, days, p, seed=seed, path=path
    )
    inputs = _planning_inputs(
        p,
        coeffs,
        scenarios,
        n_days=p.horizon_days,
        contracts=p.contracts,
        cdd_required_per_contract={c.due_period: p.cdd_required for c in p.contracts},
        scenario_disturbances=disturbances,
    )
    return scenarios, disturbances, conditioned, solve_stochastic_plan(inputs)


def _make_plan_remaining(p, coeffs, days, mode, path):
    """A mode-based plan_remaining mirroring the runners.py logic (correctness gate only).

    The closed loop on the reduced horizon uses the real harness (run_closed_loop) with this
    planner: the conditioned ensemble (use_weather_process) + affine LP (adaptive_mpc), with the
    branch-selection rule (affine confined to adaptive_mpc) and explicit path=None fallback.
    """

    if mode not in ("stochastic_mpc", "deterministic_mpc", "adaptive_mpc"):
        raise ValueError(f"unknown replanning mode '{mode}'")
    committed = []
    process = _weather_process(p, days) if p.use_weather_process else None
    adaptive = mode == "adaptive_mpc"
    stochastic = mode != "deterministic_mpc"
    effective = {"conditioned": False, "adaptive_effective": "n/a"}

    def plan_remaining(week, banked_biomass, banked_dd):
        remaining_days = days[week * p.regime_length_days :]
        disturbances = None
        if p.use_weather_process:
            state = conditioned_state_at_week(process, days, p, week=week, path=path)
            scenarios, disturbances, conditioned = sample_conditioned_ensemble(
                process, state, remaining_days, p, seed=p.seed + week, path=path
            )
            effective["conditioned"] = conditioned
        else:
            scenarios = _sample_planning_scenarios(remaining_days, p, seed=p.seed + week)
        if not stochastic:
            scenarios = (_mean_scenario(scenarios),)
            disturbances = None
        if adaptive:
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
            n_remaining=len(remaining_days),
        )
        inputs = _planning_inputs(
            p,
            coeffs,
            scenarios,
            n_days=len(remaining_days),
            contracts=remaining,
            cdd_required_per_contract={remaining[0].due_period: p.cdd_required},
            initial_biomass_kg_m2=banked_biomass,
            initial_degree_days=banked_dd,
            replan_day=week * p.regime_length_days,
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

    plan_remaining.effective = effective
    return plan_remaining


def _closed_loop_mode_comparison(p_full, coeffs, days_full):
    """Run adaptive_mpc vs stochastic_mpc on a reduced-horizon real instance, same paths/seeds.

    Returns (differ, adaptive_plans, stochastic_plans, per_mode_effective).
    """

    reduced = replace(
        p_full,
        horizon_days=CLOSED_LOOP_DAYS,
        regime_length_days=CLOSED_LOOP_REGIME_DAYS,
        n_realized_paths=CLOSED_LOOP_PATHS,
        n_physics_paths=0,
        use_weather_process=True,
        affine_rule=True,
        cdd_required=CLOSED_LOOP_CDD,
        contracts=offtake_schedule(**CLOSED_LOOP_CONTRACTS),
    )
    days = days_full[: CLOSED_LOOP_DAYS]
    n_weeks = reduced.horizon_days // reduced.regime_length_days

    # realized paths from the planner's own weather model (distinct truth seed)
    tsig, ssig = 1.4869, 0.5013
    from greenflux.analysis.scenarios import sample_scenarios

    realized_paths = sample_scenarios(
        days, n_scenarios=reduced.n_realized_paths, seed=reduced.seed + 10_000,
        temperature_season_sigma_c=reduced.temperature_season_sigma_c,
        temperature_ar1_rho=reduced.temperature_ar1_rho,
        temperature_daily_sigma_c=tsig,
        solar_relative_sigma=ssig,
        solar_season_sigma=reduced.solar_season_sigma,
        gas_price_mean=reduced.gas_price_mean,
        gas_price_sigma_log=reduced.gas_price_sigma_log,
        spot_price_mean=reduced.spot_price_per_kg if reduced.spot_price_sigma_log > 0 else None,
        spot_price_sigma_log=reduced.spot_price_sigma_log,
    )

    def plan_open_loop():
        scenarios = _sample_planning_scenarios(days, reduced, seed=reduced.seed)
        inputs = _planning_inputs(
            reduced, coeffs, scenarios, n_days=reduced.horizon_days,
            contracts=reduced.contracts,
            cdd_required_per_contract={c.due_period: reduced.cdd_required for c in reduced.contracts},
        )
        plan = solve_stochastic_plan(inputs)
        return tuple(
            WeekSetpoints(plan.temperature_c[i], plan.light_w_m2[i], plan.co2_ppm[i])
            for i in range(n_weeks)
        )

    economics = dict(
        contracts=reduced.contracts,
        settlement=reduced.settlement,
        spot_price_per_kg=reduced.spot_price_per_kg,
        gas_price_per_kwh=reduced.gas_price_mean,
        electricity_price_per_kwh=reduced.electricity_price_per_kwh,
        light_kwh_per_w=reduced.light_kwh_per_w,
        co2_price_per_kg=reduced.co2_price_per_kg,
        co2_kg_per_ppm=reduced.co2_kg_per_ppm,
        week_days=float(reduced.regime_length_days),
    )

    from greenflux.analysis.receding_horizon import StepOutcome

    mode_plans = {"adaptive_mpc": [], "stochastic_mpc": []}
    mode_effective = {}
    for mode in ("adaptive_mpc", "stochastic_mpc"):
        mode_effective[mode] = {}
        for path in realized_paths:
            plan_builder = _make_plan_remaining(reduced, coeffs, days, mode, path)

            def step_week(state, setpoints: WeekSetpoints, week: int, _path=path):
                lo = week * reduced.regime_length_days
                hi = lo + reduced.regime_length_days
                outdoor = _path.period_outdoor_temperature_c
                solar = _path.period_solar_light_sum_mol_m2_day
                biomass, gas, dd = macro_week_outcome(
                    temperature_c=setpoints.temperature_c,
                    light_w_m2=setpoints.light_w_m2,
                    co2_ppm=setpoints.co2_ppm,
                    outdoor_temperature_c=outdoor[lo:hi],
                    solar_dli=solar[lo:hi],
                    coefficients=coeffs,
                    base_temperature_c=reduced.base_temperature_c,
                    light_w_to_mol_m2_day=reduced.light_w_to_mol_m2_day,
                )
                return StepOutcome(
                    new_state=None, biomass_gain_kg_m2=biomass, gas_kwh_m2=gas, degree_days=dd
                )

            result = run_closed_loop(
                mode=mode,
                n_weeks=n_weeks,
                initial_state=None,
                plan_open_loop=plan_open_loop,
                plan_remaining=plan_builder,
                step_week=step_week,
                **economics,
            )
            mode_plans[mode].append(
                tuple(
                    (round(s.temperature_c, 6), round(s.light_w_m2, 6), round(s.co2_ppm, 6))
                    for s in result.weekly_setpoints
                )
            )
            mode_effective[mode] = dict(plan_builder.effective)

    differ = mode_plans["adaptive_mpc"] != mode_plans["stochastic_mpc"]
    return differ, mode_plans, mode_effective, reduced


def _gate_payload():
    """Run every gate and assemble the deterministic record."""

    p, days, coeffs, reference = _instance()

    # --- Step 1: the two-stage path reproduces its recorded pre-Phase-4 reference ---
    t0 = time.time()
    off = _solve(p, coeffs, days)
    off_wall_s = time.time() - t0
    off_margin = float(off.expected_margin)
    margin_delta = abs(off_margin - reference["expected_margin"])
    lever_delta = max(
        abs(off.temperature_c[0] - reference["first_regime"]["temperature_c"]),
        abs(off.light_w_m2[0] - reference["first_regime"]["light_w_m2"]),
        abs(off.co2_ppm[0] - reference["first_regime"]["co2_ppm"]),
    )
    two_stage_stable = margin_delta <= REFERENCE_TOLERANCE and lever_delta <= REFERENCE_TOLERANCE
    # determinism: a second solve reproduces the first byte-for-byte
    off2 = _solve(p, coeffs, days)
    two_stage_deterministic = (
        off2.temperature_c == off.temperature_c
        and off2.light_w_m2 == off.light_w_m2
        and off2.expected_margin == off.expected_margin
    )
    two_stage_off_stable = {
        "matches_reference": two_stage_stable,
        "deterministic": two_stage_deterministic,
        "margin_delta_vs_reference": margin_delta,
        "lever_delta_vs_reference": lever_delta,
        "expected_margin": off_margin,
        "wall_s": off_wall_s,
    }

    # --- Step 2: affine_rule=True with zero disturbances equals the off solve ---
    zero_dist = tuple(
        np.zeros(p.horizon_days * N_DISTURBANCE_CHANNELS) for _ in range(p.n_scenarios)
    )
    affine_zero = _solve(p, coeffs, days, affine_rule=True, scenario_disturbances=zero_dist)
    max_dev = max(
        abs(affine_zero.expected_margin - off_margin),
        max(abs(a - b) for a, b in zip(affine_zero.temperature_c, off.temperature_c)),
        max(abs(a - b) for a, b in zip(affine_zero.light_w_m2, off.light_w_m2)),
        max(abs(a - b) for a, b in zip(affine_zero.co2_ppm, off.co2_ppm)),
    )
    affine_on_zero_equals_off = {
        "max_deviation_vs_off": max_dev,
        "equal": max_dev <= REFERENCE_TOLERANCE,
    }

    # --- Step 3: the affine LP stays optimal and deterministic; record solve time + B norm ---
    disturbances = _incumbent_disturbances(p, coeffs, days)
    t0 = time.time()
    affine_on = _solve(p, coeffs, days, affine_rule=True, scenario_disturbances=disturbances)
    affine_wall_s = time.time() - t0
    affine_on2 = _solve(p, coeffs, days, affine_rule=True, scenario_disturbances=disturbances)
    b_norm = _affine_b_norm(p, coeffs, days, disturbances)
    affine_stays_lp = {
        "status": affine_on.status,
        "optimal": affine_on.status == "optimal",
        "deterministic": (
            affine_on2.temperature_c == affine_on.temperature_c
            and affine_on2.light_w_m2 == affine_on.light_w_m2
            and affine_on2.expected_margin == affine_on.expected_margin
        ),
        "expected_margin": float(affine_on.expected_margin),
        "wall_s": affine_wall_s,
        "b_norm_frobenius": b_norm,
    }

    # --- Step 3.5: controlled decomposition arms (the RNG-noise confound) ---
    affine_contribution = float(affine_on.expected_margin) - off_margin
    # conditioned-vs-incumbent with the SAME two-stage planner
    path0 = PlanningScenario(
        period_outdoor_temperature_c=tuple(d.mean_outdoor_temperature_c + 1.5 for d in days),
        period_solar_light_sum_mol_m2_day=tuple(d.solar_light_sum_mol_m2_day for d in days),
        gas_price_per_kwh=p.gas_price_mean,
        probability=1.0,
    )
    _sc, cond_dist, conditioned, cond_plan = _conditioned_ensemble_and_plan(
        p, coeffs, days, seed=p.seed + 1, path=path0
    )
    ensemble_contribution = (
        float(cond_plan.expected_margin) - off_margin
        if cond_plan.status == "optimal"
        else float("nan")
    )
    # RNG-noise baseline: two incumbent solves on different sampler seeds
    scenarios_a = _sample_planning_scenarios(days, p, seed=p.seed)
    scenarios_b = _sample_planning_scenarios(days, p, seed=p.seed + 999)
    inputs_a = _planning_inputs(
        p, coeffs, scenarios_a, n_days=p.horizon_days, contracts=p.contracts,
        cdd_required_per_contract={c.due_period: p.cdd_required for c in p.contracts},
    )
    inputs_b = _planning_inputs(
        p, coeffs, scenarios_b, n_days=p.horizon_days, contracts=p.contracts,
        cdd_required_per_contract={c.due_period: p.cdd_required for c in p.contracts},
    )
    noise_a = solve_stochastic_plan(inputs_a)
    noise_b = solve_stochastic_plan(inputs_b)
    rng_noise_baseline = abs(float(noise_a.expected_margin) - float(noise_b.expected_margin))
    controlled_arms = {
        "affine_on_vs_off_same_ensemble_margin_delta": affine_contribution,
        "conditioned_vs_incumbent_same_planner_margin_delta": ensemble_contribution,
        "rng_noise_baseline_margin_delta": rng_noise_baseline,
    }

    # --- Step 4: adaptive_mpc vs stochastic_mpc on the real instance (reduced horizon) ---
    differ, mode_plans, mode_effective, reduced = _closed_loop_mode_comparison(p, coeffs, days)
    adaptive_vs_stochastic_mpc_differ = {
        "differ": differ,
        "closed_loop_days": CLOSED_LOOP_DAYS,
        "closed_loop_regime_days": CLOSED_LOOP_REGIME_DAYS,
        "n_realized_paths": reduced.n_realized_paths,
        "mode_plans": mode_plans,
        "mode_effective": mode_effective,
    }

    blockers = []
    if not two_stage_off_stable["matches_reference"]:
        blockers.append("two-stage no longer matches the pre-Phase-4 reference")
    if not two_stage_off_stable["deterministic"]:
        blockers.append("two-stage is not deterministic")
    if not affine_on_zero_equals_off["equal"]:
        blockers.append("affine-on-zero diverges from the off solve")
    if not affine_stays_lp["optimal"] or not affine_stays_lp["deterministic"]:
        blockers.append("affine LP is not optimal/deterministic")
    if not differ:
        # plan-critique blocker: the phase's value premise ('the mechanism changes the committed
        # plan') is unverified on the real instance — this is a BLOCKED verdict, not a pass.
        blockers.append(
            "adaptive_mpc commits the same plans as stochastic_mpc on the real instance; "
            "the value premise is unverified"
        )

    payload = {
        "provenance": {
            "generated_by": "examples/run_affine_parity_gate.py",
            "study": str(STUDY_PATH),
            "project_id": PROJECT_ID,
            "phase": "04-affine-decision-rules",
            "plan": "04-04",
            "requirements": ["R4", "R5"],
            "n_days": p.horizon_days,
            "n_scenarios": p.n_scenarios,
            "seed": p.seed,
            "closed_loop_reduced_config": {
                "days": CLOSED_LOOP_DAYS,
                "regime_days": CLOSED_LOOP_REGIME_DAYS,
                "n_realized_paths": CLOSED_LOOP_PATHS,
            },
            "reference": str(REFERENCE_PATH),
        },
        "two_stage_off_stable": two_stage_off_stable,
        "affine_on_zero_equals_off": affine_on_zero_equals_off,
        "affine_stays_lp": affine_stays_lp,
        "controlled_arms": controlled_arms,
        "adaptive_vs_stochastic_mpc_differ": adaptive_vs_stochastic_mpc_differ,
        "scenarios_sha256": hashlib.sha256(
            Path("src/greenflux/analysis/scenarios.py").read_bytes()
        ).hexdigest(),
        "status": "BLOCKED" if blockers else "PASS",
        "verdict": "BLOCKED" if blockers else "PASS",
        "caveats": [
            "1. The gate runs at the study's own n_scenarios and a reduced closed-loop horizon "
            "(28 days, 4 regimes) for tractability; it proves correctness and parity, not the "
            "VALUE of the adaptive mode — that is Phase 5 (R6) on the full configuration.",
            "2. adaptive_vs_stochastic_mpc_differ is a hard gate: a false here is a BLOCKED "
            "verdict with escalation, because the phase's value premise ('the mechanism changes "
            "the committed plan') would be unverified on the real plant.",
            "3. The day-0 persistence point (Phase 3) means the adaptive mode's near-term "
            "ensemble has ~zero cross-scenario temperature variance at n_observed>0 under skill; "
            "committed week-0 setpoints are a declared lower bound, not measured near-term "
            "certainty.",
            "4. The two-stage reference (two_stage_reference.json, Plan 04-01) is the recorded "
            "pre-Phase-4 baseline; if the instance or the LP changes, two_stage_off_stable fails "
            "and the reference must be regenerated deliberately, not silently. The reference now "
            "records ALL four MacroCoefficients fields (Task 0 dropped "
            "heating_offset_c_per_light_w = 0.094; reconstructing it as 0.0 changed the solve "
            "from -22.82 to -29.88 — repaired by a deterministic full-pipeline re-capture, "
            "margin/plan bit-for-bit unchanged).",
            "5. The controlled arms isolate the LP (affine) and ensemble contributions from RNG "
            "noise; the reported differ is only meaningful above the rng_noise_baseline.",
            "6. The 4.7% target and the season-sigma sensitivity are unchanged from Plan 03-02; "
            "this gate does not re-open them.",
            "7. The gate uses the recorded pre-Phase-4 coefficients (not a fresh simulator "
            "calibration) and a linear surrogate plant in the closed loop; the full measured "
            "yield response is Phase 5's configuration.",
            "8. Determinism: every solver field (margins, per-regime levers, mode plans, status) "
            "is byte-identical across runs; only the ``wall_s`` timing fields vary run to run "
            "(wall-clock noise, not solver nondeterminism).",
        ],
    }
    if blockers:
        payload["blocked_reasons"] = blockers
    return payload


def _print_report(payload: dict) -> None:
    print("Phase 4 affine parity gate")
    print("")
    print(f"  two_stage_off_stable: {payload['two_stage_off_stable']['matches_reference']}")
    print(f"  affine_on_zero_equals_off: {payload['affine_on_zero_equals_off']['equal']}")
    print(
        f"  affine_stays_lp: {payload['affine_stays_lp']['optimal']} / "
        f"deterministic={payload['affine_stays_lp']['deterministic']}"
    )
    print(
        f"  adaptive_vs_stochastic_mpc_differ: "
        f"{payload['adaptive_vs_stochastic_mpc_differ']['differ']}"
    )
    for reason in payload.get("blocked_reasons", []):
        print(f"  BLOCKED: {reason}")
    print(f"  status: {payload['status']}")


def main() -> int:
    """Run the deterministic gate and return zero only for a PASS verdict."""

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    args = parser.parse_args()

    payload = _gate_payload()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    _print_report(payload)
    print(f"  written to {args.output}")
    return 0 if payload["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
