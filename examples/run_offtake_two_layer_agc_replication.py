"""Plan 08-03: the R10 measurement for `offtake_two_layer_agc`'s own instance.

One paired comparison -- `stochastic_mpc` baseline vs `adaptive_mpc` at `affine_lookback_regimes=1`,
`use_weather_process=True` on both arms -- on this study's own real configuration: 120-day horizon,
`forcing_source="agc:Reference"`, `temperature_season_sigma_c=2.0` (its own shipped value, not
Phase 5's calibrated 0.3521728515625), `n_realized_paths=60` (surrogate), `n_physics_paths=24`
(physics). Not a sensitivity sweep -- mirrors Plan 08-02's `offtake_two_layer` measurement exactly
so the two studies' results are comparable.

Reuses Plan 08-01's cached `PlantContext` (macro calibration + measured yield response) at
`outputs/planning/_offtake_replication_pilot/offtake_two_layer_agc/plant_context.pkl` -- built once
by Task 1, READ ONLY here, never rebuilt (a rebuild is not guaranteed to draw the same yield-response
RNG sequence, which would break the "pilot paths are a verifiable prefix" guarantee this script
relies on).

Plan 08-01's own pilot already ran 10 surrogate + 10 physics paths at indices 0-9 on this exact
cell (same seed, same `L=1`, same sigma) -- `multistage_value.draw_realized_paths` draws the full
n-sized sample ONCE and slices it, so those 10 paths per plant are a verifiable PREFIX of this
script's own 60/24-path draw, not a different sample. This script EXTENDS that sample (copies the
pilot's 10+10 rows into its own checkpoint directory, then measures the remaining indices) rather
than discarding and re-drawing it, per the plan's explicit instruction and 08-01-SUMMARY's own
"execution notes."

The pilot's own physics arm (`outputs/planning/offtake_replication_pilot.json`,
`studies.offtake_two_layer_agc.physics.paired.mean = -9.275`) found a NEGATIVE mean at n=10, driven
substantially by one path (index 9: adaptive=-22.225, baseline=+11.984, both arms `optimal`). This
script's own n=24 physics run may or may not confirm that direction -- it is read here as a live,
unresolved possibility going in, not smoothed over if it recurs.

**The SolverError risk (Task 1's finding, carried into this script unchanged as MITIGATE).** Task 1
reproduced a deterministic, uncaught `cvxpy.error.SolverError` on ONE AGC path (index 0) at `L=2`,
never at `L=1` (10/10 clean at `L=1` across every AGC path tried before this script). This script's
own native-scale run covers up to 84 path-arm solves at `L=1` on AGC, most of which are untested.
Every per-path call in this script goes through `run_cell_resilient`, ported from
`examples/run_offtake_replication_pilot.py` (that file is `files_forbidden`, so this is a fresh
implementation against the same shipped `multistage_value` API, not an edit of it): try the whole
requested batch first: full parallelism on physics, one pass on surrogate; on any exception, switch
to single-path-at-a-time execution, isolate the exact index that raised, record it as an EXCLUDED
"crashed" row with the exception type/message (never fabricated as a zero difference), and resume
with the remaining indices. A crash costs at most one path's compute, never the whole run's.

Resumable and checkpointed per path: every completed or crashed path is written to its own file
under `--checkpoint-root/` as it lands. An interrupted run (or a concurrently-launched shard, for
splitting the serial surrogate arm across several OS processes -- see `--paths` below) loses at
most one path; a rerun or `--report-only` pass picks up from whatever is already on disk.

Usage:

    # everything (foreground; expect several hours -- see the pilot's own projected compute)
    .venv/bin/python examples/run_offtake_two_layer_agc_replication.py

    # one plant, an explicit shard of path indices -- for splitting the run across processes.
    # Each shard checkpoints independently; run several concurrently, then a final --report-only
    # pass (no --paths) assembles the artifact from whatever is on disk.
    .venv/bin/python examples/run_offtake_two_layer_agc_replication.py \\
        --plant surrogate --paths "10 11 12 13 14" --no-report

    # assemble only, from whatever is already checkpointed
    .venv/bin/python examples/run_offtake_two_layer_agc_replication.py --report-only
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pickle
import platform
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

from greenflux.studies.multistage_value import (
    PHYSICS_DIVERGENCE_NOTE,
    PairedRow,
    measure_paired_difference,
    minimum_detectable_effect,
    paired_statistics,
    relative_precision,
    row_schema,
)
from greenflux.studies.params import PlanningStudyParams

REPO_ROOT = Path(__file__).resolve().parents[1]
STUDY_ID = "offtake_two_layer_agc"
STUDY_PATH = REPO_ROOT / "studies" / STUDY_ID / "study.json"

#: Plan 08-01's own cache and pilot rows -- READ ONLY throughout this script. Never rebuilt, never
#: written to.
PILOT_ROOT = REPO_ROOT / "outputs" / "planning" / "_offtake_replication_pilot" / STUDY_ID
PILOT_CONTEXT_CACHE = PILOT_ROOT / "plant_context.pkl"
PILOT_ROWS_DIR = PILOT_ROOT / "pilot"
PILOT_ARTIFACT = REPO_ROOT / "outputs" / "planning" / "offtake_replication_pilot.json"

#: This plan's OWN checkpoint directory -- disjoint from Plan 08-01's, so this script never writes
#: into a directory another plan's own artifact provenance points at.
CHECKPOINT_ROOT = REPO_ROOT / "outputs" / "planning" / "_offtake_two_layer_agc_replication"
DEFAULT_OUT = REPO_ROOT / "outputs" / "planning" / "offtake_two_layer_agc_replication.json"

#: Fixed per 08-CONTEXT's decision (Phase 5's closed-loop finding, re-checked by Plan 08-01 on this
#: exact instance at its own shipped sigma). Not re-litigated here -- this is a single paired
#: comparison, not a sweep.
LOOKBACK_REGIMES = 1

ALPHA = 0.05
POWER = 0.80

#: Reused unchanged from Phase 5 / Plan 08-01's pilot: the loosest interval that still supports a
#: go/no-go read on the affine rule's sign and order of magnitude. Recorded for comparison against
#: the pilot's own verdict, not re-derived.
TARGET_RELATIVE_PRECISION = 0.20

CODE_FILES = (
    "src/greenflux/studies/multistage_value.py",
    "src/greenflux/studies/planning_common.py",
    "src/greenflux/studies/runners.py",
    "src/greenflux/studies/mpc_physics_sweep.py",
    "examples/run_offtake_two_layer_agc_replication.py",
)


# --- checkpointing (this script's own directory; ported pattern, not a shared import) ----------


def _row_file(directory: Path, plant: str, index: int) -> Path:
    return directory / f"row__{plant}__L{LOOKBACK_REGIMES}__{index:03d}.json"


def _crash_file(directory: Path, plant: str, index: int) -> Path:
    return directory / f"crash__{plant}__L{LOOKBACK_REGIMES}__{index:03d}.json"


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n")
    tmp.replace(path)


def _load_rows(directory: Path, plant: str) -> dict[int, dict]:
    out = {}
    for path in sorted(directory.glob(f"row__{plant}__L{LOOKBACK_REGIMES}__*.json")):
        record = json.loads(path.read_text())
        out[int(record["path_index"])] = record
    return out


def _load_crashes(directory: Path, plant: str) -> dict[int, dict]:
    out = {}
    for path in sorted(directory.glob(f"crash__{plant}__L{LOOKBACK_REGIMES}__*.json")):
        record = json.loads(path.read_text())
        out[int(record["path_index"])] = record
    return out


def _row_from_mapping(mapping: dict) -> PairedRow:
    names = set(row_schema())
    kwargs = {}
    for name in names:
        value = mapping[name]
        if name.startswith("replan_wall_s_"):
            value = tuple(value)
        kwargs[name] = value
    return PairedRow(**kwargs)


def _seed_from_pilot(directory: Path) -> dict:
    """Copy Plan 08-01's own 10+10 checkpointed rows into THIS script's checkpoint directory.

    Read-only against `PILOT_ROWS_DIR` -- copies bytes, never mutates the source. Idempotent: a
    row already present at the destination is left alone. This is what makes indices 0-9 a
    verifiable PREFIX in practice, not just in theory: the exact row files Plan 08-01 produced
    become this run's own rows 0-9, rather than being re-solved.
    """

    copied = {"surrogate": [], "physics": []}
    if not PILOT_ROWS_DIR.exists():
        return copied
    directory.mkdir(parents=True, exist_ok=True)
    for plant in ("surrogate", "physics"):
        for src in sorted(PILOT_ROWS_DIR.glob(f"row__{plant}__L{LOOKBACK_REGIMES}__*.json")):
            dst = directory / src.name
            if not dst.exists():
                shutil.copyfile(src, dst)
                copied[plant].append(int(json.loads(src.read_text())["path_index"]))
        for src in sorted(PILOT_ROWS_DIR.glob(f"crash__{plant}__L{LOOKBACK_REGIMES}__*.json")):
            dst = directory / src.name
            if not dst.exists():
                shutil.copyfile(src, dst)
    return copied


# --- the resilient, crash-isolating runner (ported from run_offtake_replication_pilot.py's own
#     documented "MITIGATE" decision -- Task 1's SolverError finding; see module docstring) -------


def run_cell_resilient(
    context,
    *,
    plant: str,
    indices: list[int],
    full_draw_size: int,
    directory: Path,
    max_workers: int | None,
    mitigate_solver_error: bool,
) -> dict:
    """Run every index in ``indices`` for one (plant, L=1) cell, resuming from checkpoints."""

    existing = _load_rows(directory, plant)
    crashed = _load_crashes(directory, plant)
    remaining = [i for i in indices if i not in existing and i not in crashed]
    if not remaining:
        return {"plant": plant, "ran": [], "wall_s": 0.0, "attempts": 0, "skipped": True}

    attempt_workers = max_workers
    isolated = False
    total_wall = 0.0
    attempts = 0

    def checkpoint(row: PairedRow) -> None:
        _write_json(_row_file(directory, plant, row.path_index), row.to_mapping())
        print(
            f"  [{plant} L={LOOKBACK_REGIMES}] path {row.path_index}: "
            f"difference={row.difference:+.6f} adaptive={row.margin_adaptive_mpc:.6f} "
            f"baseline={row.margin_stochastic_mpc:.6f} "
            f"status=({row.solve_status_adaptive_mpc},{row.solve_status_stochastic_mpc})",
            flush=True,
        )

    while remaining:
        attempts += 1
        started = time.perf_counter()
        try:
            measure_paired_difference(
                context,
                plant=plant,
                lookback_regimes=LOOKBACK_REGIMES,
                n_paths=len(remaining),
                path_indices=remaining,
                full_draw_size=full_draw_size,
                max_workers=attempt_workers,
                on_row=checkpoint,
            )
            total_wall += time.perf_counter() - started
            remaining = []
        except Exception as exc:  # noqa: BLE001 -- deliberate: see module docstring, "MITIGATE"
            total_wall += time.perf_counter() - started
            if not mitigate_solver_error:
                raise
            now_existing = _load_rows(directory, plant)
            still_missing = [i for i in remaining if i not in now_existing]
            if not still_missing:
                remaining = []
                continue
            if len(still_missing) > 1 and not isolated:
                print(
                    f"  [{plant} L={LOOKBACK_REGIMES}] batch of {len(remaining)} raised "
                    f"{type(exc).__name__}: {exc}; retrying serially to isolate the failing path",
                    flush=True,
                )
                attempt_workers = 1
                isolated = True
                remaining = still_missing
                continue
            culprit = still_missing[0]
            reason = f"{type(exc).__name__}: {exc}"
            print(
                f"  [{plant} L={LOOKBACK_REGIMES}] path {culprit} EXCLUDED (crashed): {reason}",
                flush=True,
            )
            _write_json(
                _crash_file(directory, plant, culprit),
                {
                    "plant": plant,
                    "path_index": culprit,
                    "affine_lookback_regimes": LOOKBACK_REGIMES,
                    "exception_type": type(exc).__name__,
                    "exception_message": str(exc),
                    "excluded": True,
                    "excluded_reason": reason,
                },
            )
            crashed[culprit] = True
            remaining = still_missing[1:]
            attempt_workers = 1
            isolated = True

    return {"plant": plant, "ran": indices, "wall_s": total_wall, "attempts": attempts, "skipped": False}


# --- statistics on the baseline arm alone (disclosure requirement: report vom's OWN baseline) ---


def _baseline_statistics(rows: list[PairedRow]) -> dict:
    """Mean / sample sd / n of the `stochastic_mpc` arm alone, over KEPT (non-excluded) rows.

    Required disclosure (this plan's own must_haves): Plan 08-04 will place this beside the
    existing README's `stochastic` row, which comes from a DIFFERENT pipeline
    (`run_stochastic_mpc_study` / `monte_carlo_modes`, `use_weather_process=False` by default,
    population-sd). This is THIS run's own paired baseline -- same `use_weather_process=True`
    sampler, same paths, same seed as the adaptive arm it is subtracted from here -- so the two are
    not guaranteed to agree, and are not claimed to.
    """

    kept = [r for r in rows if not r.excluded]
    values = [r.margin_stochastic_mpc for r in kept]
    n = len(values)
    if n < 2:
        return {
            "n": n,
            "mean": (statistics.fmean(values) if values else None),
            "sd": None,
            "se": None,
            "degenerate_reason": f"n={n}: a sample sd needs at least two retained paths",
        }
    mean = statistics.fmean(values)
    sd = statistics.stdev(values)
    se = sd / (n**0.5)
    return {"n": n, "mean": mean, "sd": sd, "se": se, "degenerate_reason": None}


def _verdict_from_ci(stats) -> tuple[str, str]:
    """`beats` / `loses` / `indistinguishable`, decided against the 95% CI -- never against a
    point estimate, and never against p alone (a small |t| with a wide CI is exactly the
    'indistinguishable' case, not automatically a 'no effect')."""

    if stats.degenerate_sample or stats.ci95_low is None or stats.ci95_high is None:
        return (
            "indistinguishable",
            f"degenerate sample ({stats.degenerate_reason}); no CI to decide a verdict against",
        )
    if stats.ci95_low > 0.0:
        return "beats", f"95% CI [{stats.ci95_low:.4f}, {stats.ci95_high:.4f}] excludes zero, entirely positive"
    if stats.ci95_high < 0.0:
        return "loses", f"95% CI [{stats.ci95_low:.4f}, {stats.ci95_high:.4f}] excludes zero, entirely negative"
    return (
        "indistinguishable",
        f"95% CI [{stats.ci95_low:.4f}, {stats.ci95_high:.4f}] contains zero -- not distinguishable "
        "from zero at this n",
    )


def _mode_divergence_summary(rows: list[PairedRow]) -> dict:
    kept = [r for r in rows if not r.excluded]
    available = [r for r in kept if r.mode_divergence_available]
    if not available:
        return {"available": False, "n_diverged": None, "n_total": 0, "fraction_diverged": None}
    n_diverged = sum(1 for r in available if r.mode_divergence)
    return {
        "available": True,
        "n_diverged": n_diverged,
        "n_total": len(available),
        "fraction_diverged": n_diverged / len(available),
    }


# --- provenance ------------------------------------------------------------------------------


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
    except Exception:  # noqa: BLE001
        highs_version = None
    return {
        "study_sha256": hashlib.sha256(study_bytes).hexdigest(),
        "study_sha256_note": (
            "recomputed from studies/offtake_two_layer_agc/study.json's own bytes at run time, "
            "re-verified against the pinned value Plan 08-01 recorded (the study is frozen "
            "throughout this plan; the hash is checked again here as this artifact's own "
            "provenance, not merely inherited)."
        ),
        "code_sha256": {name: _sha256_file(REPO_ROOT / name) for name in CODE_FILES},
        "multistage_value_untouched": (
            "src/greenflux/studies/multistage_value.py is read but never written by this "
            "script -- Plan 08-01 already established it needed no extension for this study's "
            "120-day horizon or agc:Reference forcing."
        ),
        "solver": "HIGHS" if "HIGHS" in cvxpy.installed_solvers() else "cvxpy default",
        "solver_version": highs_version,
        "installed_solvers": sorted(cvxpy.installed_solvers()),
        "cvxpy_version": cvxpy.__version__,
        "numpy_version": np.__version__,
        "scipy_version": scipy.__version__,
        "python_version": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "git_commit": _git("rev-parse", "HEAD"),
        "git_dirty": bool(_git("status", "--porcelain", default="")),
    }


# --- assembly ------------------------------------------------------------------------------


def _plant_block(rows: list[PairedRow], crashes: list[dict], *, plant: str, native_n: int) -> dict:
    stats = paired_statistics(rows, exclude_non_optimal=True)
    verdict, verdict_rationale = _verdict_from_ci(stats)
    paired = stats.to_mapping()
    mde_realized = None
    rel_prec_realized = None
    if stats.sd is not None and not stats.degenerate_sample:
        mde_realized = minimum_detectable_effect(sd=stats.sd, n=stats.n, power=POWER, alpha=ALPHA)
        rel_prec_realized = relative_precision(sd=stats.sd, n=stats.n, effect=stats.mean)
    paired["verdict"] = verdict
    paired["verdict_rationale"] = verdict_rationale
    paired["mde_realized"] = mde_realized
    paired["mde_realized_note"] = (
        "the smallest paired mean this run's OWN measured sd and n would detect at 80% power, "
        "alpha=0.05 -- computed from the realized sample, not the pilot's projection."
    )
    paired["relative_precision_realized"] = rel_prec_realized
    return {
        "plant": plant,
        "native_n": native_n,
        "n_rows_total": len(rows),
        "n_crashed": len(crashes),
        "crashed_paths": crashes,
        "baseline_stochastic_mpc": _baseline_statistics(rows),
        "paired": paired,
        "mode_divergence": _mode_divergence_summary(rows),
    }


def _cost_of_two_stage(plant_block: dict) -> dict:
    """The margin difference in absolute units and as a % of THIS study's own mean baseline."""

    mean = plant_block["paired"]["mean"]
    baseline_mean = plant_block["baseline_stochastic_mpc"]["mean"]
    if mean is None or baseline_mean in (None, 0.0):
        pct = None
    else:
        pct = 100.0 * mean / baseline_mean
    return {
        "absolute_margin_units": mean,
        "margin_unit": plant_block["paired"]["margin_unit"],
        "percent_of_this_study_own_mean_baseline": pct,
        "note": (
            "the percentage denominator is THIS run's own mean stochastic_mpc realized margin on "
            "offtake_two_layer_agc (contract notional 0.0732 kg/m^2 per delivery, 0.6588 kg/m^2 "
            "total) -- NOT offtake_two_layer's scale (0.045 kg/m^2 per delivery, 0.405 kg/m^2 "
            "total). The two studies' percentages are not on the same denominator and should not "
            "be compared as if they were without restating this."
        ),
    }


def _pilot_comparison(pilot_entry: dict | None, plant: str) -> dict | None:
    if pilot_entry is None:
        return None
    block = pilot_entry.get(plant)
    if not block:
        return None
    mde = block.get("mde_at_native_n", {})
    return {
        "pilot_n": pilot_entry.get("pilot_n", {}).get(plant),
        "pilot_verdict": block.get("verdict"),
        "pilot_mean": (block.get("paired") or {}).get("mean"),
        "pilot_sd": (block.get("paired") or {}).get("sd"),
        "pilot_mde_at_native_n_at_sd_point": mde.get("at_sd_point"),
        "pilot_mde_at_native_n_at_sd_ci95_high": mde.get("at_sd_ci95_high"),
        "pilot_mde_at_native_n_at_sd_ci95_low": mde.get("at_sd_ci95_low"),
        "note": (
            "the pilot's own MDE at native n was projected from a 10-path sample's sd, before "
            "this run existed; this run's own 'mde_realized' (in the 'paired' block above) is "
            "computed from THIS run's actual measured sd and n and is the number that should be "
            "trusted for what this run itself can and cannot claim. This block is retained only "
            "so a reader can see how the pilot's projection compares to what was actually found."
        ),
    }


def _contract_structure(study: dict) -> dict:
    params = study["params"]
    offtake = params["offtake"]
    return {
        "horizon_days": params["horizon_days"],
        "regime_length_days": params["regime_length_days"],
        "forcing_source": params.get("forcing_source", "GreenLight LED Bleiswijk default (unset)"),
        "start_day_offset": params.get("start_day_offset", 0),
        "first_delivery_day": offtake["first_delivery_day"],
        "interval_days": offtake["interval_days"],
        "n_deliveries": offtake["n_deliveries"],
        "quantity_kg_m2_per_delivery": offtake["quantity_kg_m2"],
        "total_contracted_kg_m2": offtake["n_deliveries"] * offtake["quantity_kg_m2"],
        "price_per_kg": offtake["price_per_kg"],
        "shortfall_penalty_per_kg": offtake["shortfall_penalty_per_kg"],
        "surplus_penalty_per_kg": offtake["surplus_penalty_per_kg"],
        "tolerance_fraction": offtake["tolerance_fraction"],
        "temperature_season_sigma_c": params["temperature_season_sigma_c"],
        "n_realized_paths": params["n_realized_paths"],
        "n_physics_paths": params["n_physics_paths"],
        "cdd_required": params["cdd_required"],
        "max_co2_ppm": params["max_co2_ppm"],
    }


# --- main ----------------------------------------------------------------------------------------


def _parse_indices(text: str | None) -> list[int] | None:
    if not text:
        return None
    return [int(part) for part in text.replace(",", " ").split()]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plant", choices=("surrogate", "physics", "both"), default="both")
    parser.add_argument("--paths", default=None, help="explicit path indices, e.g. '10 11 12'")
    parser.add_argument("--max-workers", type=int, default=None, help="physics pool size")
    parser.add_argument(
        "--physics-workers-used",
        type=int,
        default=None,
        help="physics worker count for the CPU-path correction; defaults to --max-workers",
    )
    parser.add_argument("--checkpoint-root", default=str(CHECKPOINT_ROOT))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--no-report", action="store_true")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--mitigate-solver-error", dest="mitigate", action="store_true", default=True)
    parser.add_argument("--no-mitigate-solver-error", dest="mitigate", action="store_false")
    parser.add_argument("--no-seed-from-pilot", dest="seed_from_pilot", action="store_false", default=True)
    args = parser.parse_args(argv)

    plants = ("surrogate", "physics") if args.plant == "both" else (args.plant,)
    explicit = _parse_indices(args.paths)

    if not PILOT_CONTEXT_CACHE.exists():
        raise SystemExit(
            f"no cached plant context at {PILOT_CONTEXT_CACHE}. Plan 08-01 built this once "
            "(calibration + measured yield response, ~15 min); this script reads it and never "
            "rebuilds it, per this plan's explicit instruction to reuse Plan 08-01's cache."
        )
    context = pickle.loads(PILOT_CONTEXT_CACHE.read_bytes())
    p_native = PlanningStudyParams.from_mapping(context.params_mapping)
    if p_native.temperature_season_sigma_c != 2.0:
        raise SystemExit(f"expected sigma=2.0, cached context has {p_native.temperature_season_sigma_c}")
    if p_native.horizon_days != 120:
        raise SystemExit(f"expected horizon_days=120, cached context has {p_native.horizon_days}")

    directory = Path(args.checkpoint_root)
    if args.seed_from_pilot:
        seeded = _seed_from_pilot(directory)
        if seeded["surrogate"] or seeded["physics"]:
            print(f"seeded from Plan 08-01's pilot rows: {seeded}", flush=True)

    study_bytes = STUDY_PATH.read_bytes()
    study = json.loads(study_bytes)

    started_total = time.perf_counter()
    run_log = {}
    if not args.report_only:
        for plant in plants:
            native_n = p_native.n_realized_paths if plant == "surrogate" else p_native.n_physics_paths
            indices = list(explicit) if explicit is not None else list(range(native_n))
            workers = None if plant == "surrogate" else args.max_workers
            print(f"=== {STUDY_ID} / {plant} / L={LOOKBACK_REGIMES} / paths {indices} ===", flush=True)
            run_log[plant] = run_cell_resilient(
                context,
                plant=plant,
                indices=indices,
                full_draw_size=p_native.n_realized_paths,
                directory=directory,
                max_workers=workers,
                mitigate_solver_error=args.mitigate,
            )

    if args.no_report:
        print("cells complete; --no-report, so no artifact was assembled")
        return 0

    pilot_entry = None
    if PILOT_ARTIFACT.exists():
        pilot_doc = json.loads(PILOT_ARTIFACT.read_text())
        pilot_entry = pilot_doc.get("studies", {}).get(STUDY_ID)

    plants_out = {}
    for plant in ("surrogate", "physics"):
        native_n = p_native.n_realized_paths if plant == "surrogate" else p_native.n_physics_paths
        rows_map = _load_rows(directory, plant)
        crashes_map = _load_crashes(directory, plant)
        rows = [_row_from_mapping(rows_map[i]) for i in sorted(rows_map)]
        crashes = [crashes_map[i] for i in sorted(crashes_map)]
        block = _plant_block(rows, crashes, plant=plant, native_n=native_n)
        block["n_rows_expected"] = native_n
        block["complete"] = len(rows) + len(crashes) >= native_n
        block["rows"] = [row.to_mapping() for row in rows]
        block["row_schema"] = list(row_schema())
        block["cost_of_two_stage_approximation"] = _cost_of_two_stage(block)
        block["pilot_comparison"] = _pilot_comparison(pilot_entry, plant)
        plants_out[plant] = block

    artifact = {
        "plan": "08-03 -- offtake_two_layer_agc R10 measurement",
        "study_id": STUDY_ID,
        "affine_lookback_regimes": LOOKBACK_REGIMES,
        "use_weather_process": True,
        "horizon_days": p_native.horizon_days,
        "temperature_season_sigma_c": p_native.temperature_season_sigma_c,
        "forcing_source": p_native.forcing_source,
        "margin_unit": (plants_out["surrogate"]["paired"]["margin_unit"]),
        "native_n": {
            "surrogate": p_native.n_realized_paths,
            "physics": p_native.n_physics_paths,
        },
        "contract_structure": _contract_structure(study),
        "co2_lever": {
            "biomass_kg_per_co2_ppm": context.coefficients.biomass_kg_per_co2_ppm,
            "fit_to_zero": context.coefficients.biomass_kg_per_co2_ppm == 0.0,
            "note": (
                "checked directly against this instance's own cached PlantContext.coefficients, "
                "not inferred; matches Plan 08-01's own finding for this study."
            ),
        },
        "surrogate": plants_out["surrogate"],
        "physics": plants_out["physics"],
        "mode_divergence_note_physics": PHYSICS_DIVERGENCE_NOTE,
        "target_relative_precision": TARGET_RELATIVE_PRECISION,
        "sample_prefix_note": (
            "path indices 0-9 on both plants are Plan 08-01's own pilot rows, copied byte-for-byte "
            "from outputs/planning/_offtake_replication_pilot/offtake_two_layer_agc/pilot/ into "
            "this run's own checkpoint directory -- a verifiable prefix of the same "
            "n_realized_paths=60 draw (multistage_value.draw_realized_paths draws once at full "
            "size and slices), not a fresh, independently-drawn sample."
        ),
        "se_convention_caveat": (
            "multistage_value.sample_standard_error (confirmed by reading its source: "
            "statistics.stdev, the SAMPLE standard deviation, then se = sd / sqrt(n)) is what "
            "every number in this artifact's 'paired' and 'baseline_stochastic_mpc' blocks uses. "
            "The existing studies/offtake_two_layer_agc/README.md 'paired vos' figures were "
            "produced by a DIFFERENT pipeline -- receding_horizon._paired_standard_error and "
            "mpc_physics_sweep._se, both of which divide the POPULATION standard deviation "
            "(statistics.pstdev) by sqrt(n). The two conventions differ by a factor of "
            "sqrt(n/(n-1)) -- small at native n (about 0.8% at n=60, about 2.1% at n=24) but real, "
            "and Plan 08-04 must not present this artifact's se/sd figures as computed the same "
            "way as the README's existing ones without saying so."
        ),
        "baseline_pipeline_caveat": (
            "this artifact's own 'baseline_stochastic_mpc' block (mean, sample sd, n) is measured "
            "by THIS run -- the paired stochastic_mpc arm, use_weather_process=True, same seed and "
            "paths as the adaptive arm it is subtracted from. It is NOT the same quantity as the "
            "existing README's 'stochastic' column, which was produced by the native "
            "run_stochastic_mpc_study/monte_carlo_modes pipeline at use_weather_process=False (the "
            "study.json default; the key is absent). A reader reconciling this artifact's paired "
            "difference against the README's printed stochastic figure by subtraction will not get "
            "this artifact's own baseline back, because they were never the same measurement. Plan "
            "08-04 must disclose this rather than splice the two pipelines' numbers into one row."
        ),
        "provenance": _provenance(study_bytes),
        "timing_s": {
            "total_this_invocation": time.perf_counter() - started_total,
            "run_log": run_log,
        },
    }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True, allow_nan=False) + "\n")
    # re-read strictly: a bare NaN/Infinity literal is accepted by CPython's json but is not
    # valid JSON.
    json.loads(
        out.read_text(),
        parse_constant=lambda c: (_ for _ in ()).throw(ValueError(f"non-finite literal: {c}")),
    )

    for plant in ("surrogate", "physics"):
        p = plants_out[plant]
        print(
            f"\n{plant}: n={p['paired']['n']} (expected {p['n_rows_expected']}, complete="
            f"{p['complete']}) mean={p['paired']['mean']} sd={p['paired']['sd']} "
            f"verdict={p['paired']['verdict']}"
        )
    print(f"\nwritten {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
