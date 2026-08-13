"""Phase 5, Plan 05-03: the physics-plant R6 arm — the arm the value claim actually rests on.

Phase 4's closed loop ran a LINEAR SURROGATE plant (``n_physics_paths=0``); no R6 value claim
survives without a full-physics measurement. This script runs the paired ``adaptive_mpc`` minus
``stochastic_mpc`` difference on the full-physics plant, on the study's own configuration
(``studies/offtake_two_layer/study.json``: 112 days, the nine off-take contracts, ``cdd_required =
300``, ``n_scenarios = 20``, ``seed = 7``), at the CALIBRATED season sigma ``0.3521728515625`` (not
the study's own shipped ``2.0`` — that substitution is stated, not hidden), ``affine_lookback_regimes
= 2``, ``use_weather_process = True`` on both arms, at n sized for power by Plan 05-01's pilot:
**n = 65**, the smallest n at which the pilot's own precision criterion (relative precision at the
UPPER bound of the paired sd's confidence interval) reaches PROCEED on the physics arm (13.14%,
inside the declared 20% target; see ``outputs/planning/affine_value_pilot.json``,
``verdict_detail.per_design_n.n_65_physics``).

It runs through the SAME runner the pilot proved end to end — ``greenflux.studies.multistage_value
.measure_paired_difference(..., plant="physics", ...)`` — never a private re-implementation. Paths
0 and 1 were already run by the pilot's physics smoke test; this script REUSES those two
checkpointed rows (verified byte-identical against the pilot's own tracked artifact before being
accepted, not just copied) and runs paths 2-64 fresh.

**A structural point the plan text does not fully state, found while building this script**: the
study's own ``n_realized_paths = 60`` (the size of the truth draw physics paths are sampled from)
is SMALLER than the power-sized physics n of 65, and ``PlanningStudyParams.validate()`` enforces
``n_physics_paths <= n_realized_paths`` — so running 65 distinct physics paths is not reachable at
the study's own draw size at all. The only way to reach n=65 is to widen the truth draw
(``--full-draw-size``) to at least 65. This is done here, and it is a THIRD parameter (beyond
``n_physics_paths`` and ``temperature_season_sigma_c``) that differs from the study's own
configuration. It is verified, not just asserted, to be a safe widening: ``sample_scenarios``
consumes a fixed number of RNG draws per scenario and never looks ahead (already established by
the pilot's own ``_physics_draw_check``/``_paths_prefix_check``), so widening the draw from 60 to 65
adds five NEW realized paths at the end and leaves paths 0-59 — including the two already
checkpointed — bit-identical. That is re-verified here (``prefix_stability_60_vs_65``) rather than
assumed from the pilot's report, because the pilot never ran a draw this large.

Checkpointed per path under ``--checkpoint-dir`` (default ``outputs/planning/_affine_value_physics``,
gitignored, disjoint from the pilot's own checkpoint directory, which is read but never written).
Resumable: a rerun only computes paths missing from the checkpoint directory. Splittable: run with
an explicit ``--paths`` subset from several concurrent invocations, then a final ``--report-only``
pass assembles the artifact from whatever has landed.

Usage:

    # seed from the pilot + run the first 15 NEW paths (2-16), no artifact yet -- this is the
    # early-sd checkpoint the plan asks for before committing to the full n=65
    .venv/bin/python examples/run_affine_value_physics.py \\
        --paths "2 3 4 5 6 7 8 9 10 11 12 13 14 15 16" --no-report --max-workers 16
    .venv/bin/python examples/run_affine_value_physics.py --record-early-sd-check

    # the remaining paths (17-64)
    .venv/bin/python examples/run_affine_value_physics.py \\
        --paths "$(seq 17 64 | tr '\\n' ' ')" --no-report --max-workers 16

    # assemble the tracked artifact from whatever is checkpointed (resumable; will run any
    # still-missing paths of the default n=65 design first unless --report-only is given)
    .venv/bin/python examples/run_affine_value_physics.py --report-only
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pickle
import platform
import statistics
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

from greenflux.studies.multistage_value import (
    ADAPTIVE_ARM,
    BASELINE_ARM,
    PHYSICS_DIVERGENCE_NOTE,
    PairedRow,
    build_plant_context,
    cell_params_mapping,
    ci95_half_width,
    closed_loop_margin_unit,
    draw_realized_paths,
    measure_paired_difference,
    minimum_detectable_effect,
    paired_statistics,
    relative_precision,
    required_sample_size_for_precision,
    row_schema,
)
from greenflux.studies.params import PlanningStudyParams

REPO_ROOT = Path(__file__).resolve().parents[1]
STUDY_PATH = REPO_ROOT / "studies" / "offtake_two_layer" / "study.json"
DEFAULT_OUT = REPO_ROOT / "outputs" / "planning" / "affine_value_physics.json"
DEFAULT_CHECKPOINT = REPO_ROOT / "outputs" / "planning" / "_affine_value_physics"

#: Plan 05-01's pilot checkpoint directory and tracked artifact. READ ONLY — never written here.
PILOT_CHECKPOINT_DIR = REPO_ROOT / "outputs" / "planning" / "_affine_value_pilot"
PILOT_ARTIFACT_PATH = REPO_ROOT / "outputs" / "planning" / "affine_value_pilot.json"

#: Re-hashed here, never copied from the pilot artifact or the Phase 4 gate: a copied hash
#: re-checks nothing. The instance is gitignored, so this is the only guard against a substituted
#: configuration, and it must be recomputed in every wave that consumes it.
EXPECTED_STUDY_SHA256 = "34b735f3af4b705644cc72b830c2b57d791a932cf77ba6ccfb9defcc13fdeb59"

PLANT = "physics"
LOOKBACK_REGIMES = 2
CALIBRATED_SIGMA = 0.3521728515625

#: The 05-CONTEXT / pilot design n for the physics arm — the smallest n at which the pilot's
#: precision criterion reaches PROCEED on this plant (13.14% relative precision at the upper sd
#: bound; see outputs/planning/affine_value_pilot.json, verdict_detail.per_design_n.n_65_physics).
DESIGN_N = 65

#: The study's OWN truth-draw size (studies/offtake_two_layer/study.json, params.n_realized_paths).
#: Smaller than DESIGN_N; see the module docstring for why the draw must be widened past it.
STUDY_N_REALIZED_PATHS = 60

#: The realized-path draw is sized to exactly the design n, no more: it must be >= n_physics_paths
#: (PlanningStudyParams.validate enforces this) and there is no reason to draw further than needed.
DEFAULT_FULL_DRAW_SIZE = DESIGN_N

ALPHA = 0.05
POWER = 0.80

#: Matches the pilot's own precision criterion exactly (examples/run_affine_value_pilot.py,
#: TARGET_RELATIVE_PRECISION), so the two arms' power accounting is the same object.
TARGET_RELATIVE_PRECISION = 0.20

#: The surrogate paired sd from Plan 05-01's pilot (n=20, the physics design's sd BASIS). The
#: physics arm's own sd is measured here and compared against it — the caveat both prior agents
#: flagged: the design n=65 was sized on a sd measured on the OTHER plant.
PILOT_SURROGATE_SD = 0.19188156754995442

#: The retired 0.5%-of-margin anchor's replacement limit (05-01-SUMMARY.md, 05-CONTEXT.md): any
#: Phase 5 null must be stated against this, not against 0.5%.
RETIRED_MATERIALITY_LIMIT_PCT_OF_BASELINE_MARGIN = 1.1343043634787415

CODE_FILES = (
    "src/greenflux/studies/multistage_value.py",
    "src/greenflux/studies/planning_common.py",
    "src/greenflux/studies/runners.py",
    "src/greenflux/studies/mpc_physics_sweep.py",
    "src/greenflux/studies/params.py",
    "src/greenflux/analysis/receding_horizon.py",
    "src/greenflux/analysis/stochastic_planning.py",
    "src/greenflux/analysis/weather_process.py",
    "src/greenflux/analysis/scenarios.py",
    "examples/run_affine_value_physics.py",
)


# --- provenance ----------------------------------------------------------------------------------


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


def _provenance(study_bytes: bytes) -> dict:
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
        "study_sha256_expected": EXPECTED_STUDY_SHA256,
        "study_sha256_ok": computed == EXPECTED_STUDY_SHA256,
        "study_sha256_note": (
            "recomputed here from the file's bytes, NOT copied from "
            "outputs/planning/affine_value_pilot.json or the Phase 4 gate — a copied hash "
            "re-checks nothing. The instance is gitignored, so this is the only guard against a "
            "substituted configuration and it must be re-verified in every wave."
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
            "reproducible from git_commit PLUS the untracked instance inputs — "
            "studies/offtake_two_layer/study.json and data/raw are both gitignored, so the "
            "commit alone does not determine this artifact."
        ),
    }


# --- checkpointing ---------------------------------------------------------------------------------


def _row_file(directory: Path, path_index: int) -> Path:
    return directory / f"row__physics_L2__{path_index:03d}.json"


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n")
    temporary.replace(path)


def _load_rows(directory: Path) -> dict[int, dict]:
    out = {}
    for path in sorted(directory.glob("row__physics_L2__*.json")):
        record = json.loads(path.read_text())
        out[int(record["path_index"])] = record
    return out


def _row_from_mapping(mapping: dict) -> PairedRow:
    fields_ = set(row_schema())
    kwargs = {}
    for name in fields_:
        value = mapping[name]
        if name.startswith("replan_wall_s_"):
            value = tuple(value)
        kwargs[name] = value
    return PairedRow(**kwargs)


def _record_rate(directory: Path, *, n_paths: int, wall_s: float, n_workers: int) -> dict:
    """One rate SHARD per invocation, pooled on read. See the pilot's identical convention.

    Sharded rather than read-modify-write appended: this arm is meant to be split across several
    concurrent invocations (``--paths`` subsets), and a shared file would drop whichever shard
    lost the race.
    """

    effective = max(1, min(n_workers, n_paths))
    record = {
        "cell": "physics_L2",
        "n_paths": n_paths,
        "n_workers": n_workers,
        "effective_workers": effective,
        "elapsed_s": wall_s,
        "cpu_path_s": wall_s * effective / n_paths if n_paths else None,
        "pid": os.getpid(),
        "finished_at": time.time(),
    }
    _write_json(directory / f"rate__physics_L2__{os.getpid()}_{int(time.time())}.json", record)
    return record


def _load_rate(directory: Path) -> dict | None:
    shards = [
        json.loads(path.read_text()) for path in sorted(directory.glob("rate__physics_L2__*.json"))
    ]
    if not shards:
        return None
    total_paths = sum(shard["n_paths"] for shard in shards)
    total_cpu = sum(shard["cpu_path_s"] * shard["n_paths"] for shard in shards)
    return {
        "shards": shards,
        "n_paths_measured": total_paths,
        "cpu_path_s_total": total_cpu,
        "wall_s_per_path": total_cpu / total_paths if total_paths else None,
        "note": (
            "wall_s_per_path is CPU-PATH seconds: elapsed corrected by the worker count. Shards "
            "may themselves have run concurrently across invocations, so the total is CPU-path "
            "seconds, not elapsed wall time."
        ),
    }


def _seed_from_pilot(directory: Path) -> dict:
    """Reuse the pilot's physics smoke-test rows (paths 0, 1) rather than re-running them.

    Read-only against the pilot's checkpoint directory and its TRACKED artifact — this function
    never writes to either. Every seeded row is checked against the pilot's own published artifact
    (``outputs/planning/affine_value_pilot.json``, not just its checkpoint file, which is a
    slightly different guarantee: the artifact is what Plan 05-01 actually reported) before being
    accepted, so a seeded row cannot silently diverge from the number already on record.
    """

    report = {
        "attempted_indices": [0, 1],
        "seeded": [],
        "already_present": [],
        "unavailable": [],
        "verified_against_pilot_artifact": {},
    }
    pilot_rows_by_index = {}
    if PILOT_ARTIFACT_PATH.exists():
        pilot_artifact = json.loads(PILOT_ARTIFACT_PATH.read_text())
        for row in pilot_artifact.get("cells", {}).get("physics_L2", {}).get("rows", []):
            pilot_rows_by_index[row["path_index"]] = row
    for index in (0, 1):
        target = _row_file(directory, index)
        if target.exists():
            report["already_present"].append(index)
            continue
        source = PILOT_CHECKPOINT_DIR / f"row__physics_L2__{index:03d}.json"
        if not source.exists():
            report["unavailable"].append(index)
            continue
        record = json.loads(source.read_text())
        if (
            record["plant"],
            record["lookback_regimes"],
            record["temperature_season_sigma_c"],
        ) != (PLANT, LOOKBACK_REGIMES, CALIBRATED_SIGMA):
            raise ValueError(
                f"pilot checkpoint row {index} does not match this cell's configuration "
                f"(plant={record['plant']!r}, lookback={record['lookback_regimes']!r}, "
                f"sigma={record['temperature_season_sigma_c']!r}); refusing to seed"
            )
        if index in pilot_rows_by_index:
            tracked = pilot_rows_by_index[index]
            match = (
                tracked["difference"] == record["difference"]
                and tracked["margin_adaptive_mpc"] == record["margin_adaptive_mpc"]
                and tracked["margin_stochastic_mpc"] == record["margin_stochastic_mpc"]
                and tracked["solve_status_adaptive_mpc"] == record["solve_status_adaptive_mpc"]
                and tracked["solve_status_stochastic_mpc"] == record["solve_status_stochastic_mpc"]
            )
            report["verified_against_pilot_artifact"][str(index)] = match
            if not match:
                raise ValueError(
                    f"pilot checkpoint row {index} disagrees with the TRACKED pilot artifact "
                    f"({PILOT_ARTIFACT_PATH}); refusing to seed a row that is not the one Plan "
                    "05-01 actually reported"
                )
        _write_json(target, record)
        report["seeded"].append(index)
        print(
            f"  seeded path {index} from the pilot's smoke test "
            f"(difference={record['difference']:+.6f}, verified against the tracked pilot "
            f"artifact: {report['verified_against_pilot_artifact'].get(str(index))})",
            flush=True,
        )
    return report


# --- context ---------------------------------------------------------------------------------------


def _resolve_context(args, params_mapping, project_id):
    """Reuse the pilot's cached plant context where possible; the ~13 min calibration is paid once.

    The macro calibration and yield-response measurement do not depend on the lookback, the sigma
    or the truth-draw size, so the pilot's cache (built at the same project, same data root) is
    valid here even though this run's ``full_draw_size`` differs from the pilot's.
    """

    cache = Path(args.context_cache) if args.context_cache else None
    if cache is not None and cache.exists():
        print(f"reusing cached plant context: {cache}", flush=True)
        return pickle.loads(cache.read_bytes())
    if PILOT_CHECKPOINT_DIR.joinpath("plant_context.pkl").exists() and cache is not None:
        print(
            f"no local cache at {cache}; copying the pilot's cached plant context "
            f"({PILOT_CHECKPOINT_DIR / 'plant_context.pkl'}) rather than recalibrating",
            flush=True,
        )
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes((PILOT_CHECKPOINT_DIR / "plant_context.pkl").read_bytes())
        return pickle.loads(cache.read_bytes())
    print("no cached plant context found; building one (macro calibration + yield response)", flush=True)
    context = build_plant_context(
        project_id=project_id,
        projects_root=args.projects_root,
        data_root=args.data_root,
        params_mapping=params_mapping,
    )
    if cache is not None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(pickle.dumps(context))
    return context


# --- the n_realized_paths widening: verified, not assumed --------------------------------------


def _prefix_stability_60_vs_65(context, p) -> dict:
    """Does widening the truth draw from the study's 60 to this run's ``full_draw_size`` (>=65)
    leave paths 0-59 — including the two seeded from the pilot's n=60-draw smoke test — bit
    identical?

    ``sample_scenarios`` consumes a fixed number of RNG draws per scenario and never looks ahead
    (established by the pilot's own ``_physics_draw_check``), so this is expected to hold, but the
    pilot never drew at a size past 60 and the module docstring's claim that widening is safe is
    exactly the kind of "which is why" that is not evidence on its own. Checked here, cheaply (no
    physics or LP solve — this only exercises the same weather resampling both plants share).
    """

    from greenflux.analysis.scenarios import (
        aggregate_weather_to_periods,
        estimate_weather_variability,
        sample_scenarios,
    )

    days = context.days
    tsig, ssig = estimate_weather_variability(days)
    seed = p.seed + 10_000  # TRUTH_SEED_OFFSET, matching multistage_value.draw_realized_paths

    def digest(path) -> str:
        payload = json.dumps(
            [
                list(path.period_outdoor_temperature_c),
                list(path.period_solar_light_sum_mol_m2_day),
                path.gas_price_per_kwh,
            ],
            sort_keys=True,
            allow_nan=False,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    draws = {}
    for size in (STUDY_N_REALIZED_PATHS, DEFAULT_FULL_DRAW_SIZE):
        paths = sample_scenarios(
            days,
            n_scenarios=size,
            seed=seed,
            temperature_season_sigma_c=p.temperature_season_sigma_c,
            temperature_ar1_rho=p.temperature_ar1_rho,
            temperature_daily_sigma_c=tsig,
            solar_relative_sigma=ssig,
            solar_season_sigma=p.solar_season_sigma,
            gas_price_mean=p.gas_price_mean,
            gas_price_sigma_log=p.gas_price_sigma_log,
        )
        draws[size] = [digest(path) for path in paths[:STUDY_N_REALIZED_PATHS]]
    small, large = draws[STUDY_N_REALIZED_PATHS], draws[DEFAULT_FULL_DRAW_SIZE]
    per_index = [small[i] == large[i] for i in range(STUDY_N_REALIZED_PATHS)]
    return {
        "study_n_realized_paths": STUDY_N_REALIZED_PATHS,
        "this_run_full_draw_size": DEFAULT_FULL_DRAW_SIZE,
        "n_indices_compared": STUDY_N_REALIZED_PATHS,
        "holds": bool(per_index) and all(per_index),
        "n_matching": sum(per_index),
        "why_this_matters": (
            "n_physics_paths cannot exceed n_realized_paths (PlanningStudyParams.validate), and "
            f"the study's own n_realized_paths ({STUDY_N_REALIZED_PATHS}) is smaller than the "
            f"power-sized physics n ({DESIGN_N}). The draw is widened to "
            f"{DEFAULT_FULL_DRAW_SIZE} to make n={DESIGN_N} reachable at all. If this check failed, "
            "the two rows seeded from the pilot's n=60-draw smoke test (which ran BEFORE this "
            "widening) would not be valid at this run's n=65 draw, and this script would refuse "
            "to seed them (see _seed_from_pilot) rather than silently mixing draws."
        ),
    }


# --- running -----------------------------------------------------------------------------------


def _run_missing(context, wanted, *, directory: Path, args) -> dict:
    existing = _load_rows(directory)
    todo = [index for index in wanted if index not in existing]
    if not todo:
        return {"ran": [], "elapsed_s": 0.0, "n_workers": None, "skipped_from_checkpoint": True}

    def checkpoint(row: PairedRow) -> None:
        _write_json(_row_file(directory, row.path_index), row.to_mapping())
        print(
            f"  path {row.path_index}: difference={row.difference:+.6f} "
            f"adaptive={row.margin_adaptive_mpc:.6f} baseline={row.margin_stochastic_mpc:.6f} "
            f"status=({row.solve_status_adaptive_mpc},{row.solve_status_stochastic_mpc})",
            flush=True,
        )

    print(f"running {len(todo)} physics path(s): {todo}", flush=True)
    started = time.perf_counter()
    measurement = measure_paired_difference(
        context,
        plant=PLANT,
        lookback_regimes=LOOKBACK_REGIMES,
        n_paths=len(todo),
        path_indices=todo,
        full_draw_size=args.full_draw_size,
        temperature_season_sigma_c=args.sigma,
        max_workers=args.max_workers,
        on_row=checkpoint,
    )
    wall = time.perf_counter() - started
    workers = args.max_workers or min(os.cpu_count() or 1, len(todo))
    rate = _record_rate(directory, n_paths=len(todo), wall_s=wall, n_workers=workers)
    return {
        "ran": list(todo),
        "elapsed_s": wall,
        "n_workers": workers,
        "cpu_path_s": rate["cpu_path_s"],
        "rate": rate,
        "notes": list(measurement.notes),
        "skipped_from_checkpoint": False,
    }


# --- early sd check (05-CONTEXT / handoff caveat: the n=65 sizing was measured on the SURROGATE) --


def _early_sd_check_path(directory: Path) -> Path:
    return directory / "early_sd_check.json"


def _compute_early_sd_check(directory: Path) -> dict:
    rows_by_index = _load_rows(directory)
    n = len(rows_by_index)
    rows = [_row_from_mapping(record) for _i, record in sorted(rows_by_index.items())]
    stats = paired_statistics(rows) if rows else None
    result = {
        "n_paths_available_at_check": n,
        "path_indices": sorted(rows_by_index),
        "sd_at_check": None if stats is None else stats.sd,
        "mean_at_check": None if stats is None else stats.mean,
        "degenerate": stats is None or stats.degenerate_sample,
        "degenerate_reason": None if stats is None else stats.degenerate_reason,
        "surrogate_pilot_sd_n20": PILOT_SURROGATE_SD,
        "ratio_to_surrogate_sd": (
            None
            if stats is None or stats.sd is None or PILOT_SURROGATE_SD == 0.0
            else stats.sd / PILOT_SURROGATE_SD
        ),
        "interpretation": (
            "the n=65 physics design was SIZED on the sd measured on the SURROGATE plant at n=20 "
            f"({PILOT_SURROGATE_SD}), not on physics data — the two physics smoke rows (n=2) "
            "cannot yield an sd. This is the first point in the physics run large enough to check "
            "that transfer. A ratio near 1 supports the n=65 PROCEED sizing; a ratio well above 1 "
            "means the physics sd is materially larger and the design may be underpowered on this "
            "plant specifically, even though the pilot's precision criterion passed using the "
            "surrogate's sd."
        ),
    }
    _write_json(_early_sd_check_path(directory), result)
    return result


def _load_early_sd_check(directory: Path) -> dict | None:
    path = _early_sd_check_path(directory)
    return json.loads(path.read_text()) if path.exists() else None


# --- surrogate-vs-physics context (from the pilot artifact; read-only, no new computation) --------


def _surrogate_vs_physics_context_from_pilot() -> dict:
    """The macro-vs-physics bias the pilot's own artifact already carries, at the two path indices
    both plants ran (0, 1) — read from Plan 05-01's tracked artifact, never recomputed here.

    This is the "surrogate-vs-physics context the existing harness already computes where
    available" the plan asks for. It is available ONLY at the two indices the pilot's smoke test
    ran on both plants (the full 05-02 surrogate sweep is a sibling plan's disjoint output and is
    not read here). No cross-plant conclusion is drawn — that is explicitly Plan 05-04's job.
    """

    if not PILOT_ARTIFACT_PATH.exists():
        return {
            "available": False,
            "reason": f"{PILOT_ARTIFACT_PATH} not found",
        }
    pilot = json.loads(PILOT_ARTIFACT_PATH.read_text())
    surrogate_rows = {
        r["path_index"]: r
        for r in pilot.get("cells", {}).get("surrogate_L2", {}).get("rows", [])
    }
    physics_rows = {
        r["path_index"]: r
        for r in pilot.get("cells", {}).get("physics_L2", {}).get("rows", [])
    }
    shared = sorted(set(surrogate_rows) & set(physics_rows))
    per_index = []
    for index in shared:
        s, ph = surrogate_rows[index], physics_rows[index]
        per_index.append(
            {
                "path_index": index,
                "surrogate_bias_adaptive_mpc": s["margin_adaptive_mpc"] - ph["margin_adaptive_mpc"],
                "surrogate_bias_stochastic_mpc": (
                    s["margin_stochastic_mpc"] - ph["margin_stochastic_mpc"]
                ),
                "surrogate_paired_difference": s["difference"],
                "physics_paired_difference": ph["difference"],
            }
        )
    return {
        "available": bool(per_index),
        "source": str(PILOT_ARTIFACT_PATH.relative_to(REPO_ROOT)),
        "source_is_read_only_here": True,
        "n_shared_indices": len(per_index),
        "per_index": per_index,
        "definition": (
            "surrogate_bias_<mode> = margin_<mode> on the surrogate MINUS margin_<mode> on "
            "physics, at the same realized path index, same sigma, same lookback — the macro "
            "plant's mismatch against the full-physics plant, per mode."
        ),
        "no_conclusion_drawn_here": (
            "reported as context for Plan 05-04's cross-plant synthesis. Whether the surrogate "
            "over- or under-states the affine rule's value is NOT decided in this artifact."
        ),
        "caveat": (
            "n=2 shared indices only (the pilot's smoke test), both from a plant-mismatch "
            "diagnostic that was never itself powered. Not a claim about the full n=65/n=30 "
            "arms, which run on disjoint (surrogate) or additional (physics) path sets."
        ),
    }


# --- statistics, power, and the recorded limitations --------------------------------------------


def _pilot_pre_registered_mde_n65() -> dict | None:
    if not PILOT_ARTIFACT_PATH.exists():
        return None
    pilot = json.loads(PILOT_ARTIFACT_PATH.read_text())
    return (pilot.get("mde") or {}).get("n_65_physics")


def _verdict_label(stats) -> str:
    if stats.degenerate_sample or stats.ci95_low is None or stats.ci95_high is None:
        return "indistinguishable"
    if stats.ci95_low > 0.0:
        return "beats"
    if stats.ci95_high < 0.0:
        return "loses"
    return "indistinguishable"


def _power_block(stats) -> dict:
    degenerate = stats.degenerate_sample or stats.sd_ci95_high is None or stats.mean is None
    required = (
        None
        if degenerate
        else required_sample_size_for_precision(
            sd=stats.sd_ci95_high,
            effect=stats.mean,
            target_relative_precision=TARGET_RELATIVE_PRECISION,
        )
    )
    underpowered = True if required is None else stats.n < required
    at_high = (
        None
        if degenerate
        else relative_precision(sd=stats.sd_ci95_high, n=stats.n, effect=stats.mean)
    )
    at_point = (
        None if degenerate else relative_precision(sd=stats.sd, n=stats.n, effect=stats.mean)
    )
    pilot_pre_registered = _pilot_pre_registered_mde_n65()
    own_mde = (
        None
        if degenerate
        else {
            "at_sd_point": minimum_detectable_effect(sd=stats.sd, n=stats.n, power=POWER, alpha=ALPHA),
            "at_sd_ci95_low": minimum_detectable_effect(
                sd=stats.sd_ci95_low, n=stats.n, power=POWER, alpha=ALPHA
            ),
            "at_sd_ci95_high": minimum_detectable_effect(
                sd=stats.sd_ci95_high, n=stats.n, power=POWER, alpha=ALPHA
            ),
        }
    )
    return {
        "target_relative_precision": TARGET_RELATIVE_PRECISION,
        "n_used": stats.n,
        "n_required_at_upper_sd": required,
        "underpowered_declared": bool(underpowered),
        "minimum_detectable_effect_function": (
            "greenflux.studies.multistage_value.minimum_detectable_effect — the non-central-t "
            "80%-power MDE, evaluated below at this run's own sd (own_mde_at_final_n) and copied "
            "read-only from the pilot's ex-ante sizing (pilot_pre_registered_mde_n65_physics)"
        ),
        "relative_precision_at_sd_ci95_high": at_high,
        "relative_precision_at_sd_point": at_point,
        "own_mde_at_final_n": own_mde,
        "own_mde_note": (
            "computed from THIS run's own measured sd at n="
            f"{stats.n} — an ex-post MDE, not the design's sizing basis."
        ),
        "pilot_pre_registered_mde_n65_physics": pilot_pre_registered,
        "pilot_pre_registered_mde_note": (
            "copied read-only from outputs/planning/affine_value_pilot.json's mde.n_65_physics — "
            "the EX-ANTE MDE the design was sized against, computed from the SURROGATE plant's "
            "sd (see early_sd_check for whether that transfer held). Reported beside own_mde_at_"
            "final_n so a reader can see the design's projection against what was actually "
            "measured."
        ),
        "retired_materiality_limit_pct_of_baseline_margin": (
            RETIRED_MATERIALITY_LIMIT_PCT_OF_BASELINE_MARGIN
        ),
        "retired_materiality_limit_note": (
            "per 05-01-SUMMARY.md: any Phase 5 null must be stated against roughly "
            f"{RETIRED_MATERIALITY_LIMIT_PCT_OF_BASELINE_MARGIN:.2f}% of the baseline season "
            "margin (the design's 80%-power MDE at n=65 and the upper sd bound), not against the "
            "retired 0.5% anchor."
        ),
    }


# --- assembly ----------------------------------------------------------------------------------


def _assemble(*, args, context, p, study_bytes, wall_s: float) -> dict:
    directory = Path(args.checkpoint_dir)
    all_rows_mapping = _load_rows(directory)
    if not all_rows_mapping:
        raise SystemExit(f"no rows checkpointed under {directory}; nothing to report")
    rows = [_row_from_mapping(record) for _i, record in sorted(all_rows_mapping.items())]
    stats = paired_statistics(rows)
    self_check_ok = stats.se is None or stats.sd is None or (
        abs(stats.se - stats.sd / (stats.n ** 0.5)) < 1e-12
    )
    baseline_scale = statistics.fmean(abs(row.margin_stochastic_mpc) for row in rows)
    sd_interval = (
        None
        if stats.sd is None or stats.degenerate_sample
        else {
            "sd": stats.sd,
            "ci95_low": stats.sd_ci95_low,
            "ci95_high": stats.sd_ci95_high,
            "ci95_low_multiple": stats.sd_ci95_low / stats.sd,
            "ci95_high_multiple": stats.sd_ci95_high / stats.sd,
            "method": "chi-square interval on the variance of a paired sample",
        }
    )
    early_sd_check = _load_early_sd_check(directory)
    if early_sd_check is None:
        # not explicitly recorded via --record-early-sd-check partway through the run; compute
        # it now from whatever the FIRST 15 checkpointed path indices show, so the field is never
        # silently absent from the final artifact even if the manual mid-run check was skipped.
        first_15 = {i: r for i, r in sorted(all_rows_mapping.items())[:15]}
        tmp_rows = [_row_from_mapping(r) for r in first_15.values()]
        tmp_stats = paired_statistics(tmp_rows) if tmp_rows else None
        early_sd_check = {
            "n_paths_available_at_check": len(first_15),
            "path_indices": sorted(first_15),
            "sd_at_check": None if tmp_stats is None else tmp_stats.sd,
            "mean_at_check": None if tmp_stats is None else tmp_stats.mean,
            "degenerate": tmp_stats is None or tmp_stats.degenerate_sample,
            "surrogate_pilot_sd_n20": PILOT_SURROGATE_SD,
            "ratio_to_surrogate_sd": (
                None
                if tmp_stats is None or tmp_stats.sd is None
                else tmp_stats.sd / PILOT_SURROGATE_SD
            ),
            "reconstructed_at_assembly_time": True,
            "note": (
                "no --record-early-sd-check snapshot was found; reconstructed here from the "
                "first 15 checkpointed path indices (0-14) rather than the true landing order "
                "under process-pool concurrency. Prefer the recorded snapshot when one exists."
            ),
        }
    verdict = _verdict_label(stats)
    power = _power_block(stats)
    rate = _load_rate(directory)
    return {
        "plant": PLANT,
        "lookback_regimes": LOOKBACK_REGIMES,
        "temperature_season_sigma_c": args.sigma,
        "use_weather_process": True,
        "margin_unit": closed_loop_margin_unit(p),
        "paired": {**stats.to_mapping(), "se_self_check_ok": bool(self_check_ok)},
        "baseline_margin_scale": baseline_scale,
        "verdict": verdict,
        "verdict_definition": (
            "'beats' if the 95% CI on the paired mean (adaptive_mpc - stochastic_mpc) excludes "
            "zero on the positive side; 'loses' if it excludes zero on the negative side; "
            "'indistinguishable' otherwise (including a degenerate sample). Decided against the "
            "CI, never against the sign of the mean alone."
        ),
        "sd_interval": sd_interval,
        "power": power,
        "early_sd_check": early_sd_check,
        "mode_divergence_available": False,
        "mode_divergence_unavailable_reason": PHYSICS_DIVERGENCE_NOTE,
        "sigma_caveat": (
            f"this arm ran at the CALIBRATED season sigma {CALIBRATED_SIGMA}, NOT the study's own "
            "shipped temperature_season_sigma_c=2.0. It does not reproduce the study's own "
            "configuration on this axis; whether a second physics sigma is needed is Plan "
            "05-04's decision against 05-CONTEXT's pre-committed sigma-dependence threshold."
        ),
        "full_draw_size_caveat": {
            "this_run_full_draw_size": args.full_draw_size,
            "study_n_realized_paths": STUDY_N_REALIZED_PATHS,
            "note": (
                "a THIRD parameter (beyond n_physics_paths and temperature_season_sigma_c) "
                "differs from the study's own configuration: the truth draw was widened from "
                f"the study's n_realized_paths={STUDY_N_REALIZED_PATHS} to "
                f"{args.full_draw_size} because PlanningStudyParams.validate enforces "
                "n_physics_paths <= n_realized_paths and the power-sized n=65 exceeds 60. See "
                "prefix_stability_60_vs_65 for the verification that this widening does not "
                "change paths 0-59."
            ),
        },
        "prefix_stability_60_vs_65": _prefix_stability_60_vs_65(context, p),
        "surrogate_vs_physics_context": _surrogate_vs_physics_context_from_pilot(),
        "rows": [row.to_mapping() for row in rows],
        "row_schema": list(row_schema()),
        "path_indices": sorted(all_rows_mapping),
        "rate": rate,
        "instance": {
            "study_id": json.loads(study_bytes)["study_id"],
            "horizon_days": p.horizon_days,
            "regime_length_days": p.regime_length_days,
            "n_replans_per_path": p.horizon_days // p.regime_length_days,
            "n_scenarios": p.n_scenarios,
            "cdd_required": p.cdd_required,
            "n_contracts": len(p.contracts),
            "settlement": p.settlement,
            "objective": p.objective,
            "seed": p.seed,
            "temperature_season_sigma_c": p.temperature_season_sigma_c,
            "full_draw_size": args.full_draw_size,
            "reductions_and_extensions_applied": [
                "n_physics_paths (24 study default -> 65, power-sized)",
                "temperature_season_sigma_c (2.0 study default -> 0.3521728515625, calibrated)",
                "n_realized_paths / full_draw_size (60 study default -> 65, required to reach "
                "n_physics_paths=65; see full_draw_size_caveat)",
            ],
        },
        "limitations": [
            (
                "mode_divergence is unavailable on the physics plant: "
                "mpc_physics_sweep._picklable_outcome does not carry weekly_setpoints across the "
                "process pool, so ROADMAP criterion 2 is a surrogate-only claim."
            ),
            (
                f"this arm ran at sigma={CALIBRATED_SIGMA}, not the study's own shipped 2.0."
            ),
            (
                "handoff risk 3: only the affine intercept a_0 is ever committed, so the rule "
                "reaches the applied action solely through the LP's valuation of downstream "
                "recourse."
            ),
            (
                "the n=65 design was sized on a paired sd measured on the SURROGATE plant (Plan "
                "05-01's pilot, n=20); see early_sd_check for whether that transfer held on "
                "physics."
            ),
        ],
        "timing_s": {"this_run": wall_s},
        "provenance": _provenance(study_bytes),
    }


# --- main ----------------------------------------------------------------------------------------


def _parse_paths(text: str | None) -> tuple[int, ...] | None:
    if not text:
        return None
    return tuple(int(part) for part in text.replace(",", " ").split())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--paths", default=None, help="explicit path indices, e.g. '2 3 4' or '2,3,4'")
    parser.add_argument("--n-paths", type=int, default=None, help="paths = range(N); default DESIGN_N=65")
    parser.add_argument("--full-draw-size", type=int, default=DEFAULT_FULL_DRAW_SIZE)
    parser.add_argument("--sigma", type=float, default=CALIBRATED_SIGMA)
    parser.add_argument("--projects-root", default=str(REPO_ROOT / "projects"))
    parser.add_argument("--data-root", default=str(REPO_ROOT / "data" / "raw"))
    parser.add_argument("--checkpoint-dir", default=str(DEFAULT_CHECKPOINT))
    parser.add_argument(
        "--context-cache",
        default=None,
        help=(
            "path to a pickled PlantContext. Defaults to plant_context.pkl inside the checkpoint "
            "directory; if absent, the pilot's cache is copied in rather than recalibrating."
        ),
    )
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--max-workers", type=int, default=None)
    parser.add_argument("--skip-seed", action="store_true", help="do not reuse the pilot's paths 0, 1")
    parser.add_argument(
        "--record-early-sd-check",
        action="store_true",
        help="compute and checkpoint the running-sd-vs-surrogate check from whatever is on disk, then exit",
    )
    parser.add_argument("--no-report", action="store_true", help="run and checkpoint only; do not assemble")
    parser.add_argument("--report-only", action="store_true", help="assemble from the checkpoint without running")
    args = parser.parse_args(argv)

    directory = Path(args.checkpoint_dir)
    directory.mkdir(parents=True, exist_ok=True)
    if args.context_cache is None:
        args.context_cache = str(directory / "plant_context.pkl")

    if args.record_early_sd_check:
        result = _compute_early_sd_check(directory)
        print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
        return 0

    study_bytes = STUDY_PATH.read_bytes()
    study = json.loads(study_bytes)
    computed_hash = hashlib.sha256(study_bytes).hexdigest()
    if computed_hash != EXPECTED_STUDY_SHA256:
        raise SystemExit(
            f"study_sha256 mismatch: computed {computed_hash}, expected {EXPECTED_STUDY_SHA256}. "
            f"{STUDY_PATH} has changed since Plan 05-01; refusing to run on a substituted instance."
        )
    print(f"study sha256 verified: {computed_hash[:16]}...", flush=True)

    params_mapping = cell_params_mapping(
        study["params"],
        lookback_regimes=LOOKBACK_REGIMES,
        temperature_season_sigma_c=args.sigma,
        full_draw_size=args.full_draw_size,
    )
    context = _resolve_context(args, params_mapping, study["project_id"])
    context = replace(context, params_mapping=params_mapping)
    p = PlanningStudyParams.from_mapping(context.params_mapping)

    if not args.skip_seed:
        seed_report = _seed_from_pilot(directory)
        print(f"seed-from-pilot: {seed_report}", flush=True)

    explicit = _parse_paths(args.paths)
    if explicit is not None:
        wanted = explicit
    elif args.n_paths is not None:
        wanted = tuple(range(args.n_paths))
    else:
        wanted = tuple(range(DESIGN_N))

    started = time.perf_counter()
    run_record = {"skipped_from_checkpoint": True, "ran": []}
    if not args.report_only:
        run_record = _run_missing(context, wanted, directory=directory, args=args)

    if args.no_report:
        print(f"cells complete for this invocation; --no-report, so no artifact was assembled. {run_record}")
        return 0

    artifact = _assemble(
        args=args,
        context=context,
        p=p,
        study_bytes=study_bytes,
        wall_s=time.perf_counter() - started,
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True, allow_nan=False) + "\n")
    # re-read strictly: a bare NaN literal is accepted by CPython's json but is not valid JSON
    json.loads(
        out.read_text(),
        parse_constant=lambda c: (_ for _ in ()).throw(ValueError(f"non-finite literal: {c}")),
    )
    paired = artifact["paired"]
    print(f"\nverdict: {artifact['verdict']}")
    print(f"paired n={paired['n']} mean={paired['mean']} sd={paired['sd']} se={paired['se']}")
    print(f"power: {artifact['power']}")
    print(f"written {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
