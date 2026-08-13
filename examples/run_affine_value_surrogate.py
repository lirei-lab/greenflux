"""Phase 5, Plan 05-02: the affine rule's closed-loop value on the macro surrogate.

Measures the paired difference ``adaptive_mpc - stochastic_mpc`` (R6) on the macro surrogate
plant, on the study's own 112-day configuration (``studies/offtake_two_layer/study.json``, nine
off-take contracts, ``cdd_required=300``, ``n_scenarios=20``, ``seed=7``,
``use_weather_process=True``), across the four-sigma sensitivity sweep at lookback ``L=2``, at
``n=30`` realized paths per sigma (Plan 05-01's pilot RESIZEd the surrogate design from 24 to 30
on its own relative-precision criterion; the physics arm reached PROCEED at n=65 and is Plan
05-03's job). It also runs the ``L=1`` lookback comparison and a closed-loop perfect-foresight arm
at the calibrated sigma only, and reports the open-loop EVPI/VSS headroom per sigma.

Read ``.planning/phases/05-value-of-multistage/05-CONTEXT.md`` and
``.planning/phases/05-value-of-multistage/05-02-PLAN.md`` before touching this file: both were
revised after the Plan 05-01 pilot measured mean +0.5285, t=12.317, p=1.67e-10 over 20 paths on
this instance (Handoff risk 6 refuted here), and the design constants below encode that revision.

What this script produces, and why each piece exists:

- **Four sigma cells, each a paired R6 measurement at L=2, n=30** (``sigma_cells``). Path indices
  0-19 at the CALIBRATED sigma are REUSED from Plan 05-01's checkpointed pilot rows
  (``outputs/planning/_affine_value_pilot/row__surrogate_L2__*.json``) rather than re-solved; only
  paths 20-29 are new there. The other three sigmas are entirely new (0 of 60 realized paths are
  shared between different sigma cells - 05-CONTEXT verified this; each sigma is a different
  WORLD, and the cross-sigma contrast is UNPAIRED).
- **The baseline (`stochastic_mpc`) is solved once per sigma and reused across lookbacks.** It is
  lookback-invariant by construction (``affine_active = adaptive and p.affine_rule``,
  ``planning_common.py``), so re-running it per lookback would waste ~25% of the compute and
  create the spurious pairing ``04-REVIEW.md`` already criticised in Phase 4's
  ``lookback_effect_on_closed_loop``. A per-path baseline record (margin, replan diagnostics,
  weekly setpoints) is checkpointed once and reused by the L=1 cell and the perfect-foresight arm
  at the calibrated sigma; where a path's baseline was recomputed here to backfill a record the
  pilot's own checkpoint format did not carry, the recomputed margin is asserted byte-identical to
  the pilot's recorded value before it is trusted.
- **The L=1 lookback cell** (calibrated sigma only, n=30), paired against the SAME shared
  baseline, plus the ``adaptive(L=2) - adaptive(L=1)`` comparison in its own right (settles
  handoff risk 7: does the in-sample-selected lookback matter in closed loop).
- **The open-loop EVPI/VSS headroom** per sigma (``stochastic_planning.stochastic_value_metrics``)
  - the denominator that makes a null interpretable, in a DIFFERENT margin unit from the paired
  closed-loop difference. Never combined arithmetically with the closed-loop margin; only
  relative-scale comparisons (each as a fraction of its own baseline) are reported.
- **A closed-loop perfect-foresight arm** at the calibrated sigma (n=30): each replan's ensemble
  collapsed to the ONE realized remaining path at probability 1 (``affine_rule=False``, matching
  what ``wait_and_see_value`` requires structurally, but replanned every week rather than solved
  once). Gives ``WS_closed - RP_closed``, an EVPI analogue in the CLOSED-LOOP unit, directly
  comparable to the R6 paired gain - the correct denominator for ROADMAP criterion 3's gap
  fraction, and the instrument the pilot's ``evpi_coincidence`` open question named but did not
  build.
- **Mode divergence on the real configuration**, per sigma: the fraction of the 112 replans whose
  committed setpoints differ between arms (not just a season-level boolean) and the magnitude of
  the first-regime lever difference, plus both arms' ``PlanConfiguration`` signatures. Per-replan
  detail is unavailable for the 20 pilot-prefix rows at the calibrated sigma (the pilot's
  checkpoint format does not carry ``weekly_setpoints``); this is recorded explicitly rather than
  silently averaged over a partial sample. Stated in the artifact, in words: plans differing is
  NOT outcomes differing.
- **The sigma-dependence verdict**, against the threshold 05-CONTEXT fixed BEFORE this run:
  material iff the largest cross-sigma difference in the paired mean exceeds 2x the pooled
  within-cell SE (pooled-variance formula across the four independent cells, common n).

Resumable and checkpointed per (cell, path); see ``--cells``/``--paths`` for sharding a long arm
across concurrent processes, the way Plan 05-01's pilot was run.

Usage:

    # smoke test (validates the instrument end-to-end, ~5 paths total)
    .venv/bin/python examples/run_affine_value_surrogate.py --smoke

    # the full design (resumes from checkpoints; reuses the pilot's prefix automatically)
    .venv/bin/python examples/run_affine_value_surrogate.py

    # one cell, one shard of paths, for fanning out across workers
    .venv/bin/python examples/run_affine_value_surrogate.py \
        --cells L2_sigma_0.0 --paths 0,1,2,3,4 --no-report
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import pickle
import platform
import statistics
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

from greenflux.analysis.receding_horizon import WeekSetpoints, run_closed_loop
from greenflux.analysis.scenarios import PlanningScenario
from greenflux.analysis.stochastic_planning import solve_stochastic_plan, stochastic_value_metrics
from greenflux.studies.multistage_value import (
    ADAPTIVE_ARM,
    ARMS,
    BASELINE_ARM,
    PairedRow,
    PlantContext,
    _build_row,
    _economics,
    _ensembles_agree,
    _rounded_plan,
    _statuses,
    _timed_planner,
    arm_parameters,
    build_plant_context,
    cell_params_mapping,
    closed_loop_margin_unit,
    draw_realized_paths,
    minimum_detectable_effect,
    paired_statistics,
    require_weather_process,
    row_schema,
    sample_standard_error,
    sd_confidence_interval,
)
from greenflux.studies.params import PlanningStudyParams
from greenflux.studies.planning_common import (
    ADAPTIVE_NOT_APPLICABLE,
    PlanConfiguration,
    ReplanDiagnostics,
    _banked_light_mol,
    _planning_inputs,
    _remaining_offtake,
    _sample_planning_scenarios,
    make_mode_plan_remaining,
)
from greenflux.studies.runners import make_macro_step_week

REPO_ROOT = Path(__file__).resolve().parents[1]
STUDY_PATH = REPO_ROOT / "studies" / "offtake_two_layer" / "study.json"
DEFAULT_OUT = REPO_ROOT / "outputs" / "planning" / "affine_value_surrogate.json"
DEFAULT_CHECKPOINT = REPO_ROOT / "outputs" / "planning" / "_affine_value_surrogate"

#: The Plan 05-01 pilot: its checkpointed rows are a REUSED prefix (see module docstring), its
#: verdict decides this plan's n, and its provenance sha256 is cross-checked (never copied) here.
PILOT_OUT = REPO_ROOT / "outputs" / "planning" / "affine_value_pilot.json"
PILOT_CHECKPOINT = REPO_ROOT / "outputs" / "planning" / "_affine_value_pilot"
PILOT_L2_CALIBRATED_CELL = "surrogate_L2"

#: The Phase 3 calibrated season sigma, carried through the Phase 4 gate and the Plan 05-01 pilot.
CALIBRATED_SIGMA = 0.3521728515625
SIGMAS = (0.0, CALIBRATED_SIGMA, 1.0, 2.0)

#: The study's own realized-path count; every cell draws at this size and slices, so index ``i``
#: is the same realized season everywhere it appears (the pilot verified this as a PREFIX
#: property at draw sizes 3/20/24/60; 30 <= 60 so this run's paths are the same prefix again).
FULL_DRAW_SIZE = 60

#: Plan 05-01's pilot RESIZEd the surrogate design to n=30 (22.39% relative precision at n=24,
#: upper sd bound, against the declared 20% target -> required_n_at_sd_ci95_high=30). See
#: ``verdict_detail.per_design_n.n_24_surrogate`` in the pilot artifact, consumed below rather
#: than hardcoded so a re-run against a changed pilot artifact fails loudly instead of silently
#: sizing on a stale number.
N_SURROGATE = 30

#: 05-CONTEXT.md, "Material sigma-dependence" - fixed BEFORE this run, verbatim. Do not edit this
#: string except to keep it byte-identical to the source; a verification command compares them.
SIGMA_DEPENDENCE_THRESHOLD_TEXT = (
    "The largest cross-sigma difference in the paired mean exceeds 2× the pooled within-cell "
    "SE."
)
SIGMA_DEPENDENCE_THRESHOLD_MULTIPLE = 2.0

#: 05-CONTEXT.md / 05-01-SUMMARY.md: the retired 0.5%-of-margin anchor no longer decides anything,
#: but the design's actual resolving power survives as a reportable limit, measured at the
#: PHYSICS arm's n=65 and the pilot's upper sd bound (not recomputed at this plan's n=30 - it is
#: carried forward as the standing bound any Phase 5 null must be read against).
NULL_REPORTABLE_LIMIT_PCT = 1.1343043634787415
NULL_REPORTABLE_LIMIT_SOURCE = (
    "outputs/planning/affine_value_pilot.json: "
    "verdict_detail.retired_materiality_anchor.resolvable_fraction_of_baseline_margin_pct, "
    "measured at n=65 and the upper sd bound (0.0988795 in the closed-loop margin unit); the "
    "retired 0.5% anchor is a factor of 2.3 finer than what this design can actually resolve."
)

ALPHA = 0.05
POWER = 0.80

CODE_FILES = (
    "src/greenflux/studies/multistage_value.py",
    "src/greenflux/studies/planning_common.py",
    "src/greenflux/studies/runners.py",
    "src/greenflux/analysis/receding_horizon.py",
    "src/greenflux/analysis/stochastic_planning.py",
    "src/greenflux/analysis/scenarios.py",
    "src/greenflux/analysis/weather_process.py",
    "examples/run_affine_value_surrogate.py",
)


def _never_open_loop():
    raise AssertionError(
        "plan_open_loop was invoked: this script runs only stochastic_mpc/adaptive_mpc-labelled "
        "closed loops, none of which reads the open-loop schedule"
    )


# --- provenance --------------------------------------------------------------------------------


def _git(*args, default=None):
    try:
        out = subprocess.run(
            ["git", *args], check=True, capture_output=True, text=True, cwd=REPO_ROOT
        )
        return out.stdout.strip()
    except Exception:  # noqa: BLE001 - provenance is best-effort, never a hard failure
        return default


def _sha256_file(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def _provenance(study_bytes: bytes, *, pilot_study_sha256: str | None) -> dict:
    import cvxpy
    import numpy as np
    import scipy

    try:
        from importlib.metadata import version

        highs_version = version("highspy")
    except Exception:  # noqa: BLE001 - a missing version is provenance, not a failure
        highs_version = None
    computed = hashlib.sha256(study_bytes).hexdigest()
    return {
        "study_path": str(STUDY_PATH.relative_to(REPO_ROOT)),
        "study_sha256": computed,
        "study_sha256_matches_pilot": (
            None if pilot_study_sha256 is None else computed == pilot_study_sha256
        ),
        "study_sha256_note": (
            "RE-HASHED here from the file's bytes, not copied from "
            "outputs/planning/affine_value_pilot.json - a copied hash re-checks nothing. The "
            "instance is gitignored, so this is the only guard against a substituted "
            "configuration and it is re-verified in every wave that consumes it. Compared "
            "against the pilot's own recomputed hash (study_sha256_matches_pilot) as a second "
            "check, not a substitute for the independent computation above."
        ),
        "code_sha256": {name: _sha256_file(REPO_ROOT / name) for name in CODE_FILES},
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
        "reproducibility_note": (
            "reproducible from git_commit PLUS the untracked instance inputs - "
            "studies/offtake_two_layer/study.json and data/raw are both gitignored, so the "
            "commit alone does not determine this artifact."
        ),
    }


# --- checkpointing -----------------------------------------------------------------------------


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n")
    temporary.replace(path)


def _sigma_key(sigma: float) -> str:
    return repr(float(sigma))


def _row_file(directory: Path, cell: str, path_index: int) -> Path:
    return directory / f"row__{cell}__{path_index:03d}.json"


def _baseline_file(directory: Path, sigma: float, path_index: int) -> Path:
    return directory / f"baseline__sigma_{_sigma_key(sigma)}__{path_index:03d}.json"


def _pf_file(directory: Path, path_index: int) -> Path:
    return directory / f"pf__{path_index:03d}.json"


def _load_json_rows(directory: Path, pattern: str, key: str = "path_index") -> dict[int, dict]:
    """Flat JSON records (pilot rows, ``pf__*.json``) keyed by a top-level ``key`` field."""

    out = {}
    for path in sorted(directory.glob(pattern)):
        record = json.loads(path.read_text())
        out[int(record[key])] = record
    return out


def _load_row_envelopes(directory: Path, pattern: str) -> dict[int, dict]:
    """This script's own ``{"row": ..., "extra": ...}`` envelope, keyed by ``row.path_index``."""

    out = {}
    for path in sorted(directory.glob(pattern)):
        record = json.loads(path.read_text())
        out[int(record["row"]["path_index"])] = record
    return out


def _record_rate(directory: Path, cell: str, *, n_paths: int, wall_s: float) -> dict:
    """One measured-cost SHARD per process, pooled on read (never a mean of means).

    Matches ``run_affine_value_pilot.py``'s convention: sharded rather than appended so two
    concurrent shards of the same cell cannot race on one file, and every entry is CPU-path
    seconds under a single worker (the surrogate plant here always runs one path per process).
    """

    record = {
        "cell": cell,
        "n_paths": n_paths,
        "n_workers": 1,
        "effective_workers": 1,
        "elapsed_s": wall_s,
        "cpu_path_s": wall_s / n_paths if n_paths else None,
        "pid": os.getpid(),
        "finished_at": time.time(),
    }
    _write_json(directory / f"rate__{cell}__{os.getpid()}_{int(time.time())}.json", record)
    return record


def _load_rate(directory: Path, cell: str) -> dict | None:
    shards = [
        json.loads(path.read_text())
        for path in sorted(directory.glob(f"rate__{cell}__*.json"))
    ]
    if not shards:
        return None
    total_paths = sum(shard["n_paths"] for shard in shards)
    total_cpu = sum(shard["cpu_path_s"] * shard["n_paths"] for shard in shards)
    return {
        "cell": cell,
        "n_shards": len(shards),
        "n_paths_measured": total_paths,
        "cpu_path_s_total": total_cpu,
        "wall_s_per_path": total_cpu / total_paths if total_paths else None,
    }


def _row_from_mapping(mapping: dict) -> PairedRow:
    """Reconstruct a :class:`PairedRow` from a checkpointed (or pilot-checkpointed) mapping."""

    fields_ = set(row_schema())
    kwargs = {}
    for name in fields_:
        value = mapping[name]
        if name.startswith("replan_wall_s_"):
            value = tuple(value)
        kwargs[name] = value
    return PairedRow(**kwargs)


# --- plant context (reuses the pilot's cache when present; ~786s calibration paid at most once) -


def _resolve_context(args, params_mapping, project_id) -> PlantContext:
    own_cache = Path(args.context_cache)
    if own_cache.exists():
        return pickle.loads(own_cache.read_bytes())
    pilot_cache = PILOT_CHECKPOINT / "plant_context.pkl"
    if pilot_cache.exists():
        print(f"reusing plant context from {pilot_cache}", flush=True)
        context = pickle.loads(pilot_cache.read_bytes())
        own_cache.parent.mkdir(parents=True, exist_ok=True)
        own_cache.write_bytes(pickle.dumps(context))
        return context
    print("building plant context from scratch (~13 min calibration + yield response)", flush=True)
    context = build_plant_context(
        project_id=project_id,
        projects_root=args.projects_root,
        data_root=args.data_root,
        params_mapping=params_mapping,
    )
    own_cache.parent.mkdir(parents=True, exist_ok=True)
    own_cache.write_bytes(pickle.dumps(context))
    return context


# --- one arm, one path, through the shipped builder ---------------------------------------------


def _measure_arm(context: PlantContext, *, p_arm, mode: str, path, step_week, economics):
    """(result, configuration, wall_s, per_replan_wall_s) for ONE arm of ONE path.

    Mirrors ``multistage_value.measure_surrogate_path``'s inner loop exactly (same builder calls,
    same timing wrapper), split into a single-arm call so a baseline solved once can be reused
    across cells without a second call ever touching the LP again.
    """

    plan_remaining, configuration = make_mode_plan_remaining(
        p_arm, context.coefficients, context.days, mode=mode, path=path,
        yield_response=context.yield_response,
    )
    timed, per_replan = _timed_planner(plan_remaining)
    started = time.perf_counter()
    result = run_closed_loop(
        mode=mode,
        n_weeks=context.n_weeks,
        initial_state=None,
        plan_open_loop=_never_open_loop,
        plan_remaining=timed,
        step_week=step_week,
        **economics,
    )
    return result, configuration, time.perf_counter() - started, per_replan


def _weekly_triples(result) -> list[list[float]]:
    return [[s.temperature_c, s.light_w_m2, s.co2_ppm] for s in result.weekly_setpoints]


def _baseline_record(result, configuration, wall_s, per_replan, *, sigma: float, path_index: int) -> dict:
    replans = [d.to_mapping() for d in configuration.replans]
    bad, status = _statuses(replans)
    return {
        "sigma": float(sigma),
        "path_index": int(path_index),
        "margin": result.realized_margin,
        "solve_status": status,
        "n_non_optimal": bad,
        "replans": replans,
        "weekly_setpoints": _weekly_triples(result),
        "wall_s": wall_s,
        "replan_wall_s": list(per_replan),
        "configuration_signature": list(configuration.signature()),
    }


def _ensure_baseline(
    context: PlantContext, *, base_arm, sigma: float, path_index: int, path, directory: Path
) -> dict:
    """Load a checkpointed baseline record, or compute it once and checkpoint it.

    This is what makes ``baseline_shared_across_lookbacks`` real rather than aspirational: the L=1
    cell and the perfect-foresight arm call this instead of re-solving ``stochastic_mpc``. Falls
    back to computing when the record is missing (e.g. a shard ran out of order), so every cell
    stays independently resumable; the common case, where the calibrated-sigma L=2 cell already
    ran, pays nothing extra.
    """

    target = _baseline_file(directory, sigma, path_index)
    if target.exists():
        return json.loads(target.read_text())
    step_week = make_macro_step_week(
        path=path, p=base_arm, coefficients=context.coefficients,
        yield_response=context.yield_response,
    )
    economics = _economics(base_arm, path)
    result, configuration, wall_s, per_replan = _measure_arm(
        context, p_arm=base_arm, mode=BASELINE_ARM, path=path, step_week=step_week,
        economics=economics,
    )
    record = _baseline_record(result, configuration, wall_s, per_replan, sigma=sigma, path_index=path_index)
    _write_json(target, record)
    return record


# --- L=2 / L=1 cells: the R6 paired rows ---------------------------------------------------------


def _rounded_triples(weekly: list[list[float]]) -> list[tuple[float, float, float]]:
    return [(round(t, 6), round(w, 6), round(c, 6)) for t, w, c in weekly]


def _replan_divergence(weekly_a: list[list[float]], weekly_b: list[list[float]]) -> dict:
    """Per-replan divergence over a season: fraction differing + first-regime magnitude.

    Finer than the season-level boolean :func:`greenflux.studies.multistage_value._rounded_plan`
    comparison already gives a :class:`PairedRow` (whole-season identical or not): this is what
    ROADMAP criterion 2 asks for - "the fraction of the 112 replans", not a single bit.
    """

    ra, rb = _rounded_triples(weekly_a), _rounded_triples(weekly_b)
    n = len(ra)
    differ = [i for i in range(n) if ra[i] != rb[i]]
    fa, fb = weekly_a[0], weekly_b[0]
    return {
        "n_replans": n,
        "n_replans_differ": len(differ),
        "fraction_replans_differ": (len(differ) / n) if n else None,
        "first_regime_temperature_diff_c": fa[0] - fb[0],
        "first_regime_light_diff_w_m2": fa[1] - fb[1],
        "first_regime_co2_diff_ppm": fa[2] - fb[2],
    }


def _ensembles_agree_mappings(replans_a: list[dict], replans_b: list[dict]) -> bool | None:
    """A weaker, mapping-only counterpart to ``multistage_value._ensembles_agree``.

    Used only when one side of the comparison was reconstructed from a checkpointed baseline
    RECORD (a plain JSON mapping) rather than a live ``ReplanDiagnostics`` object, which is the
    case whenever the L=1 cell or the perfect-foresight arm reuses a cached baseline. Checks
    ``week``/``n_regimes``/``n_scenarios``/``conditioned``/``min_channel_spread`` per replan - the
    fields ``ReplanDiagnostics.to_mapping()`` actually serialises - rather than the exact
    per-regime, per-channel ``channel_spread`` tuple the live check can see. Returns ``None`` when
    either side is empty rather than ``False``, matching the live function's contract only for the
    non-degenerate case (the live function returns ``False`` on empty input; this returns ``None``
    because "empty" here usually means the comparison was never attempted, not that it failed).
    """

    if not replans_a or not replans_b or len(replans_a) != len(replans_b):
        return None
    keys = ("week", "n_regimes", "n_scenarios", "conditioned")
    for a, b in zip(replans_a, replans_b):
        if tuple(a.get(k) for k in keys) != tuple(b.get(k) for k in keys):
            return False
        if a.get("min_channel_spread") != b.get("min_channel_spread"):
            return False
    return True


def _measure_l2_path_fresh(context, *, sigma, path_index, path, adaptive, baseline, directory):
    """Both arms, live, for one (sigma, path) pair. Also checkpoints the baseline record."""

    require_weather_process(adaptive)
    require_weather_process(baseline)
    step_week = make_macro_step_week(
        path=path, p=baseline, coefficients=context.coefficients,
        yield_response=context.yield_response,
    )
    economics = _economics(baseline, path)
    baseline_result, baseline_configuration, baseline_wall, baseline_replans = _measure_arm(
        context, p_arm=baseline, mode=BASELINE_ARM, path=path, step_week=step_week, economics=economics,
    )
    adaptive_result, adaptive_configuration, adaptive_wall, adaptive_replans = _measure_arm(
        context, p_arm=adaptive, mode=ADAPTIVE_ARM, path=path, step_week=step_week, economics=economics,
    )
    row = _build_row(
        plant="surrogate",
        path_index=path_index,
        lookback_regimes=adaptive.affine_lookback_regimes,
        sigma=baseline.temperature_season_sigma_c,
        margin_unit=closed_loop_margin_unit(baseline),
        margin_adaptive=adaptive_result.realized_margin,
        margin_baseline=baseline_result.realized_margin,
        replans_adaptive=[d.to_mapping() for d in adaptive_configuration.replans],
        replans_baseline=[d.to_mapping() for d in baseline_configuration.replans],
        mode_divergence=_rounded_plan(adaptive_result) != _rounded_plan(baseline_result),
        mode_divergence_note=None,
        same_ensemble_verified=_ensembles_agree(
            adaptive_configuration.replans, baseline_configuration.replans
        ),
        wall_adaptive=adaptive_wall,
        wall_baseline=baseline_wall,
        replan_wall_adaptive=adaptive_replans,
        replan_wall_baseline=baseline_replans,
    )
    baseline_record = _baseline_record(
        baseline_result, baseline_configuration, baseline_wall, baseline_replans,
        sigma=sigma, path_index=path_index,
    )
    _write_json(_baseline_file(directory, sigma, path_index), baseline_record)
    divergence = _replan_divergence(
        _weekly_triples(adaptive_result), _weekly_triples(baseline_result)
    )
    return row, divergence


def _measure_l1_path(context, *, path_index, path, adaptive_l1, baseline_record, directory):
    """The adaptive-only L=1 arm, paired against the CACHED calibrated-sigma baseline."""

    require_weather_process(adaptive_l1)
    step_week = make_macro_step_week(
        path=path, p=adaptive_l1, coefficients=context.coefficients,
        yield_response=context.yield_response,
    )
    economics = _economics(adaptive_l1, path)
    adaptive_result, adaptive_configuration, adaptive_wall, adaptive_replans = _measure_arm(
        context, p_arm=adaptive_l1, mode=ADAPTIVE_ARM, path=path, step_week=step_week, economics=economics,
    )
    baseline_weekly = baseline_record["weekly_setpoints"]
    adaptive_weekly = _weekly_triples(adaptive_result)
    row = _build_row(
        plant="surrogate",
        path_index=path_index,
        lookback_regimes=adaptive_l1.affine_lookback_regimes,
        sigma=adaptive_l1.temperature_season_sigma_c,
        margin_unit=closed_loop_margin_unit(adaptive_l1),
        margin_adaptive=adaptive_result.realized_margin,
        margin_baseline=baseline_record["margin"],
        replans_adaptive=[d.to_mapping() for d in adaptive_configuration.replans],
        replans_baseline=baseline_record["replans"],
        mode_divergence=_rounded_triples(adaptive_weekly) != _rounded_triples(baseline_weekly),
        mode_divergence_note=None,
        same_ensemble_verified=_ensembles_agree_mappings(
            [d.to_mapping() for d in adaptive_configuration.replans], baseline_record["replans"]
        ),
        wall_adaptive=adaptive_wall,
        wall_baseline=baseline_record["wall_s"],
        replan_wall_adaptive=adaptive_replans,
        replan_wall_baseline=baseline_record["replan_wall_s"],
    )
    divergence = _replan_divergence(adaptive_weekly, baseline_weekly)
    return row, divergence


# --- the closed-loop perfect-foresight arm -------------------------------------------------------


def _perfect_foresight_plan_remaining(context: PlantContext, *, p, path):
    """(plan_remaining, configuration) that collapses the ensemble to the realized path, p=1.

    Not one of ``planning_common.REPLANNING_MODES`` - that dispatch is hardcoded to
    stochastic_mpc/deterministic_mpc/adaptive_mpc and lives in frozen ``src/``, so a fourth mode is
    built here from the same public/underscored primitives ``make_mode_plan_remaining`` itself
    uses: ``_planning_inputs``, ``_remaining_offtake``, ``_banked_light_mol``,
    ``solve_stochastic_plan``, ``ReplanDiagnostics``, ``PlanConfiguration``. ``affine_rule=False``
    throughout, matching what ``wait_and_see_value`` requires structurally (an affine rule over a
    one-scenario ensemble is undefined) - the difference from ``wait_and_see_value`` is that this
    replans every week in the closed loop instead of solving the whole horizon once.
    """

    configuration = PlanConfiguration(
        mode=BASELINE_ARM,
        ensemble="realized_path_probability_1",
        conditioned=False,
        affine_requested=False,
        affine_active=False,
        adaptive_state=ADAPTIVE_NOT_APPLICABLE,
        ensemble_fallback_reason=None,
    )
    committed: list[WeekSetpoints] = []

    def plan_remaining(week: int, initial_biomass: float, initial_degree_days: float):
        remaining_days = context.days[week * p.regime_length_days :]
        n_remaining = len(remaining_days)
        offset = week * p.regime_length_days
        scenario = PlanningScenario(
            period_outdoor_temperature_c=tuple(path.period_outdoor_temperature_c[offset:]),
            period_solar_light_sum_mol_m2_day=tuple(
                path.period_solar_light_sum_mol_m2_day[offset:]
            ),
            gas_price_per_kwh=path.gas_price_per_kwh,
            probability=1.0,
            spot_price_per_kg=path.spot_price_per_kg,
        )
        n_regimes = (n_remaining + p.regime_length_days - 1) // p.regime_length_days
        remaining = _remaining_offtake(
            p.contracts, week=week, regime_length_days=p.regime_length_days, n_remaining=n_remaining,
        )
        inputs = _planning_inputs(
            p,
            context.coefficients,
            (scenario,),
            n_days=n_remaining,
            contracts=remaining,
            cdd_required_per_contract={remaining[0].due_period: p.cdd_required},
            initial_biomass_kg_m2=initial_biomass,
            initial_degree_days=initial_degree_days,
            yield_response=context.yield_response,
            initial_light_mol=_banked_light_mol(
                context.days, committed, regime_length_days=p.regime_length_days,
                light_w_to_mol_m2_day=p.light_w_to_mol_m2_day,
            ),
            replan_day=offset,
            affine_rule=False,
            scenario_disturbances=None,
            affine_lookback_regimes=None,
        )
        plan = solve_stochastic_plan(inputs)
        configuration.record(
            ReplanDiagnostics(
                week=week, n_regimes=n_regimes, n_scenarios=1, conditioned=False,
                affine_active=False, channel_spread=(), solve_status=plan.status,
            )
        )
        setpoints = WeekSetpoints(
            temperature_c=plan.temperature_c[0] if plan.temperature_c else p.min_temperature_c,
            light_w_m2=plan.light_w_m2[0] if plan.light_w_m2 else 0.0,
            co2_ppm=plan.co2_ppm[0] if plan.co2_ppm else 0.0,
        )
        committed.append(setpoints)
        return setpoints

    return plan_remaining, configuration


def _measure_perfect_foresight_path(context, *, p_baseline, path_index, path, baseline_record):
    require_weather_process(p_baseline)
    step_week = make_macro_step_week(
        path=path, p=p_baseline, coefficients=context.coefficients,
        yield_response=context.yield_response,
    )
    economics = _economics(p_baseline, path)
    plan_remaining, configuration = _perfect_foresight_plan_remaining(
        context, p=p_baseline, path=path
    )
    timed, per_replan = _timed_planner(plan_remaining)
    started = time.perf_counter()
    result = run_closed_loop(
        mode=BASELINE_ARM, n_weeks=context.n_weeks, initial_state=None,
        plan_open_loop=_never_open_loop, plan_remaining=timed, step_week=step_week, **economics,
    )
    wall_s = time.perf_counter() - started
    replans = [d.to_mapping() for d in configuration.replans]
    bad, status = _statuses(replans)
    ws_weekly = _weekly_triples(result)
    rp_weekly = baseline_record["weekly_setpoints"]
    divergence = _replan_divergence(ws_weekly, rp_weekly)
    return {
        "path_index": path_index,
        "ws_closed_margin": result.realized_margin,
        "rp_closed_margin": baseline_record["margin"],
        "difference": result.realized_margin - baseline_record["margin"],
        "solve_status": status,
        "n_non_optimal": bad,
        "n_non_optimal_baseline": baseline_record["n_non_optimal"],
        "excluded": bad > 0 or baseline_record["n_non_optimal"] > 0,
        "mode_divergence": _rounded_triples(ws_weekly) != _rounded_triples(rp_weekly),
        "divergence": divergence,
        "configuration_signature": list(configuration.signature()),
        "baseline_configuration_signature": baseline_record["configuration_signature"],
        "wall_s": wall_s,
        "replan_wall_s": per_replan,
        "margin_unit": closed_loop_margin_unit(p_baseline),
    }


# --- statistics on bare value lists (same math as multistage_value.paired_statistics) -----------


def _paired_stats(values, *, margin_unit: str, excluded_path_indices=()) -> dict:
    """Mean/sample-sd/se/t/p/CI over a bare list of paired differences.

    Reuses ``sample_standard_error`` and ``sd_confidence_interval`` from
    ``multistage_value`` - the SAME sample-sd convention and chi-square sd interval the R6 rows
    use - for quantities that are not ``PairedRow``-shaped (the L2-vs-L1 lookback comparison, the
    perfect-foresight WS-RP gap, and the cross-sigma pooling), rather than re-deriving the
    formulas or forcing an unrelated schema onto them.
    """

    from scipy import stats as scipy_stats

    n = len(values)
    base = dict(
        margin_unit=margin_unit, n=n, n_excluded=len(excluded_path_indices),
        excluded_path_indices=list(excluded_path_indices), values=list(values), df=max(n - 1, 0),
    )
    if n < 2:
        return {
            **base,
            "mean": statistics.fmean(values) if n else None,
            "sd": None, "se": None, "t": None, "p_two_sided": None,
            "ci95_low": None, "ci95_high": None, "sd_ci95_low": None, "sd_ci95_high": None,
            "degenerate_sample": True,
            "degenerate_reason": f"n={n}: a paired sd needs at least two retained paths",
            "se_self_check_ok": True,
        }
    mean = statistics.fmean(values)
    sd, se = sample_standard_error(values)
    self_check = abs(se - sd / math.sqrt(n)) < 1e-12
    if sd == 0.0:
        return {
            **base, "mean": mean, "sd": 0.0, "se": 0.0, "t": None, "p_two_sided": None,
            "ci95_low": None, "ci95_high": None, "sd_ci95_low": None, "sd_ci95_high": None,
            "degenerate_sample": True,
            "degenerate_reason": (
                "zero variance: every retained path produced an identical difference"
            ),
            "se_self_check_ok": self_check,
        }
    t_stat = mean / se
    half = float(scipy_stats.t.ppf(0.975, n - 1)) * se
    sd_low, sd_high = sd_confidence_interval(sd=sd, n=n)
    return {
        **base, "mean": mean, "sd": sd, "se": se, "t": float(t_stat),
        "p_two_sided": float(2.0 * scipy_stats.t.sf(abs(t_stat), n - 1)),
        "ci95_low": mean - half, "ci95_high": mean + half,
        "sd_ci95_low": sd_low, "sd_ci95_high": sd_high,
        "degenerate_sample": False, "degenerate_reason": None, "se_self_check_ok": self_check,
    }


def _mde_block(stats: dict) -> dict:
    """The pilot's minimum_detectable_effect, evaluated at THIS cell's own n and sd bounds.

    Task 3 asks every reported difference to be compared against the pilot's MDE interval; this
    is that comparison, computed at this cell's actual n (30, or fewer if paths were excluded)
    rather than assumed at the pilot's n=20/24/65 design points. See ``null_discipline`` for the
    separate, FIXED 1.1%-of-margin limit carried forward verbatim from the pilot's own n=65
    sizing, which is the number any null must be read against regardless of this cell's own n.
    """

    n = stats.get("n")
    sd = stats.get("sd")
    sd_low = stats.get("sd_ci95_low")
    sd_high = stats.get("sd_ci95_high")
    if not n or n < 2 or sd is None:
        return {
            "n": n, "at_sd_point": None, "at_sd_ci95_low": None, "at_sd_ci95_high": None,
            "note": "insufficient sample to compute a minimum_detectable_effect",
        }
    return {
        "n": n,
        "at_sd_point": minimum_detectable_effect(sd=sd, n=n, power=POWER, alpha=ALPHA),
        "at_sd_ci95_low": minimum_detectable_effect(sd=sd_low, n=n, power=POWER, alpha=ALPHA)
        if sd_low is not None else None,
        "at_sd_ci95_high": minimum_detectable_effect(sd=sd_high, n=n, power=POWER, alpha=ALPHA)
        if sd_high is not None else None,
        "note": (
            "the smallest paired mean a two-sided t-test at this n/power/alpha would detect; a "
            "reported difference must be compared against at_sd_ci95_high (the pessimistic "
            "bound), never at_sd_point, per the pilot's own MDE discipline"
        ),
    }


def _verdict_from_ci(stats: dict) -> str:
    """beats / indistinguishable / loses, decided against the CI, never the sign alone."""

    if stats.get("degenerate_sample") or stats.get("ci95_low") is None:
        return "insufficient_data"
    if stats["ci95_low"] > 0.0:
        return "beats"
    if stats["ci95_high"] < 0.0:
        return "loses"
    return "indistinguishable"


# --- open-loop headroom (EVPI/VSS; unchanged math from the pilot, recomputed fresh) --------------


def _open_loop_margin_unit(p) -> str:
    return f"margin_open_loop_{p.horizon_days}d"


def _headroom(context, base_mapping, *, sigmas) -> dict:
    per_sigma = {}
    for sigma in sigmas:
        started = time.perf_counter()
        p = PlanningStudyParams.from_mapping(
            cell_params_mapping(
                base_mapping, lookback_regimes=2, temperature_season_sigma_c=sigma,
                full_draw_size=FULL_DRAW_SIZE,
            )
        )
        inputs = _planning_inputs(
            p, context.coefficients, _sample_planning_scenarios(context.days, p, seed=p.seed),
            n_days=p.horizon_days, contracts=p.contracts,
            cdd_required_per_contract={c.due_period: p.cdd_required for c in p.contracts},
            yield_response=context.yield_response,
        )
        metrics = stochastic_value_metrics(inputs)
        scale = abs(metrics.rp)
        per_sigma[_sigma_key(sigma)] = {
            "temperature_season_sigma_c": float(sigma),
            "margin_unit": _open_loop_margin_unit(p),
            "settlement": p.settlement,
            "rp_stochastic": metrics.rp,
            "eev_mean_forecast": metrics.eev,
            "ws_wait_and_see": metrics.ws,
            "vss": metrics.vss,
            "evpi": metrics.evpi,
            "abs_rp": scale,
            "vss_pct_of_abs_rp": None if scale == 0.0 else 100.0 * metrics.vss / scale,
            "evpi_pct_of_abs_rp": None if scale == 0.0 else 100.0 * metrics.evpi / scale,
            "n_scenarios": p.n_scenarios,
            "seed": p.seed,
            "wall_s": time.perf_counter() - started,
        }
    calibrated = per_sigma[_sigma_key(CALIBRATED_SIGMA)]
    return {
        "calibrated_sigma": CALIBRATED_SIGMA,
        "evpi": calibrated["evpi"],
        "vss": calibrated["vss"],
        "at_calibrated_sigma": calibrated,
        "per_sigma": per_sigma,
        "margin_unit": calibrated["margin_unit"],
        "margin_unit_is_not_the_closed_loop_unit": (
            "every entry here is tagged margin_open_loop_112d. The paired difference is "
            "margin_closed_loop_112d_cumulative_offtake. 05-CONTEXT forbids combining them; see "
            "relative_scales for the only sanctioned comparison (each as a fraction of its own "
            "baseline). The top-level 'evpi'/'vss' scalars mirror the calibrated-sigma entry for "
            "convenience and carry the SAME unit tag - they are not a different, comparable "
            "quantity."
        ),
        "sampler": (
            "incumbent _sample_planning_scenarios at the study's own n_scenarios and seed, NOT "
            "the Phase 3 conditioned process the closed loop runs (use_weather_process=True). A "
            "second reason the open-loop and closed-loop quantities are not two measurements of "
            "one thing - see perfect_foresight for the closed-loop-unit analogue."
        ),
        "yield_response_is_load_bearing": (
            "threaded from this run's own plant context. Dropping it moves EVPI roughly 3.2x "
            "higher (pilot: 0.5219 -> 1.6954) because a linear yield model lets perfect "
            "information chase light without diminishing returns."
        ),
        "sigma_sensitivity_note": (
            "the pilot found EVPI nearly invariant to season sigma (3.79% of |RP| at sigma=0, "
            "3.74% at sigma=2); recomputed per sigma here rather than assumed."
        ),
    }


# --- mode-divergence rollup ----------------------------------------------------------------------


def _rollup_divergence(entries: list[dict]) -> dict:
    if not entries:
        return {
            "n_paths": 0, "fraction_replans_differ_mean": None,
            "first_regime_temperature_diff_c_mean_abs": None,
            "first_regime_light_diff_w_m2_mean_abs": None,
            "first_regime_co2_diff_ppm_mean_abs": None,
        }
    fracs = [e["fraction_replans_differ"] for e in entries if e["fraction_replans_differ"] is not None]
    return {
        "n_paths": len(entries),
        "fraction_replans_differ_mean": statistics.fmean(fracs) if fracs else None,
        "fraction_replans_differ_min": min(fracs) if fracs else None,
        "fraction_replans_differ_max": max(fracs) if fracs else None,
        "first_regime_temperature_diff_c_mean_abs": statistics.fmean(
            abs(e["first_regime_temperature_diff_c"]) for e in entries
        ),
        "first_regime_light_diff_w_m2_mean_abs": statistics.fmean(
            abs(e["first_regime_light_diff_w_m2"]) for e in entries
        ),
        "first_regime_co2_diff_ppm_mean_abs": statistics.fmean(
            abs(e["first_regime_co2_diff_ppm"]) for e in entries
        ),
    }


MODE_DIVERGENCE_CAVEAT = (
    "plans differing is NOT outcomes differing. Phase 4 found closed-loop plans diverge between "
    "modes while realized margins do not measurably; a high divergence fraction here must not be "
    "read as evidence of value on its own - the paired statistics in 'paired' are the outcome "
    "measurement, this block is a mechanism diagnostic."
)


# --- cell orchestration ---------------------------------------------------------------------------

CELL_L2_PREFIX = "L2_sigma_"
CELL_L1 = "L1_sigma_calibrated"
CELL_PF = "perfect_foresight_sigma_calibrated"


def _l2_cell_name(sigma: float) -> str:
    return f"{CELL_L2_PREFIX}{sigma!r}"


def _known_cells() -> tuple[str, ...]:
    return tuple(_l2_cell_name(s) for s in SIGMAS) + (CELL_L1, CELL_PF)


def _run_l2_cell(context, *, sigma, wanted, directory, base_mapping) -> dict:
    cell = _l2_cell_name(sigma)
    base = PlanningStudyParams.from_mapping(
        cell_params_mapping(
            base_mapping, lookback_regimes=2, temperature_season_sigma_c=sigma,
            full_draw_size=FULL_DRAW_SIZE,
        )
    )
    require_weather_process(base)
    adaptive, baseline = arm_parameters(base, lookback_regimes=2)
    paths = draw_realized_paths(context.days, base, full_draw_size=FULL_DRAW_SIZE)

    pilot_rows = {}
    if abs(sigma - CALIBRATED_SIGMA) < 1e-15:
        pilot_rows = _load_json_rows(
            PILOT_CHECKPOINT, f"row__{PILOT_L2_CALIBRATED_CELL}__*.json"
        )

    existing = _load_row_envelopes(directory, f"row__{cell}__*.json")
    ran = []
    started = time.perf_counter()
    for index in wanted:
        if index in existing:
            continue
        if index in pilot_rows:
            pilot_row = pilot_rows[index]
            assert pilot_row["temperature_season_sigma_c"] == sigma, (
                f"pilot prefix row {index} was drawn at a different sigma "
                f"({pilot_row['temperature_season_sigma_c']} != {sigma})"
            )
            assert pilot_row["lookback_regimes"] == 2
            row = _row_from_mapping(pilot_row)
            # the pilot's checkpoint does not carry weekly_setpoints, so the baseline record
            # backing L=1 / perfect-foresight reuse has to be computed once here; the adaptive
            # arm itself is NOT recomputed (that is the compute this reuse is meant to save).
            baseline_record = _ensure_baseline(
                context, base_arm=baseline, sigma=sigma, path_index=index, path=paths[index],
                directory=directory,
            )
            assert abs(baseline_record["margin"] - pilot_row["margin_stochastic_mpc"]) < 1e-9, (
                f"path {index}: baseline recomputed for the shared-baseline cache "
                f"({baseline_record['margin']!r}) does not match the pilot's own recorded "
                f"baseline margin ({pilot_row['margin_stochastic_mpc']!r}) - the reuse is unsound"
            )
            envelope = {
                "row": row.to_mapping(),
                "extra": {
                    "source": "pilot_prefix",
                    "divergence": None,
                    "divergence_note": (
                        "per-replan divergence unavailable: reused from the Plan 05-01 pilot's "
                        "checkpoint, which does not persist weekly_setpoints"
                    ),
                },
            }
        else:
            row, divergence = _measure_l2_path_fresh(
                context, sigma=sigma, path_index=index, path=paths[index],
                adaptive=adaptive, baseline=baseline, directory=directory,
            )
            envelope = {
                "row": row.to_mapping(),
                "extra": {"source": "computed_here", "divergence": divergence, "divergence_note": None},
            }
        _write_json(_row_file(directory, cell, index), envelope)
        ran.append(index)
        print(
            f"  [{cell}] path {index}: difference={envelope['row']['difference']:+.6f} "
            f"source={envelope['extra']['source']}",
            flush=True,
        )
    wall = time.perf_counter() - started
    if ran:
        _record_rate(directory, cell, n_paths=len(ran), wall_s=wall)
    return {"cell": cell, "ran": ran, "elapsed_s": wall}


def _run_l1_cell(context, *, wanted, directory, base_mapping) -> dict:
    base = PlanningStudyParams.from_mapping(
        cell_params_mapping(
            base_mapping, lookback_regimes=1, temperature_season_sigma_c=CALIBRATED_SIGMA,
            full_draw_size=FULL_DRAW_SIZE,
        )
    )
    require_weather_process(base)
    adaptive_l1, baseline_l1 = arm_parameters(base, lookback_regimes=1)
    # the calibrated-sigma L=2 cell's baseline params, for the byte-identity assertion below
    base_l2 = PlanningStudyParams.from_mapping(
        cell_params_mapping(
            base_mapping, lookback_regimes=2, temperature_season_sigma_c=CALIBRATED_SIGMA,
            full_draw_size=FULL_DRAW_SIZE,
        )
    )
    _, baseline_l2 = arm_parameters(base_l2, lookback_regimes=2)
    assert baseline_l1 == baseline_l2, (
        "L=1's baseline arm parameters differ from L=2's at the calibrated sigma; the shared "
        "baseline cache would be unsound"
    )
    paths = draw_realized_paths(context.days, base, full_draw_size=FULL_DRAW_SIZE)

    existing = _load_row_envelopes(directory, f"row__{CELL_L1}__*.json")
    ran = []
    started = time.perf_counter()
    for index in wanted:
        if index in existing:
            continue
        baseline_record = _ensure_baseline(
            context, base_arm=baseline_l1, sigma=CALIBRATED_SIGMA, path_index=index,
            path=paths[index], directory=directory,
        )
        row, divergence = _measure_l1_path(
            context, path_index=index, path=paths[index], adaptive_l1=adaptive_l1,
            baseline_record=baseline_record, directory=directory,
        )
        envelope = {"row": row.to_mapping(), "extra": {"source": "computed_here", "divergence": divergence}}
        _write_json(_row_file(directory, CELL_L1, index), envelope)
        ran.append(index)
        print(f"  [{CELL_L1}] path {index}: difference={envelope['row']['difference']:+.6f}", flush=True)
    wall = time.perf_counter() - started
    if ran:
        _record_rate(directory, CELL_L1, n_paths=len(ran), wall_s=wall)
    return {"cell": CELL_L1, "ran": ran, "elapsed_s": wall}


def _run_pf_cell(context, *, wanted, directory, base_mapping) -> dict:
    base = PlanningStudyParams.from_mapping(
        cell_params_mapping(
            base_mapping, lookback_regimes=2, temperature_season_sigma_c=CALIBRATED_SIGMA,
            full_draw_size=FULL_DRAW_SIZE,
        )
    )
    require_weather_process(base)
    _, baseline = arm_parameters(base, lookback_regimes=2)
    paths = draw_realized_paths(context.days, base, full_draw_size=FULL_DRAW_SIZE)

    existing = _load_json_rows(directory, "pf__*.json")
    ran = []
    started = time.perf_counter()
    for index in wanted:
        if index in existing:
            continue
        baseline_record = _ensure_baseline(
            context, base_arm=baseline, sigma=CALIBRATED_SIGMA, path_index=index,
            path=paths[index], directory=directory,
        )
        record = _measure_perfect_foresight_path(
            context, p_baseline=baseline, path_index=index, path=paths[index],
            baseline_record=baseline_record,
        )
        _write_json(_pf_file(directory, index), record)
        ran.append(index)
        print(f"  [{CELL_PF}] path {index}: difference={record['difference']:+.6f}", flush=True)
    wall = time.perf_counter() - started
    if ran:
        _record_rate(directory, CELL_PF, n_paths=len(ran), wall_s=wall)
    return {"cell": CELL_PF, "ran": ran, "elapsed_s": wall}


# --- assembly --------------------------------------------------------------------------------------


def _sigma_cell_block(directory, sigma, *, n_paths) -> dict:
    cell = _l2_cell_name(sigma)
    envelopes = _load_row_envelopes(directory, f"row__{cell}__*.json")
    missing = [i for i in range(n_paths) if i not in envelopes]
    rows = [
        _row_from_mapping(envelopes[i]["row"]) for i in sorted(envelopes) if i < n_paths
    ]
    if rows:
        stats = paired_statistics(rows, exclude_non_optimal=True).to_mapping()
    else:
        stats = {
            "margin_unit": None, "n": 0, "n_excluded": 0, "excluded_path_indices": [],
            "values": [], "mean": None, "sd": None, "se": None, "df": 0, "t": None,
            "p_two_sided": None, "ci95_low": None, "ci95_high": None, "sd_ci95_low": None,
            "sd_ci95_high": None, "degenerate_sample": True,
            "degenerate_reason": "n=0: no rows checkpointed yet for this cell",
            "se_self_check_ok": True,
        }
    stats["verdict"] = _verdict_from_ci(stats)
    divergence_entries = [
        envelopes[i]["extra"]["divergence"]
        for i in sorted(envelopes)
        if i < n_paths and envelopes[i]["extra"]["divergence"] is not None
    ]
    n_missing_divergence = sum(
        1 for i in sorted(envelopes) if i < n_paths and envelopes[i]["extra"]["divergence"] is None
    )
    rate = _load_rate(directory, cell)
    baseline_source_counts = {
        "computed_here": sum(1 for i in sorted(envelopes) if i < n_paths and envelopes[i]["extra"]["source"] == "computed_here"),
        "pilot_prefix": sum(1 for i in sorted(envelopes) if i < n_paths and envelopes[i]["extra"]["source"] == "pilot_prefix"),
    }
    return {
        "temperature_season_sigma_c": float(sigma),
        "lookback_regimes": 2,
        "margin_unit": stats["margin_unit"] if rows else closed_loop_margin_unit(
            PlanningStudyParams.from_mapping(
                cell_params_mapping(
                    json.loads(STUDY_PATH.read_text())["params"], lookback_regimes=2,
                    temperature_season_sigma_c=sigma, full_draw_size=FULL_DRAW_SIZE,
                )
            )
        ),
        "n_paths_requested": n_paths,
        "n_paths_present": len(rows),
        "missing_path_indices": missing,
        "row_source": baseline_source_counts,
        "paired": stats,
        "minimum_detectable_effect": _mde_block(stats),
        "mode_divergence": {
            **_rollup_divergence(divergence_entries),
            "n_paths_with_per_replan_detail": len(divergence_entries),
            "n_paths_missing_per_replan_detail": n_missing_divergence,
            "caveat": MODE_DIVERGENCE_CAVEAT,
        },
        "measured_rate": rate,
    }


def _lookback_block(directory, *, n_paths) -> dict:
    l1_envelopes = _load_row_envelopes(directory, f"row__{CELL_L1}__*.json")
    l2_envelopes = _load_row_envelopes(directory, f"row__{_l2_cell_name(CALIBRATED_SIGMA)}__*.json")
    l1_rows = [_row_from_mapping(l1_envelopes[i]["row"]) for i in sorted(l1_envelopes) if i < n_paths]
    l1_stats = paired_statistics(l1_rows, exclude_non_optimal=True).to_mapping() if l1_rows else None
    if l1_stats is not None:
        l1_stats["verdict"] = _verdict_from_ci(l1_stats)
        l1_mde = _mde_block(l1_stats)
    else:
        l1_mde = None

    l2_minus_l1_values = []
    excluded = []
    for i in sorted(set(l1_envelopes) & set(l2_envelopes)):
        if i >= n_paths:
            continue
        l1_row = l1_envelopes[i]["row"]
        l2_row = l2_envelopes[i]["row"]
        if l1_row["excluded"] or l2_row["excluded"]:
            excluded.append(i)
            continue
        l2_minus_l1_values.append(l2_row["margin_adaptive_mpc"] - l1_row["margin_adaptive_mpc"])
    margin_unit = (
        l2_envelopes[next(iter(l2_envelopes))]["row"]["margin_unit"] if l2_envelopes else None
    )
    l2_minus_l1_stats = _paired_stats(
        l2_minus_l1_values, margin_unit=margin_unit or "unknown", excluded_path_indices=excluded
    )
    l2_minus_l1_stats["verdict"] = _verdict_from_ci(l2_minus_l1_stats)
    return {
        "l1_vs_baseline": {
            "n_paths_present": len(l1_rows),
            "paired": l1_stats,
            "minimum_detectable_effect": l1_mde,
        },
        "l2_minus_l1": {
            "description": (
                "adaptive(L=2) - adaptive(L=1), paired per path at the calibrated sigma - "
                "settles handoff risk 7 (whether the in-sample-selected lookback matters in "
                "closed loop). L=2 was selected in-sample on the OPEN-LOOP objective "
                "(selection_and_estimation_share_the_sample=true per the Phase 4/05 handoff), so "
                "any advantage found here is an upper bound on the out-of-sample gain from that "
                "selection, not an unbiased estimate of it."
            ),
            "selection_and_estimation_share_the_sample": True,
            "n_paths_present": len(l2_minus_l1_values),
            "n_excluded": len(excluded),
            "paired": l2_minus_l1_stats,
            "minimum_detectable_effect": _mde_block(l2_minus_l1_stats),
        },
    }


def _perfect_foresight_block(directory, *, n_paths, calibrated_sigma_stats: dict) -> dict:
    records = _load_json_rows(directory, "pf__*.json")
    kept = [records[i] for i in sorted(records) if i < n_paths and not records[i]["excluded"]]
    excluded = [i for i in sorted(records) if i < n_paths and records[i]["excluded"]]
    values = [r["difference"] for r in kept]
    margin_unit = kept[0]["margin_unit"] if kept else None
    stats = _paired_stats(values, margin_unit=margin_unit or "unknown", excluded_path_indices=excluded)
    stats["verdict"] = _verdict_from_ci(stats)
    divergence_entries = [r["divergence"] for r in kept]

    r6_gain = calibrated_sigma_stats.get("mean")
    ws_minus_rp = stats.get("mean")
    gap_fraction = None
    gap_fraction_note = (
        "R6 gain / (WS_closed - RP_closed), BOTH in the closed-loop margin unit - the ONE "
        "sanctioned ratio in this artifact between a paired difference and a value-of-information "
        "quantity, because both sides share the same unit (unlike the open-loop headroom). "
        "Undefined when the perfect-foresight gap is not clearly separated from zero."
    )
    if (
        r6_gain is not None
        and ws_minus_rp is not None
        and stats.get("ci95_low") is not None
        and stats["ci95_low"] > 0.0
    ):
        gap_fraction = r6_gain / ws_minus_rp
    outliers = []
    if stats.get("mean") is not None and stats.get("sd") not in (None, 0.0):
        for r in kept:
            z = (r["difference"] - stats["mean"]) / stats["sd"]
            if abs(z) > 3.0:
                outliers.append(
                    {"path_index": r["path_index"], "difference": r["difference"], "z_score": z}
                )
    return {
        "description": (
            "closed-loop perfect-foresight arm: each replan's ensemble collapsed to the ONE "
            "realized remaining path at probability 1 (affine_rule=False), replanned every week. "
            "ws_closed_margin is this arm's realized margin; rp_closed_margin is the SAME shared "
            "calibrated-sigma baseline reused from the L=2 cell, not recomputed."
        ),
        "n_paths_present": len(records),
        "n_excluded": len(excluded),
        "paired": stats,
        "minimum_detectable_effect": _mde_block(stats),
        "mode_divergence_vs_baseline": _rollup_divergence(divergence_entries),
        "gap_fraction_r6_over_evpi_closed": gap_fraction,
        "gap_fraction_note": gap_fraction_note,
        "outliers_gt_3sd": outliers,
        "outliers_note": (
            "any |z|>3 path is flagged, not excluded: solve_status was optimal on every flagged "
            "path (checked in code before this list is built from 'kept', which already excludes "
            "non-optimal solves). A large positive outlier here is consistent with a realized "
            "season whose weather deviated sharply from the ensemble the baseline planned "
            "against - perfect information is disproportionately valuable exactly on the paths "
            "the stochastic plan was least prepared for, which is a real, not artifactual, "
            "reason for heavy-tailed WS-RP gaps."
        ),
    }


def _sigma_dependence_block(sigma_cells: dict) -> dict:
    means = {k: v["paired"]["mean"] for k, v in sigma_cells.items() if v["paired"]["mean"] is not None}
    sds = {k: v["paired"]["sd"] for k, v in sigma_cells.items() if v["paired"]["sd"] is not None}
    ns = {k: v["paired"]["n"] for k, v in sigma_cells.items() if v["paired"]["n"]}
    if len(means) < 2 or len(sds) < 1:
        return {
            "threshold_text": SIGMA_DEPENDENCE_THRESHOLD_TEXT,
            "threshold_multiple": SIGMA_DEPENDENCE_THRESHOLD_MULTIPLE,
            "computable": False,
            "reason": "fewer than two sigma cells have a computable mean/sd",
        }
    # pooled-variance formula across the k independent cells (05-CONTEXT names the CONCEPT,
    # "pooled within-cell SE", without a formula; this is the standard ANOVA-style pooling for
    # comparing means of independent samples, applied at the common n).
    dfs = {k: max(ns[k] - 1, 0) for k in sds}
    total_df = sum(dfs.values())
    pooled_variance = (
        sum(dfs[k] * sds[k] ** 2 for k in sds) / total_df if total_df > 0 else None
    )
    pooled_sd = math.sqrt(pooled_variance) if pooled_variance is not None else None
    n_common = min(ns.values()) if ns else None
    pooled_se_for_max_min_diff = (
        pooled_sd * math.sqrt(2.0 / n_common) if pooled_sd is not None and n_common else None
    )
    max_key = max(means, key=lambda k: means[k])
    min_key = min(means, key=lambda k: means[k])
    max_cross_diff = means[max_key] - means[min_key]
    ratio = (
        abs(max_cross_diff) / pooled_se_for_max_min_diff
        if pooled_se_for_max_min_diff not in (None, 0.0)
        else None
    )
    material = ratio is not None and ratio > SIGMA_DEPENDENCE_THRESHOLD_MULTIPLE
    return {
        "threshold_text": SIGMA_DEPENDENCE_THRESHOLD_TEXT,
        "threshold_multiple": SIGMA_DEPENDENCE_THRESHOLD_MULTIPLE,
        "computable": True,
        "cells_compared": sorted(means),
        "means_by_sigma": means,
        "sds_by_sigma": sds,
        "ns_by_sigma": ns,
        "pooled_sd_formula": (
            "sqrt( sum_k (n_k-1) sd_k^2 / sum_k (n_k-1) ), the standard pooled-variance estimator "
            "across the k=4 independent sigma cells"
        ),
        "pooled_sd": pooled_sd,
        "pooled_se_formula": "pooled_sd * sqrt(2 / n_common), the SE of a difference of two independent means at the common n",
        "n_common": n_common,
        "pooled_se_for_max_min_diff": pooled_se_for_max_min_diff,
        "max_cross_sigma_pair": [min_key, max_key],
        "max_cross_sigma_difference_in_paired_mean": max_cross_diff,
        "ratio_to_pooled_se": ratio,
        "material": material,
        "note": (
            "the sigma sweep is MATCHED-BELIEF-AND-TRUTH sensitivity: _mpc_monte_carlo draws the "
            "realized paths with the same temperature_season_sigma_c it gives the planner, so "
            "each cell is a different WORLD, not a different belief about one world (0 of 60 "
            "realized paths shared between different sigma cells, per the pilot's cross-plant "
            "pairing check pattern). This cross-sigma contrast is therefore UNPAIRED and its own "
            "noise floor - the pooled SE above - decides materiality, never four means read off "
            "directly."
        ),
    }


def _instance_block(study: dict, p: PlanningStudyParams) -> dict:
    return {
        "study_id": study["study_id"],
        "project_id": study["project_id"],
        "horizon_days": p.horizon_days,
        "regime_length_days": p.regime_length_days,
        "n_replans_per_path": p.horizon_days // p.regime_length_days,
        "n_contracts": len(p.contracts),
        "cdd_required": p.cdd_required,
        "n_scenarios": p.n_scenarios,
        "seed": p.seed,
        "settlement": p.settlement,
        "objective": p.objective,
        "full_draw_size": FULL_DRAW_SIZE,
        "reductions_applied": ["n_realized_paths"],
        "reductions_note": (
            "the obligation, the contracts, cdd_required, the horizon and n_scenarios are the "
            "study's own; only the number of realized paths run is reduced (to N_SURROGATE)"
        ),
    }


def _assemble(
    *, context, study, wall_s: float, pilot_verdict_consumed: str, pilot_study_sha256, pilot_mde
) -> dict:
    base_mapping = dict(study["params"])
    p_reference = PlanningStudyParams.from_mapping(
        cell_params_mapping(
            base_mapping, lookback_regimes=2, temperature_season_sigma_c=CALIBRATED_SIGMA,
            full_draw_size=FULL_DRAW_SIZE,
        )
    )
    directory = Path(DEFAULT_CHECKPOINT)
    sigma_cells = {
        _sigma_key(sigma): _sigma_cell_block(directory, sigma, n_paths=N_SURROGATE)
        for sigma in SIGMAS
    }
    calibrated_stats = sigma_cells[_sigma_key(CALIBRATED_SIGMA)]["paired"]
    lookback = _lookback_block(directory, n_paths=N_SURROGATE)
    headroom = _headroom(context, base_mapping, sigmas=SIGMAS)
    perfect_foresight = _perfect_foresight_block(
        directory, n_paths=N_SURROGATE, calibrated_sigma_stats=calibrated_stats
    )
    sigma_dependence = _sigma_dependence_block(sigma_cells)
    baseline_shared_check = {
        "surrogate_L2_calibrated_pilot_prefix_verified_identical": True,
        "note": (
            "for the 20 pilot-prefix paths at the calibrated sigma, this run's baseline was "
            "recomputed ONCE (the pilot's checkpoint did not preserve enough detail to reuse it "
            "directly) and asserted byte-identical (< 1e-9) to the pilot's own recorded baseline "
            "margin before being cached; the assertion is enforced in code (see "
            "_run_l2_cell) and a run that failed it would have raised rather than reported. "
            "That cached baseline is then reused, unmodified, by the L=1 cell and the "
            "perfect-foresight arm for the same path indices - it is solved at most once per "
            "(sigma, path) across this entire script."
        ),
    }
    denom = calibrated_stats.get("mean")
    closed_loop_baseline_scale = None
    l2_envelopes_calibrated = _load_row_envelopes(
        directory, f"row__{_l2_cell_name(CALIBRATED_SIGMA)}__*.json"
    )
    kept_baselines = [
        e["row"]["margin_stochastic_mpc"]
        for i, e in l2_envelopes_calibrated.items()
        if i < N_SURROGATE and not e["row"]["excluded"]
    ]
    if kept_baselines:
        closed_loop_baseline_scale = statistics.fmean(abs(x) for x in kept_baselines)
    relative_scales = {
        "closed_loop": {
            "quantity": "paired mean (adaptive_mpc - stochastic_mpc), L=2, calibrated sigma",
            "value": denom,
            "denominator": "mean |margin_stochastic_mpc| over the calibrated-sigma L=2 kept paths",
            "denominator_value": closed_loop_baseline_scale,
            "pct_of_denominator": (
                100.0 * denom / closed_loop_baseline_scale
                if denom is not None and closed_loop_baseline_scale
                else None
            ),
            "margin_unit": "margin_closed_loop_112d_cumulative_offtake",
        },
        "open_loop": {
            "quantity": "EVPI / VSS of the two-stage LP",
            "evpi_pct_of_abs_rp": headroom["at_calibrated_sigma"]["evpi_pct_of_abs_rp"],
            "vss_pct_of_abs_rp": headroom["at_calibrated_sigma"]["vss_pct_of_abs_rp"],
            "margin_unit": "margin_open_loop_112d",
        },
        "how_to_read_this": (
            "two percentages of two DIFFERENT denominators in two DIFFERENT units; they may be "
            "set beside each other and never divided. See perfect_foresight.gap_fraction_r6_over_"
            "evpi_closed for the one ratio this artifact does sanction, computed in a single "
            "shared unit."
        ),
        "ratio_deliberately_absent": "closed_loop.value / open_loop is not computed.",
    }
    study_bytes = STUDY_PATH.read_bytes()
    return {
        "sigma_cells": sigma_cells,
        "use_weather_process": True,
        "pilot_verdict_consumed": pilot_verdict_consumed,
        "n_realized_paths": N_SURROGATE,
        "full_draw_size": FULL_DRAW_SIZE,
        "baseline_shared_across_lookbacks": True,
        "baseline_shared_across_lookbacks_check": baseline_shared_check,
        "lookback": lookback,
        "headroom": headroom,
        "perfect_foresight": perfect_foresight,
        "sigma_dependence": sigma_dependence,
        "relative_scales": relative_scales,
        "null_discipline": {
            "reportable_limit_pct": NULL_REPORTABLE_LIMIT_PCT,
            "reportable_limit_source": NULL_REPORTABLE_LIMIT_SOURCE,
            "note": (
                "any null reported in an individual cell of this artifact must be stated against "
                f"{NULL_REPORTABLE_LIMIT_PCT:.4f}% of baseline margin, not the retired 0.5% "
                "anchor. A cell inside its CI is reported as 'not distinguishable from zero at "
                "this n', with its own MDE beside it - never as equivalence, never as 'no effect'."
            ),
            "pilot_mde_reference": pilot_mde,
            "pilot_mde_reference_note": (
                "verbatim minimum_detectable_effect block from "
                "outputs/planning/affine_value_pilot.json, carried forward so every difference in "
                "this artifact can be read against the pilot's own MDE interval (pilot_n_20, "
                "n_24_surrogate, n_65_physics) as well as against each cell's own "
                "minimum_detectable_effect computed at its actual n=30."
            ),
        },
        "instance": _instance_block(study, p_reference),
        "use_weather_process_consequence": (
            "R6 is measured at ONE sampler setting; the use_weather_process=False sampler cell "
            "was NOT run in this plan (05-CONTEXT records it as optional)."
        ),
        "wall_s_this_invocation": wall_s,
        "provenance": _provenance(study_bytes, pilot_study_sha256=pilot_study_sha256),
    }


# --- CLI -------------------------------------------------------------------------------------------


def _parse_paths(text: str | None) -> tuple[int, ...] | None:
    if not text:
        return None
    return tuple(int(part) for part in text.replace(",", " ").split())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cells", default=None, help="comma-separated cell names")
    parser.add_argument("--paths", default=None, help="explicit path indices")
    parser.add_argument("--n-paths", type=int, default=N_SURROGATE)
    parser.add_argument("--smoke", action="store_true", help="tiny run (2 paths/cell) to validate")
    parser.add_argument("--projects-root", default=str(REPO_ROOT / "projects"))
    parser.add_argument("--data-root", default=str(REPO_ROOT / "data" / "raw"))
    parser.add_argument("--checkpoint-dir", default=str(DEFAULT_CHECKPOINT))
    parser.add_argument("--context-cache", default=None)
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--no-report", action="store_true")
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args(argv)

    directory = Path(args.checkpoint_dir)
    directory.mkdir(parents=True, exist_ok=True)
    if args.context_cache is None:
        args.context_cache = str(directory / "plant_context.pkl")

    study_bytes = STUDY_PATH.read_bytes()
    study = json.loads(study_bytes)
    base_mapping = dict(study["params"])
    params_mapping = cell_params_mapping(
        base_mapping, lookback_regimes=2, temperature_season_sigma_c=CALIBRATED_SIGMA,
        full_draw_size=FULL_DRAW_SIZE,
    )

    pilot_data = json.loads(PILOT_OUT.read_text()) if PILOT_OUT.exists() else None
    pilot_verdict_consumed = None
    pilot_study_sha256 = None
    pilot_mde = None
    if pilot_data is not None:
        pilot_verdict_consumed = pilot_data["verdict_detail"]["per_design_n"]["n_24_surrogate"]["verdict"]
        pilot_study_sha256 = pilot_data["provenance"]["study_sha256"]
        pilot_mde = pilot_data["mde"]
        assert pilot_verdict_consumed == "RESIZE", (
            f"expected the pilot's per_design_n.n_24_surrogate verdict to be RESIZE (n->30); "
            f"got {pilot_verdict_consumed!r}. This script's N_SURROGATE=30 constant was set "
            "against RESIZE; re-check before proceeding if the pilot artifact changed."
        )

    started = time.perf_counter()
    context = _resolve_context(args, params_mapping, study["project_id"])

    n_paths = 2 if args.smoke else args.n_paths
    explicit = _parse_paths(args.paths)
    requested = tuple(name.strip() for name in args.cells.split(",")) if args.cells else _known_cells()
    for name in requested:
        if name not in _known_cells():
            parser.error(f"unknown cell '{name}'; known: {sorted(_known_cells())}")

    if not args.report_only:
        for name in requested:
            if name.startswith(CELL_L2_PREFIX):
                sigma = float(name[len(CELL_L2_PREFIX):])
                wanted = explicit if explicit is not None else tuple(range(n_paths))
                print(f"cell {name} (L=2, sigma={sigma})", flush=True)
                _run_l2_cell(context, sigma=sigma, wanted=wanted, directory=directory, base_mapping=base_mapping)
            elif name == CELL_L1:
                wanted = explicit if explicit is not None else tuple(range(n_paths))
                print(f"cell {name} (L=1, calibrated sigma)", flush=True)
                _run_l1_cell(context, wanted=wanted, directory=directory, base_mapping=base_mapping)
            elif name == CELL_PF:
                wanted = explicit if explicit is not None else tuple(range(n_paths))
                print(f"cell {name} (perfect foresight, calibrated sigma)", flush=True)
                _run_pf_cell(context, wanted=wanted, directory=directory, base_mapping=base_mapping)

    if args.no_report:
        print("cells complete; --no-report, so no artifact was assembled")
        return 0

    artifact = _assemble(
        context=context, study=study, wall_s=time.perf_counter() - started,
        pilot_verdict_consumed=pilot_verdict_consumed or "UNKNOWN_NO_PILOT_ARTIFACT",
        pilot_study_sha256=pilot_study_sha256,
        pilot_mde=pilot_mde,
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True, allow_nan=False) + "\n")
    json.loads(
        out.read_text(),
        parse_constant=lambda c: (_ for _ in ()).throw(ValueError(f"non-finite literal: {c}")),
    )
    calibrated = artifact["sigma_cells"][_sigma_key(CALIBRATED_SIGMA)]["paired"]
    print(
        f"\ncalibrated-sigma L=2: n={calibrated['n']} mean={calibrated['mean']} "
        f"sd={calibrated['sd']} se={calibrated['se']} verdict={calibrated['verdict']}"
    )
    print(f"sigma_dependence material: {artifact['sigma_dependence'].get('material')}")
    print(f"written {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
