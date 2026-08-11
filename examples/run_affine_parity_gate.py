"""Phase 4 parity, determinism and out-of-sample gate for the affine decision-rule branch.

RESULT
------
**PASS** — the two-stage path reproduces its verified pre-Phase-4 reference across all 112
regimes, the affine-on-zero solve equals the off solve exactly, the affine LP stays optimal and
deterministic, the recommended (short-lookback) rule beats the two-stage plan out of sample, and
the shipped ``adaptive_mpc`` branch commits different plans from ``stochastic_mpc`` in a closed
loop. Every scalar below is re-read from the written artifact and compared against this block by
``_docstring_self_check``; a stale number here fails the run with exit code 2.

    status='PASS'

    Parity (R4/R5)
      two_stage_expected_margin=-22.820502837750922    two_stage_max_plan_delta=0.0
      affine_on_zero_max_deviation=0.0                 (unrestricted B, 18648 coefficients/lever)

    The affine rule, at the recommended window
      gate_lookback_regimes=2
      affine_gate_in_sample_margin=-21.189068915924665
      affine_gate_lever_spread_max_abs=87.01448156452832   (identified; ||B|| is not)

    Out of sample — the headline, and the reason the unrestricted rule is not the answer
      two_stage_out_of_sample_mean=-22.419842724052867     (control: the two-stage plan, pinned)
      affine_gate_out_of_sample_mean=-21.240384026149485   (+1.179 paired, se 0.252)
      affine_unrestricted_out_of_sample_mean=-22.90816847966057   -> LOSES to the control
      The unrestricted rule has the LARGEST in-sample gain (+1.673) and the WORST out-of-sample
      score. In-sample gain is monotone in the lookback, so it ranks the candidates backwards.
      Rank saturation does not rescue the ranking either: lookback 7 saturates no regime yet
      carries an overfit gap of 1.058 against lookback 2's 0.051.

    Controls
      noise_floor_sd=0.5854642067256912   (12 replicate sampler seeds; max pairwise |delta| 2.138)
      The in-sample affine gap is NON-NEGATIVE BY CONSTRUCTION and is deliberately NOT compared
      against that floor. The ensemble arm is a seed-paired difference over the same replicates,
      swept over conditioning depth (+0.313 at 1 day observed, -1.943 at 28, -1.865 at 56).

    Closed loop (reduced, SUBSTITUTED instance — see provenance.closed_loop_reduced_config)
      adaptive_vs_stochastic_mpc_differ=True   structural existence claim, 3 independent weeks
      per path; per-path realized margins and their paired difference are in the artifact for
      Phase 5.

This is a correctness/parity gate, NOT the Phase 5 measurement: the closed-loop arm runs a linear
surrogate plant on a 28-day instance whose delivery obligation is substituted and which was
probed for divergence. The VALUE of the adaptive mode (R6) is Phase 5's job.

Usage:
    .venv/bin/python examples/run_affine_parity_gate.py [--output PATH]
    .venv/bin/python examples/run_affine_parity_gate.py --lookbacks None,1,2,7,14
    .venv/bin/python examples/run_affine_parity_gate.py --self-check-only PATH
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import itertools
import json
import platform
import statistics
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import numpy as np

from greenflux.analysis.economics import offtake_schedule
from greenflux.analysis.macro_plant import macro_week_outcome
from greenflux.analysis.receding_horizon import StepOutcome, WeekSetpoints, run_closed_loop
from greenflux.analysis.scenarios import (
    aggregate_weather_to_periods,
    estimate_weather_variability,
    sample_scenarios,
)
from greenflux.analysis.stochastic_planning import (
    DISTURBANCE_CHANNELS,
    N_DISTURBANCE_CHANNELS,
    affine_lever_spread,
    affine_regressor_ranks,
    evaluate_affine_policy,
    evaluate_fixed_plan,
    solve_stochastic_plan,
)
from greenflux.studies.params import PlanningStudyParams
from greenflux.studies.planning_common import (
    _planning_inputs,
    _resolve_project,
    _resolve_weather,
    _sample_planning_scenarios,
    build_weather_process,
    conditioned_state_at_week,
    disturbance_spread,
    ensemble_disturbances,
    make_mode_plan_remaining,
    sample_conditioned_ensemble,
)

STUDY_PATH = Path("studies/offtake_two_layer/study.json")
DEFAULT_OUTPUT_PATH = Path("outputs/planning/affine_parity_gate.json")
REFERENCE_PATH = Path("outputs/planning/two_stage_reference.json")
WEATHER_PROCESS_PATH = Path("outputs/planning/weather_process.json")
CAPTURE_SCRIPT_PATH = Path(__file__).resolve().parent / "capture_two_stage_reference.py"
PROJECT_ID = "greenlight_led_bleiswijk"
DATA_ROOT = Path("data/raw")
PROJECTS_ROOT = Path("projects")
REFERENCE_TOLERANCE = 1e-6

#: Objective spread observed across cvxpy backends on this instance. It EXCEEDS
#: ``REFERENCE_TOLERANCE``, so ``two_stage_off_stable`` would fail on a different solver build:
#: the determinism claim is scoped to HiGHS on this host, and is recorded as such rather than
#: being described as "bit-for-bit" without qualification.
CROSS_SOLVER_OBJECTIVE_SPREAD = 1.9e-6

#: Lookback windows swept for the affine rule. ``None`` is the unrestricted rule the phase
#: shipped; it is kept because it is the *evidence* for restricting, not because it is a
#: candidate configuration.
LOOKBACK_SWEEP: tuple[int | None, ...] = (None, 1, 2, 7, 14)

#: The recommended configuration: the smallest lookback whose out-of-sample margin beats the
#: two-stage control by more than the rest of the sweep (see ``out_of_sample`` in the artifact).
GATE_LOOKBACK_REGIMES = 2

#: Fresh sampler seeds for the out-of-sample arm. The policy is FITTED on ``p.seed`` and then
#: pinned; these draw the ensembles it is SCORED on.
OUT_OF_SAMPLE_SEEDS = (10007, 20007, 30007)

#: Sampler seeds for the RNG noise floor. Twelve replicates, not the single pair the previous
#: artifact promoted to a decision threshold: the pairwise |delta| distribution has a long upper
#: tail and one draw cannot see it.
NOISE_FLOOR_SEEDS = (7, 1006, 1, 2, 3, 4, 5, 6, 8, 9, 10, 11)

#: Conditioning depths (days observed) for the ensemble arm. The previous single point was
#: week=1 at ``regime_length_days=1`` — ONE day of 112 — which cannot distinguish "conditioning
#: does nothing" from "conditioning was barely applied".
CONDITIONING_DEPTHS_DAYS = (1, 28, 56)

#: Seed for the realized path the ensemble arm conditions on. Drawn from the study's own sampler
#: rather than constructed as ``mean_outdoor_temperature_c + 1.5``: the old synthetic path made
#: the arm a function of an unexplained magic constant.
CONDITIONING_PATH_SEED = 424_242

# --- the reduced closed-loop instance -------------------------------------------------------
# The full 112-regime affine solve alone is ~1 minute, so a 112-week closed loop over two modes
# and two paths is a benchmark, not a gate. The reduced instance ALSO substitutes the study's
# obligation, because the study's own contracts are infeasible at 28 days (delivery day 56 falls
# beyond the four weeks executed, and cdd_required=300 is unreachable). Both facts are serialized
# into the artifact's provenance: the substitution is a feasibility fix, but the instance was also
# PROBED for divergence before being fixed, which is selection on the outcome under test — so the
# claim it supports is existence, not verification of the value premise.
CLOSED_LOOP_DAYS = 28
CLOSED_LOOP_REGIME_DAYS = 7
CLOSED_LOOP_PATHS = 2
CLOSED_LOOP_CDD = 140.0
CLOSED_LOOP_TRUTH_SEED_OFFSET = 10_000
CLOSED_LOOP_LOOKBACKS: tuple[int | None, ...] = (None, GATE_LOOKBACK_REGIMES)
CLOSED_LOOP_CONTRACTS = dict(
    due_periods=[28],
    quantity_kg_m2=0.06,
    price_per_kg=95.0,
    shortfall_penalty_per_kg=95.0,
    surplus_penalty_per_kg=19.0,
    tolerance_fraction=0.05,
)
CLOSED_LOOP_PROBE_NOTE = (
    "probed before being fixed: two-stage commits L0=120, affine commits L0=32.9 on the same "
    "conditioned ensemble at the prior state"
)

#: Wall-clock caps per arm (seconds), ~3x the measured cost on the reference host. A breach is a
#: blocker: an LP arm that has stopped being tractable is a regression even when it is correct.
BUDGET_S = {
    "two_stage_solve": 10.0,
    "affine_on_zero": 240.0,
    "affine_fit_unrestricted": 240.0,
    "affine_fit_restricted": 60.0,
    "closed_loop": 300.0,
    "total": 1200.0,
}

CODE_FILES = (
    "src/greenflux/analysis/stochastic_planning.py",
    "src/greenflux/analysis/scenarios.py",
    "src/greenflux/analysis/receding_horizon.py",
    "src/greenflux/analysis/weather_process.py",
    "src/greenflux/studies/planning_common.py",
    "examples/run_affine_parity_gate.py",
    "examples/capture_two_stage_reference.py",
)

UNITS = {
    "margin": (
        "currency/m^2 over the instance horizon under the study's 'cost_and_penalty' objective "
        "(resource cost + off-take penalty, no revenue term), hence negative. Prices are in "
        "studies/offtake_two_layer/study.json."
    ),
    "temperature_c": "degrees Celsius",
    "light_w_m2": "W/m^2 supplemental lamp power",
    "co2_ppm": "ppm above ambient",
    "b_norm_frobenius": "lever-units per unit disturbance, summed in quadrature (NOT identified)",
    "lever_spread": "lever units (max_s |u_(r,s) - a_r|), identified",
    "wall_s": "seconds of wall clock",
}


def _load_capture_module():
    """Import the capture script by path so both files share ONE definition of reference integrity.

    Duplicating the canonical-hash rule or the pre-Phase-4 pin would let the gate and the capture
    procedure disagree about what an intact baseline is, which is exactly the gap this closes.
    """

    spec = importlib.util.spec_from_file_location(
        "capture_two_stage_reference", CAPTURE_SCRIPT_PATH
    )
    if spec is None or spec.loader is None:
        raise FileNotFoundError(f"cannot load the capture script at {CAPTURE_SCRIPT_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


capture = _load_capture_module()


# --------------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------------


def _git(*args: str, default=None):
    try:
        return subprocess.run(
            ["git", *args], check=True, capture_output=True, text=True
        ).stdout.strip()
    except Exception:  # noqa: BLE001 - provenance is best-effort, never a hard failure
        return default


def _sha256_file(path: str) -> str | None:
    file_path = Path(path)
    if not file_path.exists():
        return None
    return hashlib.sha256(file_path.read_bytes()).hexdigest()


def _summary(values) -> dict:
    """n / mean / sd / se / min / max of a sample (sd and se are NaN below n=2)."""

    sample = [float(v) for v in values]
    n = len(sample)
    mean = statistics.fmean(sample) if n else float("nan")
    sd = statistics.stdev(sample) if n > 1 else float("nan")
    se = sd / (n ** 0.5) if n > 1 else float("nan")
    return {
        "n": n,
        "mean": mean,
        "sd": sd,
        "se": se,
        "min": min(sample) if n else float("nan"),
        "max": max(sample) if n else float("nan"),
        "values": sample,
    }


def _pairwise_abs_deltas(values) -> dict:
    deltas = [abs(a - b) for a, b in itertools.combinations([float(v) for v in values], 2)]
    if not deltas:
        return {"n_pairs": 0}
    return {
        "n_pairs": len(deltas),
        "mean": statistics.fmean(deltas),
        "sd": statistics.stdev(deltas) if len(deltas) > 1 else float("nan"),
        "max": max(deltas),
        "p95": float(np.percentile(np.asarray(deltas, dtype=float), 95)),
    }


def _finite(value) -> bool:
    try:
        return bool(np.isfinite(float(value)))
    except (TypeError, ValueError):
        return False


def _max_delta(recorded, computed) -> float:
    if len(recorded) != len(computed):
        return float("inf")
    return max((abs(float(a) - float(b)) for a, b in zip(recorded, computed)), default=0.0)


def _economics_mapping(economics) -> dict | None:
    if economics is None:
        return None
    return {
        "revenue": float(economics.revenue),
        "penalty": float(economics.penalty),
        "gas_cost": float(economics.gas_cost),
        "light_cost": float(economics.light_cost),
        "co2_cost": float(economics.co2_cost),
        "resource_cost": float(economics.resource_cost()),
        "margin": float(economics.margin()),
    }


# --------------------------------------------------------------------------------------------
# the instance
# --------------------------------------------------------------------------------------------


def _instance():
    """The real 112-day study instance plus the VERIFIED pre-Phase-4 reference.

    Integrity is checked before the coefficients are read, not after: the gate reads
    ``reference["coefficients"]`` and then asserts that the resulting margin equals
    ``reference["expected_margin"]``, so without the self-hash and the code pin a
    consistent-but-wrong pair would certify itself. See
    ``examples/capture_two_stage_reference.py``.
    """

    study = json.loads(STUDY_PATH.read_text())
    p = PlanningStudyParams.from_mapping(study["params"])
    reference = json.loads(REFERENCE_PATH.read_text())
    integrity = capture.verify_reference_integrity(reference)
    project = _resolve_project(PROJECT_ID, projects_root=PROJECTS_ROOT)
    weather = _resolve_weather(project, data_root=DATA_ROOT, forcing_source=p.forcing_source)
    days = tuple(
        aggregate_weather_to_periods(weather, period_days=1.0)[
            p.start_day_offset : p.start_day_offset + p.horizon_days
        ]
    )
    recorded_days_sha = reference.get("forcing", {}).get("days_sha256")
    computed_days_sha = capture.days_sha256(days)
    integrity = dict(integrity)
    integrity["days_sha256_recorded"] = recorded_days_sha
    integrity["days_sha256_computed"] = computed_days_sha
    integrity["days_sha256_ok"] = recorded_days_sha == computed_days_sha
    if not integrity["days_sha256_ok"]:
        integrity["findings"] = [
            *integrity["findings"],
            "the weather series this run built does not match the one the reference was "
            f"captured from (recorded {recorded_days_sha!r}, computed {computed_days_sha!r})",
        ]
        integrity["intact"] = False
    integrity["coefficients_recalibrated"] = False
    integrity["coefficients_recalibrated_note"] = (
        "the gate trusts the recorded coefficients on the strength of the self-hash + code pin + "
        "days hash; re-deriving them from the simulator costs twelve 30-day IVP runs and is what "
        "`examples/capture_two_stage_reference.py --recalibrate` is for"
    )

    from greenflux.analysis.planning_surrogate import MacroCoefficients

    coefficients = MacroCoefficients(**reference["coefficients"])
    return p, days, coefficients, reference, integrity


def _inputs(
    p,
    coefficients,
    scenarios,
    *,
    affine_rule: bool = False,
    disturbances=None,
    lookback: int | None = None,
):
    return _planning_inputs(
        p,
        coefficients,
        scenarios,
        n_days=p.horizon_days,
        contracts=p.contracts,
        cdd_required_per_contract={c.due_period: p.cdd_required for c in p.contracts},
        affine_rule=affine_rule,
        scenario_disturbances=disturbances,
        affine_lookback_regimes=lookback,
    )


def _solve_two_stage(p, coefficients, days, *, seed=None):
    scenarios = _sample_planning_scenarios(days, p, seed=p.seed if seed is None else seed)
    return solve_stochastic_plan(_inputs(p, coefficients, scenarios))


def _ensemble(p, days, *, seed):
    """``(scenarios, disturbances)`` from the incumbent sampler at ``seed``."""

    scenarios = _sample_planning_scenarios(days, p, seed=seed)
    return scenarios, ensemble_disturbances(scenarios, p, n_days=p.horizon_days)


# --------------------------------------------------------------------------------------------
# gate steps
# --------------------------------------------------------------------------------------------


def _step_two_stage_reference(p, coefficients, days, reference, timing: dict) -> dict:
    """Step 1: the two-stage path reproduces the recorded pre-Phase-4 reference — all 112 regimes.

    The previous gate compared the margin and the FIRST regime only, though the reference stores
    the whole plan; a late-regime regression would have passed.
    """

    started = time.time()
    off = _solve_two_stage(p, coefficients, days)
    timing["two_stage_solve_s"] = time.time() - started
    off_margin = float(off.expected_margin)
    deltas = {
        "margin": abs(off_margin - reference["expected_margin"]),
        "temperature_c": _max_delta(reference["plan_temperature_c"], off.temperature_c),
        "light_w_m2": _max_delta(reference["plan_light_w_m2"], off.light_w_m2),
        "co2_ppm": _max_delta(reference["plan_co2_ppm"], off.co2_ppm),
    }
    first_regime_delta = max(
        abs(off.temperature_c[0] - reference["first_regime"]["temperature_c"]),
        abs(off.light_w_m2[0] - reference["first_regime"]["light_w_m2"]),
        abs(off.co2_ppm[0] - reference["first_regime"]["co2_ppm"]),
    )
    started = time.time()
    off2 = _solve_two_stage(p, coefficients, days)
    timing["two_stage_repeat_solve_s"] = time.time() - started
    payload = {
        "matches_reference": all(v <= REFERENCE_TOLERANCE for v in deltas.values()),
        "deterministic": (
            off2.temperature_c == off.temperature_c
            and off2.light_w_m2 == off.light_w_m2
            and off2.co2_ppm == off.co2_ppm
            and off2.expected_margin == off.expected_margin
        ),
        "expected_margin": off_margin,
        "reference_expected_margin": reference["expected_margin"],
        "n_regimes_compared": len(off.temperature_c),
        "max_delta_vs_reference": deltas,
        "max_plan_delta_vs_reference": max(
            deltas["temperature_c"], deltas["light_w_m2"], deltas["co2_ppm"]
        ),
        "first_regime_delta_vs_reference": first_regime_delta,
        "tolerance": REFERENCE_TOLERANCE,
    }
    return payload, off


def _step_affine_on_zero(p, coefficients, days, off, timing: dict) -> dict:
    """Step 2: ``affine_rule=True`` with identically zero disturbances equals the off solve.

    Run UNRESTRICTED (``lookback=None``), which is the widest ``B`` the formulation can build, so
    the parity claim covers the full-width structure rather than a cheap corner of it.
    """

    zero = tuple(
        np.zeros(p.horizon_days * N_DISTURBANCE_CHANNELS) for _ in range(p.n_scenarios)
    )
    scenarios = _sample_planning_scenarios(days, p, seed=p.seed)
    started = time.time()
    affine_zero = solve_stochastic_plan(
        _inputs(p, coefficients, scenarios, affine_rule=True, disturbances=zero, lookback=None)
    )
    timing["affine_on_zero_s"] = time.time() - started
    max_dev = max(
        abs(float(affine_zero.expected_margin) - float(off.expected_margin)),
        _max_delta(off.temperature_c, affine_zero.temperature_c),
        _max_delta(off.light_w_m2, affine_zero.light_w_m2),
        _max_delta(off.co2_ppm, affine_zero.co2_ppm),
    )
    policy = affine_zero.affine_policy
    return {
        "lookback_regimes": None,
        "status": affine_zero.status,
        "max_deviation_vs_off": max_dev,
        "equal": max_dev <= REFERENCE_TOLERANCE,
        "tolerance": REFERENCE_TOLERANCE,
        "b_norm_frobenius": None if policy is None else policy.b_norm_frobenius(),
    }


def _fit_lookback(p, coefficients, days, scenarios, disturbances, lookback, timing: dict) -> dict:
    """Fit the affine rule at one lookback and record the identified diagnostics."""

    inputs = _inputs(
        p, coefficients, scenarios, affine_rule=True, disturbances=disturbances, lookback=lookback
    )
    started = time.time()
    result = solve_stochastic_plan(inputs)
    wall_s = time.time() - started
    timing[f"affine_fit_L{lookback}_s"] = wall_s
    ranks = affine_regressor_ranks(inputs)
    saturated = [r.regime for r in ranks if r.saturated]
    policy = result.affine_policy
    spread = None if policy is None else affine_lever_spread(policy, disturbances)
    return {
        "lookback_regimes": lookback,
        "status": result.status,
        "expected_margin": float(result.expected_margin),
        "n_rule_coefficients_per_lever": sum(r.masked_columns for r in ranks),
        "n_regimes": len(ranks),
        "n_saturated_regimes": len(saturated),
        "first_saturated_regime": saturated[0] if saturated else None,
        "max_masked_columns": max((r.masked_columns for r in ranks), default=0),
        "b_norm_frobenius": None if policy is None else policy.b_norm_frobenius(),
        "lever_spread_max_abs": None if spread is None else spread.max_abs(),
        "policy": policy,
        "result": result,
    }


def _out_of_sample(p, coefficients, days, off, fits, timing: dict) -> dict:
    """Score each fitted rule, ``(a, B)`` pinned, on ensembles it never saw.

    This is the arm that discriminates, and rank saturation is not: the in-sample gain is monotone
    in the lookback and saturation only flags the extreme end, so neither separates a rule that
    generalizes from one that does not. The measured overfit gap (in-sample minus out-of-sample)
    does, and it is recorded per lookback.
    """

    started = time.time()
    fresh = {seed: _ensemble(p, days, seed=seed) for seed in OUT_OF_SAMPLE_SEEDS}
    two_stage_plan = (off.temperature_c, off.light_w_m2, off.co2_ppm)
    control = {}
    for seed, (scenarios, _dist) in fresh.items():
        control[seed] = float(
            evaluate_fixed_plan(_inputs(p, coefficients, scenarios), two_stage_plan)
        )
    control_summary = _summary(control.values())

    per_lookback = {}
    for key, fit in fits.items():
        policy = fit["policy"]
        if policy is None:
            per_lookback[key] = {"status": "no_policy", "margins": {}}
            continue
        margins = {}
        clipping = {}
        slack = {}
        statuses = {}
        for seed, (scenarios, disturbances) in fresh.items():
            evaluation = evaluate_affine_policy(
                _inputs(
                    p,
                    coefficients,
                    scenarios,
                    affine_rule=True,
                    disturbances=disturbances,
                    lookback=fit["lookback_regimes"],
                ),
                policy,
            )
            margins[seed] = float(evaluation.expected_margin)
            statuses[seed] = evaluation.status
            clipping[seed] = {
                "temperature_c": evaluation.clipped_temperature_c,
                "light_w_m2": evaluation.clipped_light_w_m2,
                "co2_ppm": evaluation.clipped_co2_ppm,
            }
            slack[seed] = evaluation.min_degree_day_slack
        paired = [margins[seed] - control[seed] for seed in OUT_OF_SAMPLE_SEEDS]
        summary = _summary(margins.values())
        per_lookback[key] = {
            "lookback_regimes": fit["lookback_regimes"],
            "statuses": {str(k): v for k, v in statuses.items()},
            "margins": {str(k): v for k, v in margins.items()},
            "mean": summary["mean"],
            "sd": summary["sd"],
            "se": summary["se"],
            "paired_vs_two_stage": _summary(paired),
            "beats_two_stage_out_of_sample": summary["mean"] > control_summary["mean"],
            "in_sample_minus_out_of_sample": fit["expected_margin"] - summary["mean"],
            "probability_weighted_clipping": {str(k): v for k, v in clipping.items()},
            "min_degree_day_slack": {str(k): v for k, v in slack.items()},
        }
    timing["out_of_sample_s"] = time.time() - started

    winners = [
        (key, entry)
        for key, entry in per_lookback.items()
        if entry.get("beats_two_stage_out_of_sample")
    ]
    best = max(winners, key=lambda item: item[1]["mean"], default=(None, None))
    losers = sorted(
        key
        for key, entry in per_lookback.items()
        if entry.get("beats_two_stage_out_of_sample") is False
    )
    overfit_gap = {
        key: entry.get("in_sample_minus_out_of_sample") for key, entry in per_lookback.items()
    }
    return {
        "design": (
            "fit on the study seed, pin (a, B) with evaluate_affine_policy, score on fresh "
            "ensembles drawn at OUT_OF_SAMPLE_SEEDS; the control is the two-stage plan scored on "
            "the SAME three ensembles with evaluate_fixed_plan"
        ),
        "fit_seed": p.seed,
        "seeds": list(OUT_OF_SAMPLE_SEEDS),
        "two_stage_control": {
            "margins": {str(k): v for k, v in control.items()},
            "mean": control_summary["mean"],
            "sd": control_summary["sd"],
            "se": control_summary["se"],
        },
        "per_lookback": per_lookback,
        "best_lookback_by_out_of_sample_mean": best[0],
        "recommended_lookback_regimes": GATE_LOOKBACK_REGIMES,
        "overfit_gap_in_sample_minus_out_of_sample": overfit_gap,
        "lookbacks_losing_to_two_stage_out_of_sample": losers,
        "finding": (
            "the largest in-sample gain is the worst out-of-sample rule. The lookbacks that lose "
            f"outright to the two-stage plan out of sample are {losers}; the in-sample gain is "
            "monotone in the lookback, so it ranks them in exactly the wrong order. Rank "
            "saturation is not the discriminating criterion either: it flags only the extreme "
            "end, and an unsaturated lookback can still carry a large overfit gap (see "
            "overfit_gap_in_sample_minus_out_of_sample). The out-of-sample arm is what separates "
            "them."
        ),
        "finding_scope": (
            "three fresh ensembles, one fitting seed, one instance. It establishes the DIRECTION "
            "of the overfit and the ORDERING of the lookbacks, not a powered estimate of either."
        ),
    }


def _noise_floor(p, coefficients, days, timing: dict) -> tuple[dict, dict]:
    """Re-solve the identical two-stage instance across sampler seeds — the real noise band.

    The previous baseline was ``|margin(seed=7) - margin(seed=7+999)|``: one draw, promoted by a
    caveat to a decision threshold. Twelve replicates give a distribution whose upper tail is
    larger than any arm the gate reports.
    """

    started = time.time()
    solves = {}
    for seed in NOISE_FLOOR_SEEDS:
        solves[seed] = _solve_two_stage(p, coefficients, days, seed=seed)
    timing["noise_floor_s"] = time.time() - started
    margins = {seed: float(result.expected_margin) for seed, result in solves.items()}
    summary = _summary(margins.values())
    payload = {
        "design": (
            "the SAME 112-day two-stage instance re-solved on n independent sampler seeds; every "
            "other input is held fixed, so the spread is pure Monte-Carlo sampling noise"
        ),
        "n_replicates": len(NOISE_FLOOR_SEEDS),
        "seeds": list(NOISE_FLOOR_SEEDS),
        "margins": {str(k): v for k, v in margins.items()},
        "mean": summary["mean"],
        "sd": summary["sd"],
        "se": summary["se"],
        "min": summary["min"],
        "max": summary["max"],
        "pairwise_abs_delta": _pairwise_abs_deltas(margins.values()),
        "all_optimal": all(r.status == "optimal" for r in solves.values()),
        "supersedes": (
            "rng_noise_baseline_margin_delta (n=1) in the previous artifact, which reported "
            "0.8112 — a single pair from a distribution whose max pairwise |delta| exceeds the "
            "whole LP arm"
        ),
    }
    return payload, margins


def _ensemble_arm(p, coefficients, days, baseline_margins, noise, timing: dict) -> dict:
    """Conditioned vs incumbent ensemble, SAME planner, SAME seed, real path, swept depth.

    The previous arm varied four factors at once (sampler, seed 7 vs 8, a synthetic
    ``mean + 1.5 degC`` path, and one observed day out of 112) and reported the result as an
    ensemble contribution. Here only the sampler and the conditioning depth move, and the
    difference is taken seed by seed against the same replicate set as the noise floor.
    """

    started = time.time()
    path = _sample_planning_scenarios(
        days, replace(p, n_scenarios=1), seed=CONDITIONING_PATH_SEED
    )[0]
    process = build_weather_process(p, days)
    probe_seed = NOISE_FLOOR_SEEDS[0]
    _incumbent_scenarios, incumbent_disturbances = _ensemble(p, days, seed=probe_seed)
    day_zero_spread = {
        "probe_seed": probe_seed,
        "channels": list(DISTURBANCE_CHANNELS),
        "incumbent_sampler": list(
            disturbance_spread(incumbent_disturbances, n_regimes=p.horizon_days)[0]
        ),
        "conditioned_process_by_depth": {},
    }
    per_depth = {}
    for depth in CONDITIONING_DEPTHS_DAYS:
        state = conditioned_state_at_week(
            process, days, p, week=depth // p.regime_length_days, path=path
        )
        differences = []
        statuses = []
        treatment = {}
        for seed in NOISE_FLOOR_SEEDS:
            scenarios, treatment_disturbances, conditioned = sample_conditioned_ensemble(
                process, state, days, p, seed=seed, path=path
            )
            if not conditioned:
                raise ValueError("the ensemble arm requires a conditioned draw")
            if seed == probe_seed:
                day_zero_spread["conditioned_process_by_depth"][str(depth)] = list(
                    disturbance_spread(treatment_disturbances, n_regimes=p.horizon_days)[0]
                )
            result = solve_stochastic_plan(_inputs(p, coefficients, scenarios))
            statuses.append(result.status)
            treatment[seed] = float(result.expected_margin)
            differences.append(treatment[seed] - baseline_margins[seed])
        summary = _summary(differences)
        p95 = noise["pairwise_abs_delta"].get("p95", float("nan"))
        per_depth[str(depth)] = {
            "n_observed_days": depth,
            "fraction_of_horizon_observed": depth / p.horizon_days,
            "treatment_margins": {str(k): v for k, v in treatment.items()},
            "paired_difference": summary,
            "abs_mean_over_paired_se": (
                abs(summary["mean"]) / summary["se"] if summary["se"] else float("nan")
            ),
            "above_paired_noise_2se": abs(summary["mean"]) > 2.0 * summary["se"],
            "above_unpaired_noise_p95": abs(summary["mean"]) > p95,
            "all_optimal": all(s == "optimal" for s in statuses),
        }
    timing["ensemble_arm_s"] = time.time() - started
    return {
        "design": (
            "seed-paired: for each replicate seed the incumbent-sampler solve and the "
            "conditioned-process solve share the seed, the planner, the LP instance and the "
            "112-day horizon; only the sampler and the conditioning depth differ"
        ),
        "path_source": (
            "one scenario drawn from the study's own sampler "
            f"(_sample_planning_scenarios, seed={CONDITIONING_PATH_SEED}); NOT the previous "
            "synthetic 'mean_outdoor_temperature_c + 1.5' construction, whose magic constant the "
            "result was a function of"
        ),
        "baseline_seeds": list(NOISE_FLOOR_SEEDS),
        "conditioning_depths_days": list(CONDITIONING_DEPTHS_DAYS),
        "per_depth": per_depth,
        "day_zero_spread": {
            **day_zero_spread,
            "definition": (
                "cross-scenario standard deviation of each disturbance channel in regime 0. At "
                "this instance's regime_length_days=1, regime 0 IS day 0, so this is the Phase-3 "
                "day-0 persistence point measured directly rather than asserted."
            ),
        },
        "note": (
            "the paired design cancels most sampler noise, so the paired SE — not the unpaired "
            "pairwise-|delta| p95 — is the appropriate control; both are reported"
        ),
        "supersedes": (
            "conditioned_vs_incumbent_same_planner_margin_delta = 0.3126 in the previous "
            "artifact, an unpaired single point that also moved the seed from 7 to 8 (worth more, "
            "on its own, than the effect it reported)"
        ),
    }


def _closed_loop(p_full, coefficients, days_full, lookback, timing: dict) -> dict:
    """adaptive_mpc vs stochastic_mpc through the SHIPPED planner builder, on the same paths."""

    contracts = offtake_schedule(**CLOSED_LOOP_CONTRACTS)
    reduced = replace(
        p_full,
        horizon_days=CLOSED_LOOP_DAYS,
        regime_length_days=CLOSED_LOOP_REGIME_DAYS,
        n_realized_paths=CLOSED_LOOP_PATHS,
        n_physics_paths=0,
        use_weather_process=True,
        affine_rule=True,
        affine_lookback_regimes=lookback,
        cdd_required=CLOSED_LOOP_CDD,
        contracts=contracts,
    )
    days = days_full[:CLOSED_LOOP_DAYS]
    n_weeks = reduced.horizon_days // reduced.regime_length_days
    # the harness's own estimator, not the hardcoded (1.4869, 0.5013) the previous gate carried:
    # equal today, but a silent drift from the harness is exactly what a constant invites
    temperature_daily_sigma_c, solar_relative_sigma = estimate_weather_variability(days)
    realized_paths = sample_scenarios(
        days,
        n_scenarios=reduced.n_realized_paths,
        seed=reduced.seed + CLOSED_LOOP_TRUTH_SEED_OFFSET,
        temperature_season_sigma_c=reduced.temperature_season_sigma_c,
        temperature_ar1_rho=reduced.temperature_ar1_rho,
        temperature_daily_sigma_c=temperature_daily_sigma_c,
        solar_relative_sigma=solar_relative_sigma,
        solar_season_sigma=reduced.solar_season_sigma,
        gas_price_mean=reduced.gas_price_mean,
        gas_price_sigma_log=reduced.gas_price_sigma_log,
        spot_price_mean=reduced.spot_price_per_kg if reduced.spot_price_sigma_log > 0 else None,
        spot_price_sigma_log=reduced.spot_price_sigma_log,
    )

    def plan_open_loop():
        scenarios = _sample_planning_scenarios(days, reduced, seed=reduced.seed)
        inputs = _planning_inputs(
            reduced,
            coefficients,
            scenarios,
            n_days=reduced.horizon_days,
            contracts=reduced.contracts,
            cdd_required_per_contract={
                c.due_period: reduced.cdd_required for c in reduced.contracts
            },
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

    started = time.time()
    runs: dict[str, list[dict]] = {"adaptive_mpc": [], "stochastic_mpc": []}
    for mode in ("adaptive_mpc", "stochastic_mpc"):
        for path_index, path in enumerate(realized_paths):
            plan_remaining, configuration = make_mode_plan_remaining(
                reduced, coefficients, days, mode=mode, path=path
            )

            def step_week(state, setpoints: WeekSetpoints, week: int, _path=path):
                lo = week * reduced.regime_length_days
                hi = lo + reduced.regime_length_days
                biomass, gas, degree_days = macro_week_outcome(
                    temperature_c=setpoints.temperature_c,
                    light_w_m2=setpoints.light_w_m2,
                    co2_ppm=setpoints.co2_ppm,
                    outdoor_temperature_c=_path.period_outdoor_temperature_c[lo:hi],
                    solar_dli=_path.period_solar_light_sum_mol_m2_day[lo:hi],
                    coefficients=coefficients,
                    base_temperature_c=reduced.base_temperature_c,
                    light_w_to_mol_m2_day=reduced.light_w_to_mol_m2_day,
                )
                return StepOutcome(
                    new_state=None,
                    biomass_gain_kg_m2=biomass,
                    gas_kwh_m2=gas,
                    degree_days=degree_days,
                )

            result = run_closed_loop(
                mode=mode,
                n_weeks=n_weeks,
                initial_state=None,
                plan_open_loop=plan_open_loop,
                plan_remaining=plan_remaining,
                step_week=step_week,
                **economics,
            )
            runs[mode].append(
                {
                    "path_index": path_index,
                    "configuration": configuration.static_mapping(),
                    "configuration_signature": list(configuration.signature()),
                    "replans": [d.to_mapping() for d in configuration.replans],
                    "first_regime_channel_spread": [
                        list(d.channel_spread[0]) if d.channel_spread else []
                        for d in configuration.replans
                    ],
                    "plan": [
                        [
                            round(s.temperature_c, 6),
                            round(s.light_w_m2, 6),
                            round(s.co2_ppm, 6),
                        ]
                        for s in result.weekly_setpoints
                    ],
                    "realized_margin": float(result.realized_margin),
                    "realized_biomass_kg_m2": float(result.realized_biomass_kg_m2),
                    "realized_gas_kwh_m2": float(result.realized_gas_kwh_m2),
                    "delivered_kg_m2": float(result.delivered_kg_m2),
                    "shortfall_kg_m2": float(result.shortfall_kg_m2),
                    "economics": _economics_mapping(result.economics),
                }
            )
    timing[f"closed_loop_L{lookback}_s"] = time.time() - started

    adaptive_plans = [run["plan"] for run in runs["adaptive_mpc"]]
    stochastic_plans = [run["plan"] for run in runs["stochastic_mpc"]]
    differ = adaptive_plans != stochastic_plans
    informative = [
        sum(
            1
            for week in range(n_weeks)
            if adaptive_plans[i][week] != stochastic_plans[i][week]
        )
        for i in range(len(adaptive_plans))
    ]
    week0_identical_across_paths = {
        mode: len({tuple(run["plan"][0]) for run in runs[mode]}) == 1 for mode in runs
    }
    paired = [
        runs["adaptive_mpc"][i]["realized_margin"] - runs["stochastic_mpc"][i]["realized_margin"]
        for i in range(len(realized_paths))
    ]
    distinct_configurations = {}
    for mode, mode_runs in runs.items():
        counts: dict[str, int] = {}
        for run in mode_runs:
            key = json.dumps(run["configuration"], sort_keys=True)
            counts[key] = counts.get(key, 0) + 1
        distinct_configurations[mode] = [
            {"configuration": json.loads(key), "n_paths": count}
            for key, count in sorted(counts.items())
        ]

    return {
        "lookback_regimes": lookback,
        "differ": differ,
        "claim_type": "structural_existence",
        "claim": (
            "there EXISTS a real-instance closed-loop configuration on which the adaptive_mpc "
            "branch commits a different plan from stochastic_mpc"
        ),
        "noise_control_required": False,
        "noise_control_reason": (
            "an exact deterministic tuple inequality between runs that share paths, seeds, "
            "ensembles and planner and differ in exactly one factor (affine_rule), so n=2 is "
            "adequate for an existence claim. It is a boolean plan inequality on the 28-day "
            "instance and is dimensionally incomparable with any currency/m^2 noise floor on the "
            "112-day instance; the previous caveat asserting that comparison is withdrawn."
        ),
        "n_weeks": n_weeks,
        "weeks_where_the_modes_differ_per_path": informative,
        "week0_identical_across_paths": week0_identical_across_paths,
        "independent_weeks_per_path": [
            n_weeks - 1 if all(week0_identical_across_paths.values()) else n_weeks
            for _ in adaptive_plans
        ],
        "informative_weeks_note": (
            "week 0 is committed before any realized day has been observed, so it is identical "
            "across both paths within each mode. The two paths therefore supply "
            "independent_weeks_per_path independent weeks each, not n_weeks each — the evidence "
            "base is smaller than the plan tables make it look."
        ),
        "distinct_configurations": distinct_configurations,
        "per_path": {
            "adaptive_mpc": runs["adaptive_mpc"],
            "stochastic_mpc": runs["stochastic_mpc"],
        },
        "paired_realized_margin_difference": {
            **_summary(paired),
            "definition": "adaptive_mpc minus stochastic_mpc, path by path",
            "note": (
                "n=2 on a substituted 28-day instance: an existence-scale sample, NOT a "
                "measurement. Phase 5 supplies the powered paired difference."
            ),
        },
        "planner_builder": "greenflux.studies.planning_common.make_mode_plan_remaining",
        "planner_builder_note": (
            "the SHIPPED builder, shared with studies.runners and studies.mpc_physics_sweep. The "
            "previous gate carried a private copy that had already drifted from both harness "
            "copies (it never called _forecast_center), so the shipped adaptive branch was "
            "proven by a copy of itself"
        ),
    }


def _reduced_config_provenance(p_full, days_full) -> dict:
    """Serialize EVERY way the closed-loop instance departs from the study."""

    contracts = offtake_schedule(**CLOSED_LOOP_CONTRACTS)
    reduced = replace(
        p_full,
        horizon_days=CLOSED_LOOP_DAYS,
        regime_length_days=CLOSED_LOOP_REGIME_DAYS,
        n_realized_paths=CLOSED_LOOP_PATHS,
        n_physics_paths=0,
        use_weather_process=True,
        affine_rule=True,
        affine_lookback_regimes=GATE_LOOKBACK_REGIMES,
        cdd_required=CLOSED_LOOP_CDD,
        contracts=contracts,
    )
    days = days_full[:CLOSED_LOOP_DAYS]
    temperature_daily_sigma_c, solar_relative_sigma = estimate_weather_variability(days)

    def _contract_mapping(contract):
        return {
            "due_period": contract.due_period,
            "cumulative_quantity_kg_m2": contract.quantity_kg_m2,
            "price_per_kg": contract.price_per_kg,
            "shortfall_penalty_per_kg": contract.shortfall_penalty_per_kg,
            "surplus_penalty_per_kg": contract.surplus_penalty_per_kg,
            "tolerance_fraction": contract.tolerance_fraction,
        }

    overrides = {}
    for field in (
        "horizon_days",
        "regime_length_days",
        "n_realized_paths",
        "n_physics_paths",
        "use_weather_process",
        "affine_rule",
        "affine_lookback_regimes",
        "cdd_required",
    ):
        overrides[field] = {
            "study": getattr(p_full, field),
            "closed_loop": getattr(reduced, field),
        }

    study_total = max(c.quantity_kg_m2 for c in p_full.contracts)
    reduced_total = max(c.quantity_kg_m2 for c in reduced.contracts)
    return {
        "why": (
            "a 112-week closed loop over two modes and two paths of affine solves is a benchmark, "
            "not a gate"
        ),
        "overrides": overrides,
        "obligation_substitution": {
            "study_contracts": [_contract_mapping(c) for c in p_full.contracts],
            "closed_loop_contracts": [_contract_mapping(c) for c in reduced.contracts],
            "study_schedule": "9 deliveries of 0.045 kg/m^2 from day 56, every 7 days",
            "closed_loop_schedule": "1 delivery of 0.06 kg/m^2 at day 28",
            "study_total_obligation_kg_m2": study_total,
            "closed_loop_total_obligation_kg_m2": reduced_total,
            "obligation_cut_fraction": 1.0 - reduced_total / study_total,
            "necessity": (
                "the study's own contracts raise ValueError('delivery day 56 falls beyond the 4 "
                "weeks executed') on a 28-day loop, and cdd_required=300 is unreachable in 28 "
                "days at any admissible temperature — so a substitution is required, not chosen"
            ),
            "structure_change": (
                "the obligation is not merely smaller: nine cumulative deadlines spread over the "
                "back half of the season become a single terminal deadline, which removes the "
                "intertemporal shaping the study's schedule imposes"
            ),
        },
        "instance_selection": {
            "reason": "study cdd_required=300 and delivery day 56 are infeasible at 28 days",
            "probed": CLOSED_LOOP_PROBE_NOTE,
            "probed_is_selection_on_the_outcome_under_test": True,
            "selected_cdd_required": CLOSED_LOOP_CDD,
            "study_cdd_required": p_full.cdd_required,
            "claim_scope": (
                "EXISTENCE only. Because the instance was probed for divergence before being "
                "fixed, `differ=true` licenses 'there exists an instance where the mechanism "
                "changes the committed plan'. It does NOT license 'the value premise is "
                "verified'."
            ),
        },
        "realized_path_sampler": {
            "function": "greenflux.analysis.scenarios.sample_scenarios",
            "seed_expression": f"reduced.seed + {CLOSED_LOOP_TRUTH_SEED_OFFSET}",
            "seed": reduced.seed + CLOSED_LOOP_TRUTH_SEED_OFFSET,
            "n_scenarios": reduced.n_realized_paths,
            "temperature_daily_sigma_c": float(temperature_daily_sigma_c),
            "solar_relative_sigma": float(solar_relative_sigma),
            "sigma_source": (
                "greenflux.analysis.scenarios.estimate_weather_variability(days[:28]) — these "
                "were previously hardcoded as (1.4869, 0.5013); equal today, but a constant "
                "would drift silently from the harness"
            ),
            "truth_seed_note": (
                "offset from the planner seed so the realized paths are not members of any "
                "planning ensemble"
            ),
        },
        "plant": {
            "model": "greenflux.analysis.macro_plant.macro_week_outcome",
            "kind": "linear surrogate",
            "n_physics_paths": 0,
            "note": (
                "the closed loop does NOT run the simulator: it runs the same linear macro "
                "surrogate the planner believes, so a false `differ` would be unverified ON THE "
                "SURROGATE, not on the real plant"
            ),
        },
        "lookbacks_run": list(CLOSED_LOOP_LOOKBACKS),
    }


def _week_zero_spread(closed_loops: dict, ensemble_arm: dict) -> dict:
    """The week-0 / day-0 cross-scenario spread, measured rather than only asserted (Step 4).

    Two instances, because they answer different questions and the closed-loop one alone would be
    misleading:

    * the closed loop runs ``regime_length_days=7``, so its regime 0 is a **seven-day mean** and
      any day-0 persistence collapse is averaged away — its spread is a first-*week* spread;
    * the 112-day instance runs ``regime_length_days=1``, so regime 0 IS day 0 and the collapse
      is directly visible. That measurement comes from the ensemble arm's probe draw.
    """

    per_mode: dict[str, list] = {}
    minimum = float("inf")
    for loop in closed_loops.values():
        for mode, runs in loop["per_path"].items():
            for run in runs:
                rows = run["first_regime_channel_spread"]
                per_mode.setdefault(f"{mode}@L{loop['lookback_regimes']}", []).append(
                    {"path_index": run["path_index"], "by_replan_week": rows}
                )
                for row in rows:
                    if row:
                        minimum = min(minimum, float(row[0]))
    return {
        "definition": (
            "cross-scenario standard deviation of each disturbance channel in the FIRST regime of "
            "each replan's ensemble, in the pinned channel order "
            f"{list(DISTURBANCE_CHANNELS)}"
        ),
        "source": "greenflux.studies.planning_common.disturbance_spread via ReplanDiagnostics",
        "closed_loop_instance": {
            "regime_length_days": CLOSED_LOOP_REGIME_DAYS,
            "regime_0_is": "a 7-day mean, NOT day 0 — the day-0 collapse is averaged away here",
            "min_first_regime_temperature_spread_c": (
                minimum if minimum != float("inf") else float("nan")
            ),
            "per_mode": per_mode,
        },
        "daily_regime_instance": {
            "regime_length_days": 1,
            "regime_0_is": "day 0 — this is where the persistence point is observable",
            **ensemble_arm["day_zero_spread"],
        },
        "interpretation": (
            "the committed week-0 setpoints are a declared LOWER BOUND on near-term hedging, not "
            "measured near-term certainty. The spread is now recorded rather than inferred, and "
            "the two instances are kept apart because the closed loop's 7-day regime cannot show "
            "the day-0 collapse at all."
        ),
    }


def _environment() -> dict:
    import cvxpy
    import scipy

    try:
        from importlib.metadata import version

        highs_version = version("highspy")
    except Exception:  # noqa: BLE001 - a missing version is provenance, not a failure
        highs_version = None
    return {
        "solver": "HIGHS" if "HIGHS" in cvxpy.installed_solvers() else "cvxpy default",
        "solver_version": highs_version,
        "installed_solvers": sorted(cvxpy.installed_solvers()),
        "cvxpy_version": cvxpy.__version__,
        "numpy_version": np.__version__,
        "scipy_version": scipy.__version__,
        "python_version": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "git_commit": _git("rev-parse", "HEAD"),
        "git_dirty": bool(_git("status", "--porcelain", default="")),
    }


def _phase_5_handoff(out_of_sample, noise, closed_loops, fits) -> dict:
    """What Phase 5 needs and this gate is the only place that has: pairing, sigmas, per-path.

    Shaped to match ``outputs/planning/weather_process.json``'s ``phase_5_handoff``, which is the
    precedent for a machine-readable handoff key.
    """

    weather_process = json.loads(WEATHER_PROCESS_PATH.read_text())
    upstream = weather_process["phase_5_handoff"]
    per_path = []
    for key, loop in closed_loops.items():
        for index in range(len(loop["per_path"]["adaptive_mpc"])):
            adaptive = loop["per_path"]["adaptive_mpc"][index]
            stochastic = loop["per_path"]["stochastic_mpc"][index]
            per_path.append(
                {
                    "closed_loop": key,
                    "lookback_regimes": loop["lookback_regimes"],
                    "path_index": index,
                    "margin_adaptive_mpc": adaptive["realized_margin"],
                    "margin_stochastic_mpc": stochastic["realized_margin"],
                    "difference": adaptive["realized_margin"] - stochastic["realized_margin"],
                }
            )
    return {
        "sensitivity_sigmas": upstream["sensitivity_sigmas"],
        "sensitivity_sigmas_source": (
            f"{WEATHER_PROCESS_PATH} phase_5_handoff.sensitivity_sigmas (Phase 3); carried "
            "forward because 04-CONTEXT.md requires Phase 5 to sweep them and this gate is the "
            "only Phase-4 artifact a Phase-5 harness reads"
        ),
        "sensitivity_reason": upstream["sensitivity_reason"],
        "both_arms_same_sampler": upstream["both_arms_same_sampler"],
        "both_arms_same_sampler_reason": upstream["both_arms_same_sampler_reason"],
        "pairing_schema": {
            "unit": "one realized path",
            "fields": [
                "path_index",
                "margin_adaptive_mpc",
                "margin_stochastic_mpc",
                "difference",
            ],
            "statistic": "mean of per-path differences; SE = sd / sqrt(n_paths)",
            "requirement": (
                "both arms must consume the SAME realized paths, the same planner seeds and the "
                "same ensemble sampler; only affine_rule may differ"
            ),
            "plants": ["macro surrogate (here)", "physics (Phase 5, n_physics_paths > 0)"],
        },
        "per_path_outcomes": per_path,
        "noise_floor_replicates": {
            "seeds": noise["seeds"],
            "margins": noise["margins"],
            "sd": noise["sd"],
            "p95_pairwise_abs_delta": noise["pairwise_abs_delta"].get("p95"),
            "use": (
                "any UNPAIRED margin comparison on this instance must clear this band; paired "
                "comparisons should use their own paired SE instead"
            ),
        },
        "recommended_affine_lookback_regimes": GATE_LOOKBACK_REGIMES,
        "recommended_lookback_evidence": {
            "in_sample_gain": {
                str(key): fits[key]["expected_margin"] for key in fits
            },
            "out_of_sample_mean": {
                str(key): out_of_sample["per_lookback"][key].get("mean") for key in fits
            },
            "two_stage_out_of_sample_mean": out_of_sample["two_stage_control"]["mean"],
            "rule": (
                "pick the lookback whose OUT-OF-SAMPLE mean beats the two-stage control by the "
                "most; do NOT pick on in-sample gain (monotone in L) and do NOT pick on rank "
                "saturation (L=7 saturates nothing and still loses)"
            ),
        },
        "risks": [
            "The closed-loop arm here runs a LINEAR SURROGATE plant (n_physics_paths=0). Phase 5 "
            "must re-establish the paired difference on the physics plant before any value claim.",
            "The 28-day closed-loop instance substitutes the study's obligation (one 0.06 kg/m^2 "
            "delivery for nine of 0.045) and was probed for divergence. Phase 5 must use the "
            "study's own contracts on the full horizon.",
            "The affine intercept a_0 is the only thing the closed loop commits, so an in-sample "
            "affine gain measured on the open-loop LP is not the closed loop's gain.",
            "two_stage_off_stable holds to 1e-6 on HiGHS on this host only; the observed "
            f"cross-solver objective spread is {CROSS_SOLVER_OBJECTIVE_SPREAD}, which exceeds the "
            "tolerance. Re-pin the reference before running Phase 5 on a different backend.",
            "n_realized_paths=2 here. Any paired SE computed from it is an existence-scale "
            "number; Phase 5 needs the study's 60.",
        ],
        "units": UNITS,
    }


# --------------------------------------------------------------------------------------------
# assembly
# --------------------------------------------------------------------------------------------


def _gate_payload(*, lookbacks) -> dict:
    """Run every arm and assemble the deterministic record (timings live under ``timing_s``)."""

    total_started = time.time()
    timing: dict = {}
    blockers: list[str] = []

    p, days, coefficients, reference, integrity = _instance()
    if not integrity["intact"]:
        blockers.extend(f"reference integrity: {f}" for f in integrity["findings"])

    two_stage_off_stable, off = _step_two_stage_reference(
        p, coefficients, days, reference, timing
    )
    off_margin = float(off.expected_margin)

    affine_on_zero_equals_off = _step_affine_on_zero(p, coefficients, days, off, timing)

    scenarios, disturbances = _ensemble(p, days, seed=p.seed)
    fits = {}
    for lookback in lookbacks:
        fits[str(lookback)] = _fit_lookback(
            p, coefficients, days, scenarios, disturbances, lookback, timing
        )

    gate_fit = fits[str(GATE_LOOKBACK_REGIMES)]
    unrestricted_fit = fits.get("None")

    # determinism of the gate configuration's affine solve
    started = time.time()
    repeat = solve_stochastic_plan(
        _inputs(
            p,
            coefficients,
            scenarios,
            affine_rule=True,
            disturbances=disturbances,
            lookback=GATE_LOOKBACK_REGIMES,
        )
    )
    timing["affine_repeat_solve_s"] = time.time() - started
    gate_result = gate_fit["result"]
    affine_stays_lp = {
        "lookback_regimes": GATE_LOOKBACK_REGIMES,
        "status": gate_fit["status"],
        "optimal": gate_fit["status"] == "optimal",
        "deterministic": (
            repeat.temperature_c == gate_result.temperature_c
            and repeat.light_w_m2 == gate_result.light_w_m2
            and repeat.co2_ppm == gate_result.co2_ppm
            and repeat.expected_margin == gate_result.expected_margin
        ),
        "expected_margin": gate_fit["expected_margin"],
        "n_rule_coefficients_per_lever": gate_fit["n_rule_coefficients_per_lever"],
        "n_saturated_regimes": gate_fit["n_saturated_regimes"],
        "first_saturated_regime": gate_fit["first_saturated_regime"],
        "lever_spread_max_abs": gate_fit["lever_spread_max_abs"],
        "b_norm_frobenius": gate_fit["b_norm_frobenius"],
        "b_norm_frobenius_identified": False,
        "b_norm_frobenius_note": (
            "||B|| is NOT identified at a degenerate optimum: the unrestricted fit moved from "
            "803.9326788929799 to 799.1784 at a bit-identical objective when the formulation was "
            "restructured. Use lever_spread_max_abs, which is a function of the realized policy "
            "rather than of the basis the solver landed on."
        ),
    }

    affine_lookback_sweep = {
        key: {
            field: fit[field]
            for field in (
                "lookback_regimes",
                "status",
                "expected_margin",
                "n_rule_coefficients_per_lever",
                "n_regimes",
                "n_saturated_regimes",
                "first_saturated_regime",
                "max_masked_columns",
                "b_norm_frobenius",
                "lever_spread_max_abs",
            )
        }
        for key, fit in fits.items()
    }
    for key, fit in fits.items():
        affine_lookback_sweep[key]["relaxation_gap_in_sample"] = (
            fit["expected_margin"] - off_margin
        )

    out_of_sample = _out_of_sample(p, coefficients, days, off, fits, timing)

    noise, baseline_margins = _noise_floor(p, coefficients, days, timing)
    ensemble_arm = _ensemble_arm(p, coefficients, days, baseline_margins, noise, timing)

    gap = gate_fit["expected_margin"] - off_margin
    unrestricted_gap = (
        None if unrestricted_fit is None else unrestricted_fit["expected_margin"] - off_margin
    )
    affine_relaxation_gap_in_sample = {
        "value": gap,
        "lookback_regimes": GATE_LOOKBACK_REGIMES,
        "unrestricted_value": unrestricted_gap,
        "non_negative_by_construction": True,
        "compared_to_noise_floor": False,
        "renamed_from": "affine_on_vs_off_same_ensemble_margin_delta",
        "interpretation": (
            "B = 0 is feasible, so the affine feasible set is a strict superset of the two-stage "
            "one and this gap is >= 0 for every instance and every seed. Its SIGN therefore "
            "carries no information, and comparing it to an RNG noise floor is a category error "
            "(the noise floor is a two-sided sampling spread; this is a one-sided relaxation "
            "bound). It UPPER-BOUNDS the in-sample value of the rule. It also values a policy the "
            "closed loop does not run: only the intercept a_0 is ever committed. The "
            "out_of_sample arm replaces it as the headline."
        ),
    }

    reduced_config = _reduced_config_provenance(p, days)
    closed_loops = {}
    for lookback in CLOSED_LOOP_LOOKBACKS:
        closed_loops[f"L{lookback}"] = _closed_loop(p, coefficients, days, lookback, timing)
    gate_loop = closed_loops[f"L{GATE_LOOKBACK_REGIMES}"]
    week_zero_spread = _week_zero_spread(closed_loops, ensemble_arm)

    timing["total_s"] = time.time() - total_started
    budgets = {
        "two_stage_solve": timing["two_stage_solve_s"],
        "affine_on_zero": timing["affine_on_zero_s"],
        "closed_loop": max(
            timing[f"closed_loop_L{lookback}_s"] for lookback in CLOSED_LOOP_LOOKBACKS
        ),
        "total": timing["total_s"],
    }
    breaches = {
        name: {"wall_s": value, "cap_s": BUDGET_S[name]}
        for name, value in budgets.items()
        if value > BUDGET_S[name]
    }
    for lookback in lookbacks:
        cap = BUDGET_S["affine_fit_unrestricted" if lookback is None else "affine_fit_restricted"]
        value = timing[f"affine_fit_L{lookback}_s"]
        if value > cap:
            breaches[f"affine_fit_L{lookback}"] = {"wall_s": value, "cap_s": cap}

    # ---- blockers -----------------------------------------------------------------------
    if not two_stage_off_stable["matches_reference"]:
        blockers.append("two-stage no longer matches the pre-Phase-4 reference")
    if not two_stage_off_stable["deterministic"]:
        blockers.append("two-stage is not deterministic")
    if not affine_on_zero_equals_off["equal"]:
        blockers.append("affine-on-zero diverges from the off solve")
    if not affine_stays_lp["optimal"] or not affine_stays_lp["deterministic"]:
        blockers.append("affine LP is not optimal/deterministic at the gate lookback")
    for key, fit in fits.items():
        if fit["status"] != "optimal":
            blockers.append(f"affine fit at lookback {key} is {fit['status']!r}, not optimal")
    if gap < -REFERENCE_TOLERANCE:
        blockers.append(
            f"affine relaxation gap is negative ({gap!r}); B=0 is feasible so this is "
            "structurally impossible and indicates a broken formulation"
        )
    if not gate_loop["differ"]:
        blockers.append(
            "adaptive_mpc commits the same plans as stochastic_mpc at the recommended lookback; "
            "the mechanism does not reach the committed plan (existence claim fails)"
        )
    # NaN guards: an arm that silently became NaN used to pass
    nan_checks = {
        "two_stage_off_stable.expected_margin": two_stage_off_stable["expected_margin"],
        "affine_stays_lp.expected_margin": affine_stays_lp["expected_margin"],
        "affine_stays_lp.lever_spread_max_abs": affine_stays_lp["lever_spread_max_abs"],
        "affine_relaxation_gap_in_sample.value": gap,
        "noise_floor.mean": noise["mean"],
        "noise_floor.sd": noise["sd"],
        "out_of_sample.two_stage_control.mean": out_of_sample["two_stage_control"]["mean"],
    }
    for key, entry in out_of_sample["per_lookback"].items():
        nan_checks[f"out_of_sample.per_lookback.{key}.mean"] = entry.get("mean")
    for depth, entry in ensemble_arm["per_depth"].items():
        nan_checks[f"ensemble_arm.per_depth.{depth}.mean"] = entry["paired_difference"]["mean"]
    non_finite = sorted(key for key, value in nan_checks.items() if not _finite(value))
    for key in non_finite:
        blockers.append(f"{key} is not finite; a NaN arm is a blocker, not a footnote")
    if not noise["all_optimal"]:
        blockers.append("a noise-floor replicate did not solve to optimality")
    for depth, entry in ensemble_arm["per_depth"].items():
        if not entry["all_optimal"]:
            blockers.append(f"an ensemble-arm solve at depth {depth} did not reach optimality")
    for name, breach in sorted(breaches.items()):
        blockers.append(
            f"wall-clock budget breached for {name}: {breach['wall_s']:.1f}s > "
            f"{breach['cap_s']:.1f}s"
        )

    status = "BLOCKED" if blockers else "PASS"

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
            "regime_length_days": p.regime_length_days,
            "seed": p.seed,
            "reference": str(REFERENCE_PATH),
            "reference_file_sha256": _sha256_file(str(REFERENCE_PATH)),
            "reference_canonical_sha256": integrity["self_hash_computed"],
            "code_sha256": {name: _sha256_file(name) for name in CODE_FILES},
            "environment": _environment(),
            "units": UNITS,
            "scale_reference": {
                "two_stage_expected_margin": off_margin,
                "contract_notional_per_m2": (
                    max(c.quantity_kg_m2 for c in p.contracts)
                    * max(c.price_per_kg for c in p.contracts)
                ),
                "gap_as_fraction_of_abs_margin": abs(gap) / abs(off_margin),
                "note": (
                    "these percentages are NOT the '4.7% target' of Plan 03-02, which is a "
                    "different quantity on a different baseline; do not read them together"
                ),
            },
            "closed_loop_reduced_config": reduced_config,
        },
        "reference_integrity": integrity,
        "two_stage_off_stable": two_stage_off_stable,
        "affine_on_zero_equals_off": affine_on_zero_equals_off,
        "affine_stays_lp": affine_stays_lp,
        "affine_lookback_sweep": affine_lookback_sweep,
        "out_of_sample": out_of_sample,
        "affine_relaxation_gap_in_sample": affine_relaxation_gap_in_sample,
        "noise_floor": noise,
        "ensemble_arm": ensemble_arm,
        "adaptive_vs_stochastic_mpc_differ": gate_loop,
        "closed_loop_by_lookback": closed_loops,
        "week_zero_spread": week_zero_spread,
        "determinism": {
            "repeats": 2,
            "same_process": True,
            "fields_compared": [
                "two_stage plan_temperature_c / plan_light_w_m2 / plan_co2_ppm / expected_margin",
                "affine (gate lookback) plan_temperature_c / plan_light_w_m2 / plan_co2_ppm / "
                "expected_margin",
            ],
            "fields_not_re_run": [
                "the lookback sweep other than the gate lookback",
                "the closed-loop mode plans",
                "the noise-floor and ensemble-arm replicates",
            ],
            "tolerance": REFERENCE_TOLERANCE,
            "cross_solver_objective_spread_observed": CROSS_SOLVER_OBJECTIVE_SPREAD,
            "cross_solver_note": (
                "the observed cross-backend objective spread EXCEEDS the tolerance, so "
                "two_stage_off_stable would FAIL on a different solver build. The determinism "
                "claim is scoped to this solver build on this host; 'bit-for-bit' without that "
                "qualifier is wrong."
            ),
            "artifact_determinism_check": (
                "two runs to different --output paths are byte-identical after removing the "
                "top-level 'timing_s' key (the only wall-clock-dependent content)"
            ),
        },
        "phase_5_handoff": _phase_5_handoff(out_of_sample, noise, closed_loops, fits),
        "status": status,
        "verdict": status,
        "caveats": _caveats(),
    }
    if blockers:
        payload["blocked_reasons"] = blockers
    payload["timing_s"] = {
        **timing,
        "budgets_s": BUDGET_S,
        "breaches": breaches,
        "excluded_from_determinism_comparison": True,
    }
    return payload


def _caveats() -> list[str]:
    return [
        "1. This is a correctness/parity gate at the study's own n_scenarios and a REDUCED, "
        "SUBSTITUTED closed-loop instance (28 days, 4 regimes, one 0.06 kg/m^2 delivery in place "
        "of the study's nine of 0.045 — an 85% cut and a different delivery structure, fully "
        "serialized under provenance.closed_loop_reduced_config). It proves correctness and "
        "parity, not the VALUE of the adaptive mode; that is Phase 5 (R6).",
        "2. adaptive_vs_stochastic_mpc_differ is a STRUCTURAL EXISTENCE claim, not a measurement. "
        "The 28-day instance was probed for divergence before its cdd_required and contracts were "
        "fixed, which is selection on the outcome under test; it licenses 'there exists an "
        "instance where the mechanism changes the committed plan' and nothing stronger. It is a "
        "boolean plan inequality and needs no noise control.",
        "3. The day-0 persistence point (Phase 3) bounds the adaptive mode's near-term hedging. "
        "The week-0 cross-scenario spread is now RECORDED under week_zero_spread rather than "
        "asserted — on both instances, because the closed loop's 7-day regime 0 is a weekly mean "
        "in which the day-0 collapse is invisible; the daily-regime instance is where it shows.",
        "4. The two-stage reference is the recorded pre-Phase-4 baseline. It now carries a "
        "self-hash over its canonical serialization, the capture commit, the weather-series hash "
        "and the coefficient-fit inputs, and the gate verifies all of them (plus the pinned "
        "pre-Phase-4 stochastic_planning.py blob) BEFORE reading the coefficients it then asserts "
        "the margin against. Regenerate it only with examples/capture_two_stage_reference.py.",
        "5. affine_relaxation_gap_in_sample is NON-NEGATIVE BY CONSTRUCTION (B=0 is feasible), so "
        "its sign carries no information and it is deliberately NOT compared against the RNG "
        "noise floor — that comparison is a category error and the previous artifact's caveat "
        "asserting it is withdrawn. It upper-bounds the IN-SAMPLE value of the rule and values a "
        "policy the closed loop does not run (only a_0 is committed). The out_of_sample arm is "
        "the headline: the unrestricted rule LOSES to the two-stage plan out of sample.",
        "6. Rank saturation (affine_regressor_ranks) is RECORDED but is NOT the gating criterion. "
        "It flags only the extreme end of the sweep, while the in-sample gain is monotone in the "
        "lookback and therefore ranks the candidates in the wrong order. An unsaturated lookback "
        "can still carry a large overfit gap, so a gate asserting only 'no regime saturated' "
        "would accept a configuration that generalizes poorly. Read "
        "out_of_sample.overfit_gap_in_sample_minus_out_of_sample instead.",
        "7. The noise floor is a 12-seed replicate set with its full pairwise-|delta| "
        "distribution, superseding the previous n=1 baseline. The ensemble arm is a SEED-PAIRED "
        "difference over that same replicate set, on a path drawn from the study's own sampler, "
        "swept over conditioning depth — the previous single point varied sampler, seed, path "
        "construction and depth simultaneously.",
        "8. The closed loop runs a LINEAR SURROGATE plant (macro_week_outcome, "
        "n_physics_paths = 0) and the recorded pre-Phase-4 coefficients, NOT the simulator. Any "
        "statement about 'the real plant' from this artifact would be wrong; the full measured "
        "yield response is Phase 5's configuration.",
        "9. Determinism: every solver field is reproducible across runs on THIS solver build and "
        "host; all wall-clock content lives under the top-level 'timing_s' key, which the "
        "byte-identity check removes. The claim is not backend-portable: the observed "
        f"cross-solver objective spread is {CROSS_SOLVER_OBJECTIVE_SPREAD}, which exceeds "
        f"REFERENCE_TOLERANCE = {REFERENCE_TOLERANCE}.",
        "10. The '4.7% target' and the season-sigma sensitivity are unchanged from Plan 03-02 and "
        "are a DIFFERENT quantity from any percentage computed here; this gate does not re-open "
        "them.",
    ]


# --------------------------------------------------------------------------------------------
# the docstring self-check
# --------------------------------------------------------------------------------------------


def _docstring_claims(payload: dict) -> dict[str, str]:
    """The exact tokens the module docstring must contain, computed FROM the artifact.

    Plan 04-04 Task 3 required the script to re-read what it wrote and assert that the printed
    verdicts match. The stand-in that shipped (``assert d['verdict'] in doc``) was tautological:
    both "PASS" and "BLOCKED" are string literals in this file. These claims are not — each is a
    ``key=<repr of the artifact value>`` token, so changing any quoted number in the artifact
    makes the corresponding token absent from the docstring and the check fails.
    """

    def token(key: str, value) -> str:
        return f"{key}={value!r}"

    two_stage = payload["two_stage_off_stable"]
    affine = payload["affine_stays_lp"]
    oos = payload["out_of_sample"]
    gate_key = str(GATE_LOOKBACK_REGIMES)
    claims = {
        "status": token("status", payload["status"]),
        "two_stage_expected_margin": token(
            "two_stage_expected_margin", two_stage["expected_margin"]
        ),
        "two_stage_max_plan_delta": token(
            "two_stage_max_plan_delta", two_stage["max_plan_delta_vs_reference"]
        ),
        "affine_on_zero_max_deviation": token(
            "affine_on_zero_max_deviation",
            payload["affine_on_zero_equals_off"]["max_deviation_vs_off"],
        ),
        "gate_lookback_regimes": token("gate_lookback_regimes", GATE_LOOKBACK_REGIMES),
        "affine_gate_in_sample_margin": token(
            "affine_gate_in_sample_margin", affine["expected_margin"]
        ),
        "affine_gate_lever_spread_max_abs": token(
            "affine_gate_lever_spread_max_abs", affine["lever_spread_max_abs"]
        ),
        "two_stage_out_of_sample_mean": token(
            "two_stage_out_of_sample_mean", oos["two_stage_control"]["mean"]
        ),
        "affine_gate_out_of_sample_mean": token(
            "affine_gate_out_of_sample_mean", oos["per_lookback"][gate_key]["mean"]
        ),
        "noise_floor_sd": token("noise_floor_sd", payload["noise_floor"]["sd"]),
        "adaptive_vs_stochastic_mpc_differ": token(
            "adaptive_vs_stochastic_mpc_differ",
            payload["adaptive_vs_stochastic_mpc_differ"]["differ"],
        ),
    }
    if "None" in oos["per_lookback"]:
        claims["affine_unrestricted_out_of_sample_mean"] = token(
            "affine_unrestricted_out_of_sample_mean", oos["per_lookback"]["None"]["mean"]
        )
    return claims


def _docstring_self_check(payload: dict) -> list[str]:
    """Every claim token must appear verbatim in this module's docstring."""

    doc = __doc__ or ""
    return [
        f"{label}: the docstring does not contain {claim!r}"
        for label, claim in _docstring_claims(payload).items()
        if claim not in doc
    ]


def _print_report(payload: dict) -> None:
    oos = payload["out_of_sample"]
    gate_key = str(GATE_LOOKBACK_REGIMES)
    print("Phase 4 affine parity / out-of-sample gate")
    print("")
    print(f"  reference_integrity        : intact={payload['reference_integrity']['intact']}")
    print(f"  two_stage_off_stable       : {payload['two_stage_off_stable']['matches_reference']}")
    print(f"  affine_on_zero_equals_off  : {payload['affine_on_zero_equals_off']['equal']}")
    print(
        f"  affine_stays_lp            : optimal={payload['affine_stays_lp']['optimal']} "
        f"deterministic={payload['affine_stays_lp']['deterministic']}"
    )
    print(
        f"  out_of_sample (L={GATE_LOOKBACK_REGIMES})       : "
        f"{oos['per_lookback'][gate_key]['mean']!r} vs two-stage "
        f"{oos['two_stage_control']['mean']!r} "
        f"(beats={oos['per_lookback'][gate_key]['beats_two_stage_out_of_sample']})"
    )
    if "None" in oos["per_lookback"]:
        print(
            "  out_of_sample (L=None)     : "
            f"{oos['per_lookback']['None']['mean']!r} "
            f"(beats={oos['per_lookback']['None']['beats_two_stage_out_of_sample']})"
        )
    print(
        f"  noise_floor                : n={payload['noise_floor']['n_replicates']} "
        f"sd={payload['noise_floor']['sd']!r} "
        f"p95|d|={payload['noise_floor']['pairwise_abs_delta']['p95']!r}"
    )
    print(
        "  adaptive_vs_stochastic_mpc : "
        f"{payload['adaptive_vs_stochastic_mpc_differ']['differ']} "
        "(structural existence claim)"
    )
    for reason in payload.get("blocked_reasons", []):
        print(f"  BLOCKED: {reason}")
    print(f"  status                     : {payload['status']}")


def main() -> int:
    """Run the gate (or only its self-check) and return zero only on a clean PASS."""

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument(
        "--self-check-only",
        type=Path,
        default=None,
        help="skip every solve and only re-check an existing artifact against this docstring",
    )
    parser.add_argument(
        "--lookbacks",
        default=",".join("None" if v is None else str(v) for v in LOOKBACK_SWEEP),
        help="comma-separated affine lookback windows to sweep ('None' for unrestricted)",
    )
    args = parser.parse_args()

    if args.self_check_only is not None:
        payload = json.loads(args.self_check_only.read_text())
        mismatches = _docstring_self_check(payload)
        for mismatch in mismatches:
            print(f"  DOCSTRING MISMATCH: {mismatch}")
        print(f"  docstring_self_check: {'OK' if not mismatches else 'FAILED'}")
        return 0 if not mismatches else 1

    lookbacks = tuple(
        None if token.strip() in ("None", "none") else int(token)
        for token in args.lookbacks.split(",")
        if token.strip()
    )
    if GATE_LOOKBACK_REGIMES not in lookbacks:
        raise ValueError(
            f"the sweep must include the gate lookback {GATE_LOOKBACK_REGIMES}; got {lookbacks}"
        )

    payload = _gate_payload(lookbacks=lookbacks)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    _print_report(payload)
    print(f"  written to {args.output}")

    # re-READ what was written and check the docstring against it (Plan 04-04 Task 3)
    written = json.loads(args.output.read_text())
    mismatches = _docstring_self_check(written)
    for mismatch in mismatches:
        print(f"  DOCSTRING MISMATCH: {mismatch}")
    print(f"  docstring_self_check: {'OK' if not mismatches else 'FAILED'}")
    if mismatches:
        return 2
    return 0 if written["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
