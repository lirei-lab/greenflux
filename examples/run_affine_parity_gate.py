"""Phase 4 parity, determinism and out-of-sample gate for the affine decision-rule branch.

RESULT
------
**PASS** — the two-stage path reproduces its verified pre-Phase-4 reference across all 112
regimes, the affine-on-zero solve equals the off solve exactly, the affine LP stays optimal and
deterministic, the recommended (short-lookback) rule beats the two-stage plan out of sample by a
margin that clears its own confidence interval, and the shipped ``adaptive_mpc`` branch commits
different plans from ``stochastic_mpc`` in a closed loop. Every scalar below is re-read from the
written artifact and compared against this block by ``_docstring_self_check``; a stale number
here fails the run with exit code 2.

    status='PASS'

    Parity (R4/R5)
      two_stage_expected_margin=-22.820502837750922    two_stage_max_plan_delta=0.0
      affine_on_zero_max_deviation=0.0                 (unrestricted B, 18648 coefficients/lever)

    The affine rule, at the recommended window
      gate_lookback_regimes=2       recommended_lookback_regimes_derived=2
      affine_gate_in_sample_margin=-21.189068915924665
      affine_gate_lever_spread_max_abs=87.01448156452832   (identified; ||B|| is not)
      The recommendation is DERIVED from the out-of-sample ranking, not hardcoded; the gate
      blocks if the derived winner stops being the constant the rest of the file is built around.

    Out of sample — the headline, and the reason the unrestricted rule is not the answer
      out_of_sample_n_ensembles=12                         (was 3; n=3 could not carry the claim)
      two_stage_out_of_sample_mean=-22.701090242561076     (control: the two-stage plan, pinned)
      affine_gate_out_of_sample_mean=-21.312699986919085
      affine_gate_paired_vs_two_stage=1.3883902556419867   t=16.18, p=5.1e-09
      affine_gate_paired_ci95_low=1.1995234831863444       (95% CI [+1.200, +1.577])
      affine_unrestricted_out_of_sample_mean=-23.161833292830888   -> LOSES to the control
      The unrestricted rule has the LARGEST in-sample gain and the WORST out-of-sample score.
      In-sample gain is monotone in the lookback, so it ranks the candidates backwards. Rank
      saturation does not rescue the ranking either: lookback 7 saturates no regime yet carries
      an overfit gap of ~1.03 against lookback 2's ~0.12. Verdicts are three-way at 2 SE:
      L=1/2/7 beat the control, L=None loses, and
      lookbacks_indistinguishable_from_two_stage=['14'] is NOT separated in either direction —
      the previous n=3 arm called it a loser on -0.20 +/- 0.22. The winner is separated from its
      runner-up (L=2 vs L=1: +0.177, t=4.54), but it was SELECTED on these same ensembles, so
      that advantage is an upper bound.

    Controls
      noise_floor_sd=0.5854642067256912   (12 replicate sampler seeds; max pairwise |delta| 2.138)
      The in-sample affine gap is NON-NEGATIVE BY CONSTRUCTION and is deliberately NOT compared
      against that floor.

    The ensemble arm — what it measures is not what it was labelled
      ensemble_arm_n_conditioning_paths=12
      ensemble_depth1_between_path_mean=0.48496874623250336
      ensemble_depth28_between_path_mean=0.6432714230797457
      ensemble_depth28_between_path_se=0.49821749709330515   (t=1.29: NOT separable from zero)
      The effect is a property of the drawn conditioning PATH, so the path is what must be
      replicated; the previous single-path arm understated the SE by 2.5-3.7x here (the factor
      falls as paths are added, so it is not a constant). The ensemble always
      re-forecasts all 112 days, so the arm measures a season-offset shift re-priced through
      heating, not conditioning on a fraction of the horizon. Sign follows each path's own
      anomaly: 7 of 12 paths reverse sign across the depth sweep, listed in
      ensemble_paths_reversing_sign_across_depths=['10', '2', '3', '424242', '7', '8', '9'] —
      including the one path the previous artifact ran, whose +0.313 -> -1.943 reversal it never
      mentioned anywhere. Depth 0 is the one-factor control: exactly 0.0 on all 12 seeds.

    Closed loop (reduced, SUBSTITUTED instance — see provenance.closed_loop_reduced_config)
      adaptive_vs_stochastic_mpc_differ=True   structural existence claim, 3 independent weeks
      per path. But closed_loop_paired_abs_mean_over_se=0.491004592063616 — the committed plans
      differ while the realized outcomes do NOT measurably differ (0.12% of the margin, opposite
      signs on the two paths). This arm establishes mechanism reach, not outcome effect.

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
import math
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

#: SHA-256 of the study instance this gate's numbers were produced from. ``STUDY_PATH`` is
#: GITIGNORED (`.gitignore:66`), as is ``data/raw``, so ``git diff`` cannot detect a substituted
#: configuration: the seed, ``n_scenarios``, ``cdd_required``, the nine contracts, the lever
#: bounds and ``tie_break_weight`` all live in an untracked file. This pin is the only real guard,
#: and it is BLOCKED on exactly as ``days_sha256_ok`` is (Phase 4 review, open item 1). Re-pin it
#: only together with a re-run of the whole gate.
STUDY_SHA256 = "34b735f3af4b705644cc72b830c2b57d791a932cf77ba6ccfb9defcc13fdeb59"

#: Objective spread observed across cvxpy backends on this instance. It EXCEEDS
#: ``REFERENCE_TOLERANCE``, so ``two_stage_off_stable`` would fail on a different solver build:
#: the determinism claim is scoped to HiGHS on this host, and is recorded as such rather than
#: being described as "bit-for-bit" without qualification.
CROSS_SOLVER_OBJECTIVE_SPREAD = 1.9e-6

#: Lookback windows swept for the affine rule. ``None`` is the unrestricted rule the phase
#: shipped; it is kept because it is the *evidence* for restricting, not because it is a
#: candidate configuration.
LOOKBACK_SWEEP: tuple[int | None, ...] = (None, 1, 2, 7, 14)

#: The configuration the gate FITS, closed-loops and quotes. It is not, on its own, the
#: recommendation: ``out_of_sample.recommended_lookback_regimes`` is DERIVED from the measured
#: out-of-sample ranking, and the gate BLOCKS when the derived winner is not this constant. A
#: hardcoded recommendation that could silently outlive its evidence was review-cycle-3 G3.
GATE_LOOKBACK_REGIMES = 2

#: Fresh sampler seeds for the out-of-sample arm. The policy is FITTED on ``p.seed`` and then
#: pinned; these draw the ensembles it is SCORED on. Twelve, not the three the previous artifact
#: carried: at n=3 the headline paired advantage had a 95% CI of [+0.10, +2.26] and the arm named
#: L=14 a "loser" on a difference it could not separate from zero (review cycle 3, G4).
OUT_OF_SAMPLE_SEEDS = tuple(10007 + 10_000 * i for i in range(12))

#: Paired |mean| must exceed this many standard errors before the arm will call a lookback a
#: winner or a loser; anything inside the band is reported as INDISTINGUISHABLE rather than being
#: assigned a side by the sign of a noisy mean.
SIGNIFICANCE_SE_MULTIPLE = 2.0

#: Largest overfit gap (in-sample minus out-of-sample margin) tolerated at the gate lookback.
#: Generous against the measured ~0.06 and comfortably below the ~1.06 the long lookbacks carry,
#: so it blocks a regression into the overfitting regime without tripping on sampling noise.
MAX_OVERFIT_GAP_AT_GATE_LOOKBACK = 0.5

#: Sampler seeds for the RNG noise floor. Twelve replicates, not the single pair the previous
#: artifact promoted to a decision threshold: the pairwise |delta| distribution has a long upper
#: tail and one draw cannot see it.
NOISE_FLOOR_SEEDS = (7, 1006, 1, 2, 3, 4, 5, 6, 8, 9, 10, 11)

#: Conditioning depths (days advanced) for the ensemble arm. Depth 0 is the ONE-FACTOR CONTROL:
#: at the prior state the conditioned sampler must reproduce the incumbent margin exactly, which
#: turns the arm's "only the sampler and the depth differ" assertion into evidence (G8).
CONDITIONING_DEPTHS_DAYS = (0, 1, 28, 56)

#: Realized paths the ensemble arm conditions on. The effect is a property of the SINGLE drawn
#: path — its season anomaly — so replicating only the ensemble seed measures the wrong unit and
#: understates the uncertainty by 3-5x (review cycle 3, G1). Twelve paths; the first six are the
#: reviewer's draws, kept so their per-path numbers can be checked against this artifact.
CONDITIONING_PATH_SEEDS = (424_242, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11)

#: Paths used for the depth-0 path-invariance check. At depth 0 no realized day has been
#: observed, so ``conditioned_state_at_week`` returns the prior state for EVERY path and the draw
#: cannot depend on which path was passed. Two paths are run to verify that rather than assert it.
DEPTH_ZERO_INVARIANCE_PATHS = 2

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
    # the two arms review cycle 3 widened: out-of-sample 3 -> 12 seeds, ensemble arm 1 -> 12
    # conditioning paths x 4 depths. Both are now the gate's dominant cost and both were
    # previously uncapped, so a tractability regression in either was invisible.
    "out_of_sample": 120.0,
    "ensemble_arm": 720.0,
    "total": 1800.0,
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

#: Marker written into every block that reports a margin, naming which of the two incompatible
#: margin definitions applies. A single ``units.margin`` entry described the open-loop objective
#: while the closed-loop blocks in the same artifact reported a settlement-inclusive quantity of
#: the opposite sign, so a consumer reading the unit once would combine them (review cycle 3, G6).
OPEN_LOOP_MARGIN_UNIT = "margin_open_loop_112d"
CLOSED_LOOP_MARGIN_UNIT = "margin_closed_loop_28d"

UNITS = {
    OPEN_LOOP_MARGIN_UNIT: (
        "currency/m^2 over the 112-day horizon under the study's 'cost_and_penalty' objective: "
        "resource cost + off-take penalty, NO revenue term, hence NEGATIVE. Prices are in "
        "studies/offtake_two_layer/study.json. Applies to: two_stage_off_stable.expected_margin, "
        "affine_stays_lp.expected_margin, affine_lookback_sweep.*, affine_on_zero_equals_off, "
        "affine_relaxation_gap_in_sample, out_of_sample.* (margins, control and paired "
        "differences), noise_floor.*, ensemble_arm.* and "
        "provenance.scale_reference.two_stage_expected_margin."
    ),
    CLOSED_LOOP_MARGIN_UNIT: (
        "currency/m^2 over the REDUCED, SUBSTITUTED 28-day closed-loop instance under the "
        "study's settlement: revenue - resource_cost - penalty, hence POSITIVE. This is a "
        "DIFFERENT quantity from " + OPEN_LOOP_MARGIN_UNIT + " — it contains a revenue term, it "
        "is a different sign, and it is a different horizon and obligation (see "
        "provenance.closed_loop_reduced_config). Applies to: "
        "adaptive_vs_stochastic_mpc_differ.per_path[*].realized_margin and "
        ".paired_realized_margin_difference, closed_loop_by_lookback.*, "
        "lookback_effect_on_closed_loop.* and phase_5_handoff.per_path_outcomes.*. Never "
        "aggregate the two."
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


def _git_blob_sha256(commit: str, path: str) -> str | None:
    """SHA-256 of ``path`` as committed at ``commit``, or ``None`` when it cannot be read.

    Hashes the raw bytes ``git show`` emits — ``_git`` strips them, which would silently change
    every digest. Used to show whether the ``git_dirty`` flag is benign for the files this gate
    actually depends on (review cycle 3, G9).
    """

    try:
        blob = subprocess.run(
            ["git", "show", f"{commit}:{path}"], check=True, capture_output=True
        ).stdout
    except Exception:  # noqa: BLE001 - provenance is best-effort, never a hard failure
        return None
    return hashlib.sha256(blob).hexdigest()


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


def _stats(values) -> dict:
    """:func:`_summary` plus the one-sample t statistic, its two-sided p and the 95% CI.

    Every paired comparison in this gate used to ship a bare mean (and sometimes an SE), which is
    what let n=3 differences be written up as findings: the headline advantage's own 95% CI ran
    from +0.10 to +2.26 and a lookback whose |mean| was under one SE was named a loser. A point
    estimate without an interval is not evidence for an ordering, so the interval travels with it.

    ``t``/``p_two_sided``/``ci95_*`` are NaN when the sample has no spread (n < 2, or an exactly
    degenerate sample such as the depth-0 control, where the difference is identically zero and a
    t statistic is 0/0 rather than infinite).
    """

    from scipy import stats as scipy_stats

    payload = _summary(values)
    n = payload["n"]
    sd = payload["sd"]
    degenerate = n < 2 or not np.isfinite(sd) or sd == 0.0
    payload["df"] = n - 1 if n >= 1 else 0
    if degenerate:
        payload["t"] = float("nan")
        payload["p_two_sided"] = float("nan")
        payload["ci95_low"] = float("nan")
        payload["ci95_high"] = float("nan")
        payload["degenerate_sample"] = bool(n >= 2 and sd == 0.0)
        payload["significant_at_2se"] = False
        return payload
    se = payload["se"]
    t_stat = payload["mean"] / se
    half_width = float(scipy_stats.t.ppf(0.975, n - 1)) * se
    payload["t"] = float(t_stat)
    payload["p_two_sided"] = float(2.0 * scipy_stats.t.sf(abs(t_stat), n - 1))
    payload["ci95_low"] = payload["mean"] - half_width
    payload["ci95_high"] = payload["mean"] + half_width
    payload["degenerate_sample"] = False
    payload["significant_at_2se"] = abs(payload["mean"]) > SIGNIFICANCE_SE_MULTIPLE * se
    return payload


def _verdict_vs_control(stats: dict) -> str:
    """``beats`` / ``loses`` / ``indistinguishable`` at :data:`SIGNIFICANCE_SE_MULTIPLE` SE.

    The previous arm classified on the bare SIGN of a three-sample mean, which put L=14 in
    ``lookbacks_losing_to_two_stage_out_of_sample`` on a difference of -0.20 +/- 0.22. A third
    category is the honest shape of the result: some lookbacks are simply not separated.
    """

    mean, se = stats["mean"], stats["se"]
    if not (np.isfinite(mean) and np.isfinite(se)):
        return "undetermined"
    if mean > SIGNIFICANCE_SE_MULTIPLE * se:
        return "beats"
    if mean < -SIGNIFICANCE_SE_MULTIPLE * se:
        return "loses"
    return "indistinguishable"


def _linear_fit(x_values, y_values) -> dict:
    """Pearson correlation and OLS slope of ``y`` on ``x`` (NaN when either side is constant)."""

    x = np.asarray([float(v) for v in x_values], dtype=float)
    y = np.asarray([float(v) for v in y_values], dtype=float)
    if x.size < 2 or np.std(x) == 0.0 or np.std(y) == 0.0:
        return {"n": int(x.size), "correlation": float("nan"), "slope": float("nan")}
    slope, intercept = np.polyfit(x, y, 1)
    return {
        "n": int(x.size),
        "correlation": float(np.corrcoef(x, y)[0, 1]),
        "slope": float(slope),
        "intercept": float(intercept),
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


def _null_for_non_finite(node):
    """Recursively replace non-finite floats with ``None`` so the artifact is VALID JSON.

    ``json.dumps`` emits bare ``NaN`` tokens by default, which CPython reads back happily and
    every other JSON parser rejects — ``JSON.parse`` included. The previous artifact carried 18 of
    them, all of them the ``t`` / ``p_two_sided`` / ``ci95_*`` / ``correlation`` / ``slope``
    statistics of samples the record ALREADY labels ``degenerate_sample: true`` (the depth-0
    control, whose differences are identically zero, so a t statistic is 0/0). This is the Phase 5
    handoff artifact, so a non-Python consumer rejecting it is not a footnote (Phase 4 review,
    open item 2).

    This is a SERIALIZATION step only, applied at the write. Every gate decision — including the
    ``nan_checks`` blockers, which fail the run when an arm the gate reads has gone non-finite —
    is taken on the in-memory payload beforehand, so nulling here cannot launder a NaN past a
    blocker. ``allow_nan=False`` at the write is the belt on those braces: it raises rather than
    emitting an invalid token if anything ever escapes this walk.
    """

    if isinstance(node, float):
        return node if math.isfinite(node) else None
    if isinstance(node, dict):
        return {key: _null_for_non_finite(value) for key, value in node.items()}
    if isinstance(node, (list, tuple)):
        return [_null_for_non_finite(value) for value in node]
    return node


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

    The STUDY instance is hashed here too, against :data:`STUDY_SHA256`. It is gitignored, so a
    substituted obligation or seed would otherwise leave no trace anywhere in the record — the
    weather was hash-guarded and the configuration that prices it was not.
    """

    study_bytes = STUDY_PATH.read_bytes()
    study = json.loads(study_bytes)
    p = PlanningStudyParams.from_mapping(study["params"])
    reference = json.loads(REFERENCE_PATH.read_text())
    integrity = capture.verify_reference_integrity(reference)
    integrity = dict(integrity)
    computed_study_sha = hashlib.sha256(study_bytes).hexdigest()
    integrity["study_sha256_pinned"] = STUDY_SHA256
    integrity["study_sha256_computed"] = computed_study_sha
    integrity["study_sha256_ok"] = computed_study_sha == STUDY_SHA256
    if not integrity["study_sha256_ok"]:
        integrity["findings"] = [
            *integrity["findings"],
            f"the study instance at {STUDY_PATH} does not match the pinned configuration this "
            f"gate's numbers were produced from (pinned {STUDY_SHA256!r}, computed "
            f"{computed_study_sha!r}). The file is gitignored, so nothing else can detect a "
            "substituted obligation, seed or lever bound",
        ]
        integrity["intact"] = False
    project = _resolve_project(PROJECT_ID, projects_root=PROJECTS_ROOT)
    weather = _resolve_weather(project, data_root=DATA_ROOT, forcing_source=p.forcing_source)
    days = tuple(
        aggregate_weather_to_periods(weather, period_days=1.0)[
            p.start_day_offset : p.start_day_offset + p.horizon_days
        ]
    )
    recorded_days_sha = reference.get("forcing", {}).get("days_sha256")
    computed_days_sha = capture.days_sha256(days)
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

    Review cycle 3 changed three things here. The sample is twelve ensembles rather than three,
    because at n=3 the headline advantage's 95% CI ran [+0.10, +2.26] and the arm could not
    separate the winner from the runner-up it was chosen over. Every paired difference now ships
    ``t``, ``p_two_sided`` and a 95% CI, and a lookback is only called a winner or a loser when
    its |mean| clears :data:`SIGNIFICANCE_SE_MULTIPLE` SE — otherwise it is INDISTINGUISHABLE,
    which is what L=14 actually is. And the recommendation is DERIVED from the measured ranking
    instead of being the literal :data:`GATE_LOOKBACK_REGIMES`, so it cannot outlive its evidence.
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
    paired_margins: dict[str, dict[int, float]] = {}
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
            slack[seed] = float(evaluation.min_degree_day_slack)
        paired_margins[key] = margins
        paired = [margins[seed] - control[seed] for seed in OUT_OF_SAMPLE_SEEDS]
        paired_stats = _stats(paired)
        summary = _summary(margins.values())
        clip_summary = {
            channel: _summary([clipping[seed][channel] for seed in OUT_OF_SAMPLE_SEEDS])
            for channel in ("temperature_c", "light_w_m2", "co2_ppm")
        }
        slack_values = [slack[seed] for seed in OUT_OF_SAMPLE_SEEDS]
        per_lookback[key] = {
            "lookback_regimes": fit["lookback_regimes"],
            "margin_unit": OPEN_LOOP_MARGIN_UNIT,
            "statuses": {str(k): v for k, v in statuses.items()},
            "margins": {str(k): v for k, v in margins.items()},
            "mean": summary["mean"],
            "sd": summary["sd"],
            "se": summary["se"],
            "paired_vs_two_stage": paired_stats,
            "verdict_vs_two_stage": _verdict_vs_control(paired_stats),
            "beats_two_stage_out_of_sample": summary["mean"] > control_summary["mean"],
            "beats_two_stage_out_of_sample_note": (
                "a BARE SIGN comparison of two means, kept for continuity. It carries no "
                "significance requirement — read verdict_vs_two_stage, which does."
            ),
            "significantly_beats_two_stage_out_of_sample": (
                _verdict_vs_control(paired_stats) == "beats"
            ),
            "in_sample_minus_out_of_sample": fit["expected_margin"] - summary["mean"],
            "probability_weighted_clipping": clip_summary,
            "min_degree_day_slack": min(slack_values),
            "cdd_constraint_binding": min(slack_values) <= 0.0,
            "min_degree_day_slack_note": (
                "the MINIMUM over the scored ensembles. The previous artifact recorded this "
                "per seed per lookback — 15 identical copies of the same constant, compared "
                "zero times. See out_of_sample.cdd_constraint for why it is constant here."
            ),
        }
    timing["out_of_sample_s"] = time.time() - started

    ranked = sorted(
        (entry for entry in per_lookback.values() if "mean" in entry and _finite(entry["mean"])),
        key=lambda entry: entry["mean"],
        reverse=True,
    )
    winners = [entry for entry in ranked if entry.get("verdict_vs_two_stage") == "beats"]
    best_entry = winners[0] if winners else None
    best = (
        None
        if best_entry is None
        else next(key for key, entry in per_lookback.items() if entry is best_entry)
    )
    beaters = sorted(
        key
        for key, entry in per_lookback.items()
        if entry.get("verdict_vs_two_stage") == "beats"
    )
    losers = sorted(
        key
        for key, entry in per_lookback.items()
        if entry.get("verdict_vs_two_stage") == "loses"
    )
    indistinguishable = sorted(
        key
        for key, entry in per_lookback.items()
        if entry.get("verdict_vs_two_stage") == "indistinguishable"
    )
    overfit_gap = {
        key: entry.get("in_sample_minus_out_of_sample") for key, entry in per_lookback.items()
    }

    # is the recommendation separated from the lookback it was chosen over?
    runner_up = None
    best_vs_runner_up = None
    if best_entry is not None and len(ranked) > 1:
        runner_up_entry = ranked[1]
        runner_up = next(
            key for key, entry in per_lookback.items() if entry is runner_up_entry
        )
        best_vs_runner_up = _stats(
            [
                paired_margins[best][seed] - paired_margins[runner_up][seed]
                for seed in OUT_OF_SAMPLE_SEEDS
            ]
        )

    clip_by_lookback = {
        key: entry["probability_weighted_clipping"]["light_w_m2"]["mean"]
        for key, entry in per_lookback.items()
        if "probability_weighted_clipping" in entry
    }
    clip_vs_gap = _linear_fit(
        [clip_by_lookback[key] for key in clip_by_lookback],
        [overfit_gap[key] for key in clip_by_lookback],
    )
    slack_values_all = [
        entry["min_degree_day_slack"]
        for entry in per_lookback.values()
        if "min_degree_day_slack" in entry
    ]

    return {
        "design": (
            "fit on the study seed, pin (a, B) with evaluate_affine_policy, score on fresh "
            "ensembles drawn at OUT_OF_SAMPLE_SEEDS; the control is the two-stage plan scored on "
            f"the SAME {len(OUT_OF_SAMPLE_SEEDS)} ensembles with evaluate_fixed_plan. Both "
            "scorers carry the same tie_break_weight ramp, so the two sides are on ONE scale — "
            "they were not in the previous artifact, which shifted every affine number by "
            "-0.005819."
        ),
        "fit_seed": p.seed,
        "seeds": list(OUT_OF_SAMPLE_SEEDS),
        "n_scoring_ensembles": len(OUT_OF_SAMPLE_SEEDS),
        "significance_rule": (
            f"|paired mean| > {SIGNIFICANCE_SE_MULTIPLE} x paired SE to be called a winner or a "
            "loser; anything inside that band is reported as 'indistinguishable' rather than "
            "assigned a side by the sign of the mean"
        ),
        "margin_unit": OPEN_LOOP_MARGIN_UNIT,
        "two_stage_control": {
            "margins": {str(k): v for k, v in control.items()},
            "mean": control_summary["mean"],
            "sd": control_summary["sd"],
            "se": control_summary["se"],
            "margin_unit": OPEN_LOOP_MARGIN_UNIT,
        },
        "per_lookback": per_lookback,
        "best_lookback_by_out_of_sample_mean": best,
        "recommended_lookback_regimes": (
            None if best_entry is None else best_entry["lookback_regimes"]
        ),
        "recommended_lookback_source": (
            "DERIVED from best_lookback_by_out_of_sample_mean, not hardcoded. The gate blocks "
            f"when it does not equal GATE_LOOKBACK_REGIMES = {GATE_LOOKBACK_REGIMES}, which is "
            "the value the fits, the closed loop and the docstring are built around; a "
            "recommendation that could silently outlive its evidence was review-cycle-3 G3."
        ),
        "overfit_gap_in_sample_minus_out_of_sample": overfit_gap,
        "lookbacks_beating_two_stage_out_of_sample": beaters,
        "lookbacks_losing_to_two_stage_out_of_sample": losers,
        "lookbacks_indistinguishable_from_two_stage": indistinguishable,
        "runner_up_lookback": runner_up,
        "best_vs_runner_up_paired": best_vs_runner_up,
        "selection_and_estimation_share_the_sample": True,
        "selection_note": (
            f"L={best_entry['lookback_regimes'] if best_entry else None} is SELECTED as "
            "best_lookback_by_out_of_sample_mean on the same ensembles that report its "
            "paired_vs_two_stage, so that advantage is selection-inflated and is an upper bound "
            "on what a held-out estimate would give. best_vs_runner_up_paired is the honest "
            "question — whether the winner is separated from the lookback it was chosen over — "
            "and it is reported with its own CI."
        ),
        "cdd_constraint": {
            "min_degree_day_slack": min(slack_values_all) if slack_values_all else float("nan"),
            "binding": bool(slack_values_all) and min(slack_values_all) <= 0.0,
            "constant_across_the_sweep": (
                len({round(v, 9) for v in slack_values_all}) == 1 if slack_values_all else False
            ),
            "why_constant": (
                "the applied temperature saturates at min_temperature_c = 16 degC against a "
                "base_temperature_c of 10, so every admissible plan accrues 6 degree-days/day and "
                "reaches 336 by day 56 against cdd_required = 300. The constraint is verifiably "
                "INERT on this instance, which is why the slack does not move with the lookback. "
                "It is still blockered: nothing would have noticed it going negative on another "
                "instance."
            ),
        },
        "overfit_mechanism": {
            "definition": (
                "probability-weighted clipping is how much of the affine rule's commanded lever "
                "movement the box constraints had to discard on the scoring ensembles"
            ),
            "mean_light_clipping_w_m2_by_lookback": clip_by_lookback,
            "clipping_vs_overfit_gap": clip_vs_gap,
            "mean_temperature_clipping_c_by_lookback": {
                key: entry["probability_weighted_clipping"]["temperature_c"]["mean"]
                for key, entry in per_lookback.items()
                if "probability_weighted_clipping" in entry
            },
            "lookbacks_clipping_temperature": sorted(
                key
                for key, entry in per_lookback.items()
                if entry.get("probability_weighted_clipping", {})
                .get("temperature_c", {})
                .get("mean", 0.0)
                > 0.0
            ),
            "reading": (
                "the mean light clipping is a near-monotone predictor of the overfit gap across "
                "the sweep (r ~ 0.96 over the five sweep points), and the long lookbacks are the "
                "only ones that clip temperature at all. That is the mechanism the finding text "
                "gestures at: a long lookback buys its in-sample gain by commanding lever "
                "movements that only the FITTING ensemble's disturbances justify, and on a fresh "
                "draw the box constraints throw them away — so the commanded policy and the "
                "realized one diverge exactly where the gain was supposed to come from. Five "
                "sweep points is descriptive, not a fitted model, and clipping is a mechanism "
                "for the gap rather than an independent criterion: it is a function of the same "
                "fit."
            ),
        },
        "finding": (
            "the largest in-sample gain is the worst out-of-sample rule. Against the two-stage "
            f"control, at {SIGNIFICANCE_SE_MULTIPLE} SE the lookbacks that LOSE are {losers}, "
            f"those that BEAT it are {beaters}, and {indistinguishable} are NOT SEPARATED from "
            "it in either direction. The "
            "in-sample gain is monotone in the lookback, so it ranks them in exactly the wrong "
            "order. Rank saturation is not the discriminating criterion either: it flags only the "
            "extreme end, and an unsaturated lookback can still carry a large overfit gap (see "
            "overfit_gap_in_sample_minus_out_of_sample). The out-of-sample arm is what separates "
            "them, and overfit_mechanism names how: lever clipping on the fresh draw."
        ),
        "finding_scope": (
            f"{len(OUT_OF_SAMPLE_SEEDS)} fresh ensembles, ONE fitting seed, ONE instance, and one "
            "linear surrogate. It establishes the DIRECTION of the overfit and the ordering of "
            "the pairs it actually separates — which is stated per lookback in "
            "verdict_vs_two_stage and, for the winner against its runner-up, in "
            "best_vs_runner_up_paired. It does NOT establish a total ordering of the sweep: pairs "
            "whose CIs overlap are not ranked by this arm. It is also not a powered estimate of "
            "any effect size, and because L was selected on these same ensembles the winner's "
            "advantage is selection-inflated (see selection_note)."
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
    """Conditioned vs incumbent ensemble, SAME planner, SAME replicate seeds, over MANY paths.

    What this arm measures, precisely
    ---------------------------------
    For one realized path and one state depth it re-solves the SAME 112-day two-stage LP on an
    ensemble drawn from the Phase-3 weather process instead of the incumbent sampler, seed by
    seed against :func:`_noise_floor`'s replicates, and reports the paired difference.

    It is NOT "the value of observing a quarter of the horizon", and the previous artifact's
    ``n_observed_days`` / ``fraction_of_horizon_observed`` labels said it was.
    ``WeatherProcess.sample_ensemble`` ignores ``state.day_index``: it re-forecasts ALL 112 base
    days — including the ones nominally observed — with ``state.temperature_season_offset_c``
    added to every one of them. The horizon never shortens. What varies with depth is only how
    much of THIS path's season anomaly the shrinkage estimator has resolved, and the recorded
    ``effect_vs_season_offset_shift`` shows the effect tracking that estimate at r ~ +0.8 to +0.9
    with a slope near one margin-unit per degree Celsius. So the honest label is a SEASON-OFFSET
    SHIFT re-priced through heating, and the sign of the effect is the sign of the drawn path's
    anomaly (review cycle 3, G2).

    Why the path is replicated
    --------------------------
    The effect is a property of the single conditioning path, so holding the path fixed and
    replicating only the ensemble seed measures sampler noise, not the effect's uncertainty. The
    previous arm did exactly that and reported SEs 3-5x too small at every depth, while the sign
    of the effect in fact reverses across paths. The HEADLINE is now the between-path statistic;
    the within-path paired SE is retained but demoted and labelled as the diagnostic it is
    (review cycle 3, G1).
    """

    started = time.time()
    process = build_weather_process(p, days)
    paths = {
        seed: _sample_planning_scenarios(days, replace(p, n_scenarios=1), seed=seed)[0]
        for seed in CONDITIONING_PATH_SEEDS
    }
    probe_seed = NOISE_FLOOR_SEEDS[0]
    probe_path_seed = CONDITIONING_PATH_SEEDS[0]
    _incumbent_scenarios, incumbent_disturbances = _ensemble(p, days, seed=probe_seed)
    day_zero_spread = {
        "probe_seed": probe_seed,
        "probe_conditioning_path_seed": probe_path_seed,
        "channels": list(DISTURBANCE_CHANNELS),
        "incumbent_sampler": list(
            disturbance_spread(incumbent_disturbances, n_regimes=p.horizon_days)[0]
        ),
        "conditioned_process_by_depth": {},
    }

    def run_one_path(depth: int, path_seed: int) -> dict:
        path = paths[path_seed]
        state = conditioned_state_at_week(
            process, days, p, week=depth // p.regime_length_days, path=path
        )
        differences = []
        statuses = []
        for seed in NOISE_FLOOR_SEEDS:
            scenarios, treatment_disturbances, conditioned = sample_conditioned_ensemble(
                process, state, days, p, seed=seed, path=path
            )
            if not conditioned:
                raise ValueError("the ensemble arm requires a conditioned draw")
            if seed == probe_seed and path_seed == probe_path_seed:
                day_zero_spread["conditioned_process_by_depth"][str(depth)] = list(
                    disturbance_spread(treatment_disturbances, n_regimes=p.horizon_days)[0]
                )
            result = solve_stochastic_plan(_inputs(p, coefficients, scenarios))
            statuses.append(result.status)
            differences.append(float(result.expected_margin) - baseline_margins[seed])
        return {
            "conditioning_path_seed": path_seed,
            "season_offset_shift_c": float(state.temperature_season_offset_c),
            "within_path_paired_difference": _stats(differences),
            "all_optimal": all(s == "optimal" for s in statuses),
        }

    p95 = noise["pairwise_abs_delta"].get("p95", float("nan"))
    per_depth = {}
    for depth in CONDITIONING_DEPTHS_DAYS:
        # depth 0 is the one-factor control: the state is the prior for every path, so the draw
        # cannot depend on the path. Two paths are run to VERIFY that rather than assume it.
        path_seeds = (
            CONDITIONING_PATH_SEEDS[:DEPTH_ZERO_INVARIANCE_PATHS]
            if depth == 0
            else CONDITIONING_PATH_SEEDS
        )
        rows = [run_one_path(depth, path_seed) for path_seed in path_seeds]
        effects = [row["within_path_paired_difference"]["mean"] for row in rows]
        offsets = [row["season_offset_shift_c"] for row in rows]
        between_path = _stats(effects)
        within_ses = [
            row["within_path_paired_difference"]["se"]
            for row in rows
            if _finite(row["within_path_paired_difference"]["se"])
        ]
        entry = {
            "n_days_advanced": depth,
            "n_conditioning_paths": len(rows),
            "n_replicate_seeds_per_path": len(NOISE_FLOOR_SEEDS),
            "margin_unit": OPEN_LOOP_MARGIN_UNIT,
            "per_path": rows,
            "between_path_effect": between_path,
            "between_path_effect_is_the_headline": True,
            "within_path_paired_se_range": {
                "min": min(within_ses) if within_ses else float("nan"),
                "max": max(within_ses) if within_ses else float("nan"),
                "incumbent_path_se": rows[0]["within_path_paired_difference"]["se"],
                "role": (
                    "DIAGNOSTIC ONLY — it is the precision of one path's estimate, i.e. how well "
                    "the ensemble-seed pairing cancels sampler noise. It is NOT the uncertainty "
                    "of the effect, which lives between paths. The previous artifact reported "
                    "abs_mean_over_paired_se (9.4 / 9.6 / 8.6) as if it were; that field is "
                    "deleted. incumbent_path_se is the SE the previous single-path arm published "
                    "for this depth, reproduced here so the understatement can be read directly."
                ),
            },
            "between_path_se_over_incumbent_within_path_se": (
                between_path["se"] / rows[0]["within_path_paired_difference"]["se"]
                if rows[0]["within_path_paired_difference"]["se"]
                else float("nan")
            ),
            "season_offset_shift_c": {
                "per_path": {
                    str(row["conditioning_path_seed"]): row["season_offset_shift_c"]
                    for row in rows
                },
                **{
                    key: value
                    for key, value in _summary(offsets).items()
                    if key in ("mean", "min", "max")
                },
                "definition": (
                    "state.temperature_season_offset_c after advancing the process through "
                    f"{depth} realized days of this path — the shrinkage estimate of the path's "
                    "season anomaly, which the sampler then adds to ALL 112 forecast days"
                ),
            },
            "effect_vs_season_offset_shift": _linear_fit(offsets, effects),
            "effect_sign_by_path": {
                str(row["conditioning_path_seed"]): (
                    0
                    if row["within_path_paired_difference"]["mean"] == 0.0
                    else int(np.sign(row["within_path_paired_difference"]["mean"]))
                )
                for row in rows
            },
            "sign_reverses_across_paths": (
                any(e > 0 for e in effects) and any(e < 0 for e in effects)
            ),
            "above_between_path_noise_2se": bool(
                _finite(between_path["se"])
                and abs(between_path["mean"])
                > SIGNIFICANCE_SE_MULTIPLE * between_path["se"]
            ),
            "above_unpaired_noise_p95": abs(between_path["mean"]) > p95,
            "verdict": _verdict_vs_control(between_path),
            "all_optimal": all(row["all_optimal"] for row in rows),
        }
        if depth == 0:
            reference_effects = rows[0]["within_path_paired_difference"]["values"]
            invariant = all(
                row["within_path_paired_difference"]["values"] == reference_effects
                for row in rows
            )
            exactly_zero = all(value == 0.0 for value in reference_effects)
            entry["path_invariant"] = invariant
            entry["reproduces_incumbent_exactly"] = exactly_zero
            entry["control_role"] = (
                "ONE-FACTOR CONTROL. At the prior state the conditioned sampler must reproduce "
                "the incumbent sampler's margin exactly on every replicate seed; it does "
                f"(all {len(reference_effects)} differences are identically zero, verified "
                f"path-invariant across {len(rows)} paths). That is what makes the depth sweep a "
                "one-factor sweep: the sampler swap on its own contributes nothing, so everything "
                "the deeper points show is the state advance. The arm's design string used to "
                "ASSERT this; here it is measured. Between-path sd is 0 by construction at this "
                "depth, so its t/p/CI are NaN rather than infinite."
            )
        per_depth[str(depth)] = entry
    timing["ensemble_arm_s"] = time.time() - started

    depth_means = {key: entry["between_path_effect"]["mean"] for key, entry in per_depth.items()}
    depth_sds = {key: entry["between_path_effect"]["sd"] for key, entry in per_depth.items()}
    mean_abs_effect = {
        key: statistics.fmean(
            [abs(row["within_path_paired_difference"]["mean"]) for row in entry["per_path"]]
        )
        for key, entry in per_depth.items()
    }
    offset_intercept = {
        key: entry["effect_vs_season_offset_shift"].get("intercept")
        for key, entry in per_depth.items()
    }
    se_understatement = {
        key: entry["between_path_se_over_incumbent_within_path_se"]
        for key, entry in per_depth.items()
    }
    finite_understatement = [v for v in se_understatement.values() if _finite(v)]
    understatement_range = (
        f"{min(finite_understatement):.1f}-{max(finite_understatement):.1f}x"
        if finite_understatement
        else "undetermined"
    )
    nonzero_depth_means = {key: value for key, value in depth_means.items() if key != "0"}
    sign_reverses_between_path_mean = any(v > 0 for v in nonzero_depth_means.values()) and any(
        v < 0 for v in nonzero_depth_means.values()
    )
    # the reversal the previous artifact recorded and never mentioned is WITHIN a path: its
    # single conditioning path went +0.313 at depth 1 to -1.943 at depth 28. Locate it properly.
    trajectories = {}
    for path_seed in CONDITIONING_PATH_SEEDS:
        row = {}
        for key, entry in per_depth.items():
            if key == "0":
                continue
            match = [
                item for item in entry["per_path"] if item["conditioning_path_seed"] == path_seed
            ]
            if match:
                row[key] = match[0]["within_path_paired_difference"]["mean"]
        if row:
            trajectories[str(path_seed)] = row
    reversing_paths = sorted(
        key
        for key, row in trajectories.items()
        if any(v > 0 for v in row.values()) and any(v < 0 for v in row.values())
    )
    incumbent_key = str(CONDITIONING_PATH_SEEDS[0])
    return {
        "measures": (
            "the margin effect of replacing the incumbent sampler with the Phase-3 weather "
            "process conditioned on a realized path, at several state depths, on the SAME 112-day "
            "LP. It does NOT measure the value of observing part of the horizon: the ensemble "
            "always re-forecasts all 112 days (see mechanism)."
        ),
        "mechanism": (
            "WeatherProcess.sample_ensemble ignores state.day_index. sample_conditioned_ensemble "
            "is called with the FULL 112 base days at every depth, so the conditioned ensemble "
            "re-forecasts days 0..111 — including the days nominally observed — with "
            "state.temperature_season_offset_c added to all 112. Advancing the state therefore "
            "changes the ensemble only through that offset estimate (and the carried AR(1) "
            "deviation), which is why the effect saturates between depth 28 and depth 56 exactly "
            "as the offset estimate does."
        ),
        "interpretation": (
            "read each depth's effect as 'shift the ensemble mean temperature by this path's "
            "estimated season anomaly and re-price heating', NOT as 'condition on this fraction "
            "of the horizon'. The SIGN of the effect is the sign of the drawn path's anomaly, so "
            "it is a property of the draw and not a depth effect: sign_reverses_across_paths is "
            "true at every non-zero depth, and effect_vs_season_offset_shift records a "
            "correlation of ~0.79-0.89 with a slope near one margin-unit per degree Celsius. "
            "What the depth sweep changes is the SPREAD rather than the mean — see "
            "what_depth_actually_changes — so the deeper points are LESS precisely estimated, "
            "not more strongly positive. Only depth 1 separates from zero across paths, and it "
            "does so on the path-independent intercept, not on the anomaly term."
        ),
        "depth_1_note": (
            "depth 1 is the one non-zero depth whose between-path mean clears "
            f"{SIGNIFICANCE_SE_MULTIPLE} SE. That is a genuine result and it is NOT the "
            "conditioning-on-a-quarter-of-the-horizon story the arm used to tell: at one day "
            "advanced the resolved season anomaly is still small, so the effect is dominated by "
            "the path-independent component (the offset regression's intercept), which is why it "
            "is consistent across paths. At depths 28 and 56 the anomaly term dominates, its "
            "sign follows each path's own draw, and the mean is no longer separable from zero. "
            "A six-path replication put depth 1 at t=1.86; at twelve paths it is t~3.9. The "
            "cheap summary — 'shallow conditioning has a small consistent value, deep "
            "conditioning has a large path-dependent one' — is as far as n=12 paths on one "
            "instance licenses."
        ),
        "design": (
            "two nested replications. WITHIN a path: for each replicate seed the "
            "incumbent-sampler solve and the conditioned-process solve share the seed, the "
            "planner, the LP instance and the 112-day horizon, so only the sampler and the state "
            "depth differ — and depth 0 verifies that the sampler swap alone contributes exactly "
            "zero, making it a genuine one-factor sweep. BETWEEN paths: the whole within-path "
            "experiment is repeated on independently drawn conditioning paths, because the effect "
            "is a property of the path."
        ),
        "path_source": (
            "one scenario per path seed, drawn from the study's own sampler "
            f"(_sample_planning_scenarios at n_scenarios=1, seeds {list(CONDITIONING_PATH_SEEDS)}); "
            "NOT the synthetic 'mean_outdoor_temperature_c + 1.5' construction of two revisions "
            "ago, whose magic constant the result was a function of"
        ),
        "baseline_seeds": list(NOISE_FLOOR_SEEDS),
        "baseline_margins_source": "noise_floor.margins (the same 12 incumbent-sampler solves)",
        "difference_definition": (
            "conditioned-process margin minus noise_floor.margins[seed], per replicate seed. The "
            "treatment margins are recoverable as difference + baseline and are not duplicated."
        ),
        "conditioning_depths_days": list(CONDITIONING_DEPTHS_DAYS),
        "conditioning_path_seeds": list(CONDITIONING_PATH_SEEDS),
        "per_depth": per_depth,
        "between_path_effect_by_depth": depth_means,
        "between_path_sd_by_depth": depth_sds,
        "mean_abs_effect_by_depth": mean_abs_effect,
        "offset_regression_intercept_by_depth": offset_intercept,
        "what_depth_actually_changes": (
            "NOT the mean effect: the between-path mean is roughly flat across the sweep "
            f"({ {k: round(v, 3) for k, v in depth_means.items()} }). What depth changes is the "
            "SPREAD — the between-path sd runs "
            f"{ {k: round(v, 3) for k, v in depth_sds.items()} } and the mean |effect| runs "
            f"{ {k: round(v, 3) for k, v in mean_abs_effect.items()} }. Deeper conditioning "
            "resolves more of each path's season anomaly, so each path's effect gets LARGER in "
            "magnitude while its sign continues to follow that path's own anomaly; averaged over "
            "paths those larger effects cancel. Read against the offset regression, the effect "
            "decomposes into a path-independent intercept "
            f"({ {k: (None if v is None else round(v, 3)) for k, v in offset_intercept.items()} }) "
            "plus a term proportional to the resolved anomaly, and it is the second term that "
            "grows with depth and destroys the precision of the mean."
        ),
        "sign_reverses_across_depths_between_path_mean": sign_reverses_between_path_mean,
        "per_path_depth_trajectories": trajectories,
        "paths_whose_sign_reverses_across_depths": reversing_paths,
        "incumbent_path_trajectory": trajectories.get(incumbent_key, {}),
        "sign_reversal_note": (
            "THE SIGN REVERSAL IS WITHIN A PATH, NOT BETWEEN DEPTHS ON AVERAGE. The previous "
            "artifact ran one conditioning path (seed "
            f"{CONDITIONING_PATH_SEEDS[0]}) and reported +0.313 at depth 1, -1.943 at depth 28 "
            "and -1.865 at depth 56 — a striking reversal it stated nowhere, not in the arm, not "
            "in the caveats, not in the handoff. This arm reproduces that path exactly "
            f"({ {k: round(v, 3) for k, v in trajectories.get(incumbent_key, {}).items()} }), and "
            "shows what it was: that "
            "path drew a COLD season anomaly, so as the estimator resolved it the effect went "
            f"negative. {len(reversing_paths)} of {len(trajectories)} paths reverse sign across "
            f"the depth sweep ({reversing_paths}), in both directions, and the sign at any depth "
            "is the sign of that path's anomaly. Across paths the mean does NOT reverse "
            f"(sign_reverses_across_depths_between_path_mean={sign_reverses_between_path_mean}); "
            "reading the single-path reversal as a depth effect — 'conditioning helps early and "
            "hurts later' — would have been exactly the wrong conclusion, and the single-path "
            "design could not have told the difference."
        ),
        "day_zero_spread": {
            **day_zero_spread,
            "definition": (
                "cross-scenario standard deviation of each disturbance channel in regime 0. At "
                "this instance's regime_length_days=1, regime 0 IS day 0, so this is the Phase-3 "
                "day-0 persistence point measured directly rather than asserted."
            ),
        },
        "note": (
            "THREE controls, and only one of them governs the claim. (1) The WITHIN-PATH paired "
            "SE measures how precisely one path's effect is estimated once ensemble-seed noise is "
            "cancelled; it is the smallest of the three and it answers a question nobody asked. "
            "(2) The BETWEEN-PATH SE — the headline, in between_path_effect — measures the "
            "uncertainty of the effect itself, because the effect is a property of the drawn "
            f"path; on this replication it is {understatement_range} larger than the "
            "single-path SE the previous arm published (see se_understatement_by_depth), and it "
            "is what any statement of the form 'conditioning is worth X' must clear. (3) The "
            "UNPAIRED noise floor p95 is a valid but conservative bound for comparisons that are "
            "not paired at all; this arm is paired, so it is reported for reference only. Use (2)."
        ),
        "se_understatement_by_depth": se_understatement,
        "se_understatement_definition": (
            "between-path SE divided by the incumbent path's within-path paired SE — i.e. the "
            "factor by which the previous single-path arm understated the uncertainty of its own "
            "reported effect. NaN at depth 0, where both are exactly zero. The factor SHRINKS as "
            "conditioning paths are added (the between-path SE falls with sqrt(n_paths) while the "
            "within-path SE does not move), so it is a property of this replication size, not a "
            "constant: a 6-path replication put it at 3.3-4.6x."
        ),
        "supersedes": (
            "the single-path arm of review cycle 2, which held its conditioning path fixed at "
            f"seed {CONDITIONING_PATH_SEEDS[0]} and replicated only the ensemble seed. Its "
            "reported SEs (0.0334 / 0.2018 / 0.2161 at depths 1 / 28 / 56) are the within-path "
            "diagnostic — this arm reproduces them exactly as that path's row — and its "
            "abs_mean_over_paired_se (9.4 / 9.6 / 8.6) described ensemble-seed replication rather "
            "than the effect's uncertainty. Its depth-28 and depth-56 points, presented at 9.6 "
            "and 8.6 SE, are NOT separable from zero once the path is replicated."
        ),
    }


def _paired_realized_difference(paired, runs) -> dict:
    """The adaptive-minus-stochastic realized difference, with the fact that governs it stated.

    The previous block said only "an existence-scale sample, NOT a measurement". True, and not
    the same statement as the one the numbers support: the committed plans differ (that is the
    arm's claim, and it holds exactly) while the realized outcomes do not measurably differ —
    |mean| sits well inside one SE, the two per-path values have OPPOSITE SIGNS, and the
    difference is a fraction of a percent of the margin it is a difference in. Phase 5's entire
    deliverable is this difference, so the artifact says it outright rather than leaving a reader
    to divide two numbers (review cycle 3, G5).
    """

    stats = _stats(paired)
    scale = statistics.fmean(
        [abs(run["realized_margin"]) for mode_runs in runs.values() for run in mode_runs]
    )
    abs_over_se = (
        abs(stats["mean"]) / stats["se"]
        if _finite(stats["se"]) and stats["se"]
        else float("nan")
    )
    fraction = abs(stats["mean"]) / scale if scale else float("nan")
    signs = sorted({int(np.sign(value)) for value in paired if value != 0.0})
    return {
        **stats,
        "definition": "adaptive_mpc minus stochastic_mpc, path by path",
        "margin_unit": CLOSED_LOOP_MARGIN_UNIT,
        "mean_abs_realized_margin": scale,
        "abs_mean_over_se": abs_over_se,
        "abs_mean_as_fraction_of_realized_margin": fraction,
        "per_path_signs_disagree": len(signs) > 1,
        "finding": (
            "THE COMMITTED PLANS DIFFER WHILE THE REALIZED OUTCOMES DO NOT MEASURABLY DIFFER. "
            f"|mean| is {abs_over_se:.2f} SE and {fraction:.2%} of the realized margin, and the "
            "per-path differences have opposite signs. This arm establishes MECHANISM REACH — "
            "that the adaptive branch changes what gets committed — and NOT an outcome effect. "
            "Nothing here supports a statement that the adaptive mode earns more."
        ),
        "note": (
            "n=2 on a substituted 28-day instance running a linear surrogate plant: an "
            "existence-scale sample, NOT a measurement. Phase 5 supplies the powered paired "
            "difference on the physics plant and the study's own contracts."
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
        "margin_unit": CLOSED_LOOP_MARGIN_UNIT,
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
        "paired_realized_margin_difference": _paired_realized_difference(paired, runs),
        "planner_builder": "greenflux.studies.planning_common.make_mode_plan_remaining",
        "planner_builder_note": (
            "the SHIPPED builder, shared with studies.runners and studies.mpc_physics_sweep. The "
            "previous gate carried a private copy that had already drifted from both harness "
            "copies (it never called _forecast_center), so the shipped adaptive branch was "
            "proven by a copy of itself"
        ),
    }


def _lookback_effect_on_closed_loop(closed_loops: dict) -> dict:
    """Does the phase's headline recommendation move the closed-loop outcome? Recorded, so ask it.

    ``closed_loop_by_lookback`` has carried the realized margins at the gate lookback and at the
    unrestricted rule since review cycle 2, and nothing ever compared them. They are, per path,
    essentially the same number — which is worth knowing next to a recommendation the artifact
    makes prominently (review cycle 3, G5).
    """

    gate_key = f"L{GATE_LOOKBACK_REGIMES}"
    unrestricted_key = "LNone"
    if gate_key not in closed_loops or unrestricted_key not in closed_loops:
        return {"comparable": False, "reason": "both lookbacks were not run"}
    per_path = []
    for mode in ("adaptive_mpc", "stochastic_mpc"):
        gate_runs = closed_loops[gate_key]["per_path"][mode]
        other_runs = closed_loops[unrestricted_key]["per_path"][mode]
        for index, (gate_run, other_run) in enumerate(zip(gate_runs, other_runs)):
            gate_margin = gate_run["realized_margin"]
            other_margin = other_run["realized_margin"]
            per_path.append(
                {
                    "mode": mode,
                    "path_index": index,
                    f"realized_margin_{gate_key}": gate_margin,
                    f"realized_margin_{unrestricted_key}": other_margin,
                    "difference": gate_margin - other_margin,
                    "abs_fraction_of_realized_margin": (
                        abs(gate_margin - other_margin) / abs(gate_margin)
                        if gate_margin
                        else float("nan")
                    ),
                    "plans_differ": gate_run["plan"] != other_run["plan"],
                }
            )
    differences = [row["difference"] for row in per_path]
    fractions = [
        row["abs_fraction_of_realized_margin"]
        for row in per_path
        if _finite(row["abs_fraction_of_realized_margin"])
    ]
    return {
        "comparable": True,
        "question": (
            f"does the recommended lookback (L={GATE_LOOKBACK_REGIMES}) produce a different "
            "closed-loop OUTCOME from the unrestricted rule the phase argues against?"
        ),
        "margin_unit": CLOSED_LOOP_MARGIN_UNIT,
        "compared": [gate_key, unrestricted_key],
        "per_path": per_path,
        "difference": _stats(differences),
        "max_abs_fraction_of_realized_margin": max(fractions) if fractions else float("nan"),
        "finding": (
            "the same framing as paired_realized_margin_difference, and the same answer: the "
            "recommendation changes what is committed but moves the realized margin by at most "
            f"{max(fractions):.2%} of it, and on at least one path by exactly zero. The "
            "out-of-sample arm is where the recommendation is justified — on the OPEN-LOOP "
            "112-day objective, which is a different quantity from this one (see units). This "
            "block is not evidence for or against the recommendation; it is the scale on which "
            "the recommendation is invisible in a 28-day closed loop on a surrogate plant."
            if fractions
            else "no comparable paths"
        ),
        "scope": (
            "n=2 paths per mode on the substituted 28-day instance with a linear surrogate "
            "plant. Existence-scale, like every other closed-loop number in this artifact."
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
        "replan_diagnostics_keys": (
            "the per-replan records serialized under closed_loop_by_lookback.*.per_path.*.replans "
            "carry n_dead_regressor_columns / first_dead_column / dead_columns_per_regime, which "
            "are PER-COLUMN facts: the affine rule fits one B column per (regime, channel) pair, "
            "so a collapsed regressor is a column, not a regime. n_degenerate_regimes and "
            "first_degenerate_regime kept their names but now count WEATHER CHANNELS ONLY — the "
            "gas channel is written as a scenario-constant log deviation repeated into every "
            "regime, so with any gas-price noise it had nonzero spread everywhere and masked the "
            "day-0 weather regressors that had genuinely collapsed. Read the dead-column fields "
            "for the persistence point; the degenerate-regime fields are the stricter test."
        ),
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


def _code_commit_agreement() -> dict:
    """Whether each pinned source file matches its blob at HEAD — is ``git_dirty`` benign?

    ``environment.git_dirty`` is a whole-tree flag: it goes true when ANY tracked file differs,
    including files this gate never imports, and it leaves a reader unable to tell "the artifact
    was generated from uncommitted physics" from "an unrelated file was open in an editor". The
    seven files under ``code_sha256`` are the ones the numbers depend on, so their agreement with
    HEAD is the fact worth recording (review cycle 3, G9).
    """

    head = _git("rev-parse", "HEAD")
    per_file = {
        name: (
            None
            if head is None
            else _sha256_file(name) == _git_blob_sha256(head, name)
        )
        for name in CODE_FILES
    }
    known = [value for value in per_file.values() if value is not None]
    return {
        "code_sha256_matches_commit": per_file,
        "all_code_sha256_match_commit": bool(known) and all(known),
        "code_sha256_matches_commit_note": (
            "each entry compares the working-tree SHA-256 under code_sha256 against the blob at "
            "environment.git_commit. When all of them are true, environment.git_dirty refers "
            "only to files this gate does not read, and the artifact is reproducible from that "
            "commit PLUS THE UNTRACKED INSTANCE INPUTS — studies/offtake_two_layer/study.json "
            "and data/raw are both gitignored, so the commit alone does not determine this "
            "artifact. The study's hash is recorded and blocked on under "
            "provenance.study_sha256; the weather's is under reference_integrity.days_sha256_*. "
            "Reproducing this run therefore requires the commit AND both of those inputs at "
            "those hashes. When any entry is false, even that is not enough and the commit "
            "reference is decorative."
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
                    "margin_unit": CLOSED_LOOP_MARGIN_UNIT,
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
        "per_path_outcomes_margin_unit": CLOSED_LOOP_MARGIN_UNIT,
        "per_path_outcomes_warning": (
            f"these margins are {CLOSED_LOOP_MARGIN_UNIT} (revenue - resource_cost - penalty, "
            f"POSITIVE) and are NOT comparable with {OPEN_LOOP_MARGIN_UNIT} (cost + penalty, "
            "NEGATIVE), which is the unit of every open-loop number in this handoff — the "
            "noise-floor replicates, the out-of-sample means and the recommended-lookback "
            "evidence below. A harness that reads one units entry and then aggregates both will "
            "combine a settlement-inclusive quantity with a cost-only one."
        ),
        "noise_floor_replicates": {
            "seeds": noise["seeds"],
            "margins": noise["margins"],
            "sd": noise["sd"],
            "p95_pairwise_abs_delta": noise["pairwise_abs_delta"].get("p95"),
            "margin_unit": OPEN_LOOP_MARGIN_UNIT,
            "use": (
                "any UNPAIRED margin comparison on this instance must clear this band; paired "
                "comparisons should use their own paired SE instead"
            ),
        },
        "recommended_affine_lookback_regimes": out_of_sample["recommended_lookback_regimes"],
        "recommended_lookback_evidence": {
            "source": (
                "out_of_sample.recommended_lookback_regimes, DERIVED from the measured "
                "out-of-sample ranking. It is not a literal; the gate blocks when it does not "
                f"equal the GATE_LOOKBACK_REGIMES = {GATE_LOOKBACK_REGIMES} the rest of this "
                "artifact is built around."
            ),
            "margin_unit": OPEN_LOOP_MARGIN_UNIT,
            "in_sample_gain": {
                str(key): fits[key]["expected_margin"] for key in fits
            },
            "out_of_sample_mean": {
                str(key): out_of_sample["per_lookback"][key].get("mean") for key in fits
            },
            "out_of_sample_verdict_vs_two_stage": {
                str(key): out_of_sample["per_lookback"][key].get("verdict_vs_two_stage")
                for key in fits
            },
            "two_stage_out_of_sample_mean": out_of_sample["two_stage_control"]["mean"],
            "n_scoring_ensembles": out_of_sample["n_scoring_ensembles"],
            "best_vs_runner_up_paired": out_of_sample["best_vs_runner_up_paired"],
            "selection_and_estimation_share_the_sample": True,
            "rule": (
                "pick the lookback whose OUT-OF-SAMPLE mean beats the two-stage control by the "
                "most, requiring the advantage to clear "
                f"{SIGNIFICANCE_SE_MULTIPLE} SE; do NOT pick on in-sample gain (monotone in L) "
                "and do NOT pick on rank saturation (L=7 saturates nothing and still carries an "
                "overfit gap an order of magnitude above the winner's)"
            ),
            "caution": (
                "the winner was selected on the same ensembles that estimate its advantage, so "
                "that advantage is an upper bound. Phase 5 should re-select on held-out "
                "ensembles if the lookback choice matters to its conclusion."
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
            "The closed-loop plans DIFFER but the realized outcomes do not measurably differ "
            "(|mean| well inside one SE, a fraction of a percent of the margin, opposite signs "
            "across the two paths — see adaptive_vs_stochastic_mpc_differ."
            "paired_realized_margin_difference.finding). Phase 5 is measuring a difference this "
            "gate has NOT shown to be non-zero; power the design accordingly rather than "
            "assuming the effect is there to be found.",
            "The recommended lookback moves the closed-loop realized margin by ~0.02% (see "
            "lookback_effect_on_closed_loop). It is justified on the OPEN-LOOP 112-day objective "
            "only. Do not carry it into Phase 5 as an established closed-loop improvement.",
            "The ensemble arm's effect is a season-offset shift re-priced through heating, and "
            "its sign is the sign of the drawn conditioning path's anomaly, not a property of "
            "conditioning. Its uncertainty is BETWEEN paths; Phase 5 must replicate the path, "
            "not just the ensemble seed, or it will understate the SE 3-5x.",
        ],
        "units": UNITS,
        "margin_unit_map": {
            "open_loop_112d_blocks": [
                "two_stage_off_stable",
                "affine_stays_lp",
                "affine_lookback_sweep",
                "affine_on_zero_equals_off",
                "affine_relaxation_gap_in_sample",
                "out_of_sample",
                "noise_floor",
                "ensemble_arm",
                "phase_5_handoff.noise_floor_replicates",
                "phase_5_handoff.recommended_lookback_evidence",
            ],
            "closed_loop_28d_blocks": [
                "adaptive_vs_stochastic_mpc_differ",
                "closed_loop_by_lookback",
                "lookback_effect_on_closed_loop",
                "phase_5_handoff.per_path_outcomes",
            ],
            "why": (
                "one 'margin' unit entry used to cover both, and they are incompatible: "
                "different sign, different horizon, different obligation, and one contains a "
                "revenue term the other does not."
            ),
        },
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
        # "input integrity", not "reference integrity": this list now also carries the study
        # instance's hash, which is not part of the two-stage reference
        blockers.extend(f"input integrity: {f}" for f in integrity["findings"])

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
    lookback_effect = _lookback_effect_on_closed_loop(closed_loops)

    timing["total_s"] = time.time() - total_started
    budgets = {
        "two_stage_solve": timing["two_stage_solve_s"],
        "affine_on_zero": timing["affine_on_zero_s"],
        "out_of_sample": timing["out_of_sample_s"],
        "ensemble_arm": timing["ensemble_arm_s"],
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

    # ---- the out-of-sample arm is now GATED, not merely recorded ---------------------------
    # It carried no blocker beyond a NaN check, so a change that made the gate lookback lose
    # outright, or made a different lookback the out-of-sample winner, would still have printed
    # PASS and handed Phase 5 `recommended_affine_lookback_regimes: 2` — contradicting caveat 6,
    # which tells the reader the overfit gap is what the gate reads (review cycle 3, G3).
    gate_oos = out_of_sample["per_lookback"].get(str(GATE_LOOKBACK_REGIMES), {})
    gate_verdict = gate_oos.get("verdict_vs_two_stage")
    if gate_verdict != "beats":
        blockers.append(
            f"the gate lookback {GATE_LOOKBACK_REGIMES} does not beat the two-stage control out "
            f"of sample at {SIGNIFICANCE_SE_MULTIPLE} SE (verdict {gate_verdict!r}, paired mean "
            f"{gate_oos.get('paired_vs_two_stage', {}).get('mean')!r}); the configuration this "
            "gate recommends must be measurably better than the plan it replaces"
        )
    derived_lookback = out_of_sample["recommended_lookback_regimes"]
    if derived_lookback != GATE_LOOKBACK_REGIMES:
        blockers.append(
            f"the out-of-sample winner is lookback {derived_lookback!r}, not the "
            f"GATE_LOOKBACK_REGIMES = {GATE_LOOKBACK_REGIMES} that the fits, the closed loop, the "
            "docstring and phase_5_handoff.recommended_affine_lookback_regimes are built around; "
            "the recommendation and its evidence have diverged"
        )
    gate_gap = out_of_sample["overfit_gap_in_sample_minus_out_of_sample"].get(
        str(GATE_LOOKBACK_REGIMES)
    )
    if not _finite(gate_gap) or gate_gap > MAX_OVERFIT_GAP_AT_GATE_LOOKBACK:
        blockers.append(
            f"the overfit gap at the gate lookback is {gate_gap!r}, above the "
            f"{MAX_OVERFIT_GAP_AT_GATE_LOOKBACK} cap; caveat 6 tells the reader this is the "
            "number the gate reads, so it must actually be read"
        )
    for key, entry in out_of_sample["per_lookback"].items():
        slack = entry.get("min_degree_day_slack")
        if slack is not None and (not _finite(slack) or slack < 0.0):
            blockers.append(
                f"out_of_sample.per_lookback.{key}.min_degree_day_slack is {slack!r}: the "
                "degree-day delivery constraint is violated on a scored ensemble. It is inert on "
                "THIS instance (the applied temperature saturates at min_temperature_c), which is "
                "exactly why nothing would otherwise notice it going negative on another"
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
        nan_checks[f"out_of_sample.per_lookback.{key}.paired_vs_two_stage.mean"] = entry.get(
            "paired_vs_two_stage", {}
        ).get("mean")
    for depth, entry in ensemble_arm["per_depth"].items():
        nan_checks[f"ensemble_arm.per_depth.{depth}.between_path_effect.mean"] = entry[
            "between_path_effect"
        ]["mean"]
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
            "study_sha256": integrity["study_sha256_computed"],
            "study_sha256_pinned": STUDY_SHA256,
            "study_sha256_ok": integrity["study_sha256_ok"],
            "study_sha256_note": (
                f"{STUDY_PATH} is GITIGNORED, so git cannot show that the instance changed. This "
                "hash is the only guard on the seed, n_scenarios, cdd_required, the nine "
                "contracts, the lever bounds and tie_break_weight, and the gate BLOCKS on a "
                "mismatch exactly as it does on the weather hash. Every wave that consumes this "
                "artifact must re-check it against the file on disk, not just read it once."
            ),
            "non_finite_serialization": (
                "this file is written with json.dumps(allow_nan=False) and every non-finite "
                "float is emitted as null. A null t / p_two_sided / ci95_low / ci95_high / "
                "correlation / slope means the statistic is UNDEFINED on a degenerate sample "
                "(n < 2, or zero spread — the depth-0 control's differences are identically "
                "zero, so its t is 0/0), not that it is zero or missing; the block carrying it "
                "also carries degenerate_sample. The previous revision emitted bare NaN tokens, "
                "which are not JSON and which only CPython accepts. Any arm the gate GATES on "
                "going non-finite is still a blocker, taken before serialization — see the "
                "nan_checks entries in blocked_reasons."
            ),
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
            **_code_commit_agreement(),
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
        "lookback_effect_on_closed_loop": lookback_effect,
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
        "can still carry an overfit gap an order of magnitude above the winner's, so a gate "
        "asserting only 'no regime saturated' would accept a configuration that generalizes "
        "poorly. Read out_of_sample.overfit_gap_in_sample_minus_out_of_sample instead — and the gate now "
        "BLOCKS on it, on the gate lookback's out-of-sample verdict, and on the derived winner "
        "disagreeing with GATE_LOOKBACK_REGIMES. Note also what saturation does NOT buy: it is "
        "sufficient for collapse to foresight, never a certificate against it (a 6-scenario "
        "0-of-4-saturated case still collapsed at 1.8e-15), so 'unsaturated' is not 'identified'.",
        "7. The noise floor is a 12-seed replicate set with its full pairwise-|delta| "
        "distribution, superseding the previous n=1 baseline. The ensemble arm is nested: within "
        "a conditioning path it is a SEED-PAIRED difference over that same replicate set, and "
        "the whole experiment is repeated over 12 independently drawn paths. The BETWEEN-PATH "
        "statistic is the headline, because the effect is a property of the drawn path — the "
        "previous single-path arm replicated only the ensemble seed and understated the SE by "
        "the factors in ensemble_arm.se_understatement_by_depth, for an effect whose sign in "
        "fact reverses across paths.",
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
        "11. The ensemble arm does NOT measure the value of observing part of the horizon, and "
        "its previous n_observed_days / fraction_of_horizon_observed labels said it did. "
        "WeatherProcess.sample_ensemble ignores state.day_index, so the conditioned ensemble "
        "re-forecasts all 112 days at every depth with the estimated season offset added to all "
        "of them; the arm measures a SEASON-OFFSET SHIFT re-priced through heating. The sign of "
        "each effect is the sign of the drawn path's anomaly, which is why the previous "
        "artifact's single path reversed sign across the depth sweep (+0.313 -> -1.943) — a "
        "WITHIN-PATH fact it recorded and never mentioned, and which a single-path design cannot "
        "distinguish from a depth effect. Across 12 paths the mean does not reverse; what depth "
        "adds is spread, not mean. Depth 0 is the one-factor control and reproduces the incumbent "
        "margin exactly on all 12 replicate seeds. See ensemble_arm.mechanism, .interpretation, "
        ".what_depth_actually_changes and .sign_reversal_note.",
        "12. The closed-loop arm shows the committed plans DIFFER while the realized outcomes do "
        "NOT measurably differ (|mean| inside one SE, a fraction of a percent of the margin, "
        "opposite signs on the two paths). The recommended lookback likewise moves the realized "
        "margin by a comparable fraction (lookback_effect_on_closed_loop). Both are "
        "MECHANISM-REACH results; neither is an outcome effect, and the recommendation is "
        "justified on the open-loop 112-day objective alone.",
        "13. 'margin' is TWO incompatible quantities in this artifact and they must never be "
        "aggregated: margin_open_loop_112d is cost + penalty with no revenue term and is "
        "negative; margin_closed_loop_28d is revenue - resource_cost - penalty on the "
        "substituted 28-day instance and is positive. Every block reporting a margin carries a "
        "margin_unit key, and phase_5_handoff.margin_unit_map lists which is which.",
        "14. Out-of-sample verdicts are three-way. A lookback is called a winner or a loser only "
        f"when its paired |mean| clears {SIGNIFICANCE_SE_MULTIPLE} SE; otherwise it is reported "
        "as INDISTINGUISHABLE from the two-stage control. The previous arm classified on the "
        "bare sign of a three-sample mean and named a lookback a loser on -0.20 +/- 0.22. The "
        "winner is also SELECTED on the same twelve ensembles that estimate its advantage, so "
        "that advantage is selection-inflated; best_vs_runner_up_paired reports whether the "
        "winner is separated from the lookback it was chosen over.",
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

    Missing keys are resolved to a sentinel rather than raising. ``--self-check-only`` is pointed
    at arbitrary files, and an artifact written by an OLDER schema used to abort with a KeyError
    traceback and exit 1 — which is the "artifact is not PASS" code, so a caller branching on the
    exit status mis-read a schema mismatch as a failed gate. It is now reported as a plain
    mismatch and exits 2 with the rest of them.
    """

    def token(key: str, value) -> str:
        return f"{key}={value!r}"

    def dig(*path, default="<MISSING FROM ARTIFACT>"):
        node = payload
        for step in path:
            if not isinstance(node, dict) or step not in node:
                return default
            node = node[step]
        return node

    oos = payload.get("out_of_sample", {})
    gate_key = str(GATE_LOOKBACK_REGIMES)
    claims = {
        "status": token("status", dig("status")),
        "two_stage_expected_margin": token(
            "two_stage_expected_margin", dig("two_stage_off_stable", "expected_margin")
        ),
        "two_stage_max_plan_delta": token(
            "two_stage_max_plan_delta",
            dig("two_stage_off_stable", "max_plan_delta_vs_reference"),
        ),
        "affine_on_zero_max_deviation": token(
            "affine_on_zero_max_deviation",
            dig("affine_on_zero_equals_off", "max_deviation_vs_off"),
        ),
        "gate_lookback_regimes": token("gate_lookback_regimes", GATE_LOOKBACK_REGIMES),
        "affine_gate_in_sample_margin": token(
            "affine_gate_in_sample_margin", dig("affine_stays_lp", "expected_margin")
        ),
        "affine_gate_lever_spread_max_abs": token(
            "affine_gate_lever_spread_max_abs", dig("affine_stays_lp", "lever_spread_max_abs")
        ),
        "two_stage_out_of_sample_mean": token(
            "two_stage_out_of_sample_mean", dig("out_of_sample", "two_stage_control", "mean")
        ),
        "affine_gate_out_of_sample_mean": token(
            "affine_gate_out_of_sample_mean",
            dig("out_of_sample", "per_lookback", gate_key, "mean"),
        ),
        "noise_floor_sd": token("noise_floor_sd", dig("noise_floor", "sd")),
        "adaptive_vs_stochastic_mpc_differ": token(
            "adaptive_vs_stochastic_mpc_differ",
            dig("adaptive_vs_stochastic_mpc_differ", "differ"),
        ),
        # review cycle 3 pinned the STATISTICS too, not only the point estimates: every claim the
        # last cycle had to retract was a point estimate quoted without the interval or the
        # replication unit that governs it.
        "affine_gate_paired_vs_two_stage": token(
            "affine_gate_paired_vs_two_stage",
            dig("out_of_sample", "per_lookback", gate_key, "paired_vs_two_stage", "mean"),
        ),
        "affine_gate_paired_ci95_low": token(
            "affine_gate_paired_ci95_low",
            dig("out_of_sample", "per_lookback", gate_key, "paired_vs_two_stage", "ci95_low"),
        ),
        "out_of_sample_n_ensembles": token(
            "out_of_sample_n_ensembles", dig("out_of_sample", "n_scoring_ensembles")
        ),
        "recommended_lookback_regimes_derived": token(
            "recommended_lookback_regimes_derived",
            dig("out_of_sample", "recommended_lookback_regimes"),
        ),
        "lookbacks_indistinguishable_from_two_stage": token(
            "lookbacks_indistinguishable_from_two_stage",
            dig("out_of_sample", "lookbacks_indistinguishable_from_two_stage"),
        ),
        "ensemble_arm_n_conditioning_paths": token(
            "ensemble_arm_n_conditioning_paths",
            len(dig("ensemble_arm", "conditioning_path_seeds", default=())),
        ),
        "ensemble_depth1_between_path_mean": token(
            "ensemble_depth1_between_path_mean",
            dig("ensemble_arm", "per_depth", "1", "between_path_effect", "mean"),
        ),
        "ensemble_depth28_between_path_mean": token(
            "ensemble_depth28_between_path_mean",
            dig("ensemble_arm", "per_depth", "28", "between_path_effect", "mean"),
        ),
        "ensemble_depth28_between_path_se": token(
            "ensemble_depth28_between_path_se",
            dig("ensemble_arm", "per_depth", "28", "between_path_effect", "se"),
        ),
        "ensemble_paths_reversing_sign_across_depths": token(
            "ensemble_paths_reversing_sign_across_depths",
            dig("ensemble_arm", "paths_whose_sign_reverses_across_depths"),
        ),
        "closed_loop_paired_abs_mean_over_se": token(
            "closed_loop_paired_abs_mean_over_se",
            dig(
                "adaptive_vs_stochastic_mpc_differ",
                "paired_realized_margin_difference",
                "abs_mean_over_se",
            ),
        ),
    }
    if "None" in (oos.get("per_lookback") or {}):
        claims["affine_unrestricted_out_of_sample_mean"] = token(
            "affine_unrestricted_out_of_sample_mean",
            dig("out_of_sample", "per_lookback", "None", "mean"),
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
    gate_paired = oos["per_lookback"][gate_key]["paired_vs_two_stage"]
    print(
        f"  out_of_sample (L={GATE_LOOKBACK_REGIMES}, n={oos['n_scoring_ensembles']}) : "
        f"{oos['per_lookback'][gate_key]['mean']!r} vs two-stage "
        f"{oos['two_stage_control']['mean']!r}"
    )
    print(
        f"    paired vs two-stage      : {gate_paired['mean']:+.6f} "
        f"[{gate_paired['ci95_low']:+.6f}, {gate_paired['ci95_high']:+.6f}] "
        f"t={gate_paired['t']:.3f} p={gate_paired['p_two_sided']:.3g} "
        f"-> {oos['per_lookback'][gate_key]['verdict_vs_two_stage']}"
    )
    if "None" in oos["per_lookback"]:
        print(
            "  out_of_sample (L=None)     : "
            f"{oos['per_lookback']['None']['mean']!r} "
            f"-> {oos['per_lookback']['None']['verdict_vs_two_stage']}"
        )
    print(
        f"  recommended lookback       : {oos['recommended_lookback_regimes']!r} "
        f"(derived; gate constant {GATE_LOOKBACK_REGIMES})"
    )
    print(
        f"  indistinguishable from 2S  : {oos['lookbacks_indistinguishable_from_two_stage']}"
    )
    print(
        f"  noise_floor                : n={payload['noise_floor']['n_replicates']} "
        f"sd={payload['noise_floor']['sd']!r} "
        f"p95|d|={payload['noise_floor']['pairwise_abs_delta']['p95']!r}"
    )
    arm = payload["ensemble_arm"]
    print(
        f"  ensemble_arm               : {len(arm['conditioning_path_seeds'])} paths x "
        f"{len(arm['baseline_seeds'])} seeds, between-path effect by depth:"
    )
    for depth, entry in arm["per_depth"].items():
        between = entry["between_path_effect"]
        print(
            f"    depth {depth:>3s} days          : {between['mean']:+.6f} "
            f"(sd {between['sd']:.6f}, se {between['se']:.6f}) -> {entry['verdict']}"
        )
    closed = payload["adaptive_vs_stochastic_mpc_differ"]["paired_realized_margin_difference"]
    print(
        f"  closed-loop paired outcome : {closed['mean']:+.6f} "
        f"({closed['abs_mean_over_se']:.2f} SE, "
        f"{closed['abs_mean_as_fraction_of_realized_margin']:.2%} of margin)"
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
        # 2, not 1: the docstring promises "fails the run with exit code 2" for a stale claim and
        # this path returned 1, so a caller branching on the documented code mis-classified it.
        return 0 if not mismatches else 2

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
    # allow_nan=False + the null walk: the artifact must parse in a NON-Python consumer
    args.output.write_text(
        json.dumps(
            _null_for_non_finite(payload), indent=2, sort_keys=True, allow_nan=False
        )
        + "\n"
    )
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
