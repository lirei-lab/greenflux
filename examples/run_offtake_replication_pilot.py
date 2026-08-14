"""Plan 08-01 Task 2: the dual-instance pilot.

Measures, on EACH real off-take study independently, whether Wave 2's native scale
(``n_realized_paths=60`` surrogate, ``n_physics_paths=24`` physics -- both read from the study's
own ``study.json``, never hardcoded) is adequately powered to answer R10, before Wave 2 spends the
full ~12+ CPU-path-hour budget finding that out itself.

Two studies, run and sized SEPARATELY -- ``studies/offtake_two_layer`` (112 d, GreenLight LED
Bleiswijk, falling light) and ``studies/offtake_two_layer_agc`` (120 d, ``agc:Reference``, rising
light, a different contract quantity). Nothing is transferred from one study to the other, or from
Phase 5's ``offtake_two_layer``-only rate/variance numbers: every rate, every sd, every CI and
every verdict in this file's artifact is measured on the instance it is reported against.

Reuses Task 1's cached ``PlantContext`` (calibration + measured yield response) at
``outputs/planning/_offtake_replication_pilot/{study_id}/plant_context.pkl`` -- built once, ~15
min each, and NOT rebuilt here. If a cache is missing this script raises rather than silently
paying for a rebuild, because a rebuilt context is not guaranteed bit-identical to Task 1's (RNG
draws in the yield-response measurement) and this pilot's paths must be a verifiable prefix of
whatever Plans 08-02/08-03 draw from the SAME cached context.

Fixed at ``affine_lookback_regimes=1`` throughout (Task 1's bounded sigma check already confirmed
``L=1`` beats ``L=2`` in direction on both studies at each study's own shipped
``temperature_season_sigma_c=2.0`` -- this plan does not re-litigate that). ``use_weather_process``
is always True (enforced by the runner itself, ``multistage_value.require_weather_process``).

What this script measures per study, independently:

- **Rates.** The pilot sample itself (10 surrogate / 10 physics paths -- see ``N_SURROGATE_PILOT``
  / ``N_PHYSICS_PILOT`` below) IS the "handful of timed paths, not the full n" the plan calls for:
  the native n (60 / 24) is never run here, only measured and projected from this smaller sample.
- **A paired sd with a 95% chi-square CI**, computed by ``multistage_value.paired_statistics`` /
  ``sd_confidence_interval`` -- reusing Phase 5's own machinery unmodified, per this plan's
  explicit instruction not to rebuild the statistical framework.
- **MDE at each study's own native n** (60 surrogate, 24 physics), at the sd point estimate AND at
  the upper/lower 95% bounds -- so a null claim downstream can only claim what the UPPER bound
  supports, exactly Phase 5's own discipline.
- **A PROCEED / RESIZE / UNDERPOWERED / BUDGET_EXCEEDED verdict per (study, plant)**, using Phase
  5's own rule unchanged: relative precision (``ci95_half_width / |mean|``) at or below
  ``TARGET_RELATIVE_PRECISION=0.20`` at the UPPER sd bound, AND the interval excludes zero.
  BUDGET_EXCEEDED is never emitted here: unlike Phase 5's own pilot, no CPU/wall-hour ceiling was
  declared anywhere in this phase's ``.planning`` documents (08-CONTEXT's compute table is
  explicitly a "rough projection, stated as unreliable," not a budget). Inventing a threshold this
  file was never told would be exactly the kind of un-lineaged number CLAUDE.md forbids, so the
  projected native-scale compute is reported plainly instead, for Plans 08-02/08-03 to weigh
  against their own schedule.
- A per-study **verdict** that is the WORST of its two plants' verdicts (UNDERPOWERED > RESIZE >
  PROCEED), because a study is not adequately powered if either of its two arms is not.
- The study's own **contract structure** (delivery count, quantity, horizon, forcing source) read
  directly from ``study.json``, so a reader can see the two instances are genuinely different.
- Whether the **CO2 lever fit to zero** on this instance -- checked directly against the cached
  ``PlantContext.coefficients.biomass_kg_per_co2_ppm``, not inferred.

**The SolverError risk (Task 1's finding, this task's decision): MITIGATE.** Task 1 reproduced a
deterministic, uncaught ``cvxpy.error.SolverError`` on ONE AGC path (index 0) at ``L=2``, never at
``L=1`` (10/10 clean at ``L=1`` across every AGC path Task 1 tried). This pilot's own native-scale
projection covers up to 84 path-arm solves at ``L=1`` on AGC alone, of which only 10 had been
tried before this task started -- an untested fragility on some other path is a real, if probably
small, risk, and `analysis/stochastic_planning.py::_solve` (forbidden to touch) has no exception
handling around the HIGHS call anywhere in the shipped harness. Rather than accept that risk
silently, every per-path call in this script goes through ``run_cell_resilient``: an OUTER retry
loop that (1) tries the whole requested batch at full parallelism (physics) or in one pass
(surrogate) -- the fast path, expected to succeed every time given the 10/10 record -- and (2) on
ANY exception, switches to single-path-at-a-time execution so the checkpoint state after each
completed path is unambiguous, isolates the exact index that raised, records it as an EXCLUDED
"crashed" row with the exception type/message (never fabricated as a zero difference), and resumes
with the remaining indices. A crash therefore costs at most one path's compute, never the batch's,
and is visible in the artifact under ``studies.<id>.<plant>.crashed_paths`` rather than silently
lowering n. This is entirely additive, lives only in this file, and touches nothing under
``analysis/`` or ``studies/{params,planning_common,runners,mpc_physics_sweep}.py``.

Resumable and checkpointed per (study, plant, path): every completed or crashed path is written to
its own file under ``--checkpoint-root/<study_id>/pilot/`` as it lands, so an interrupted run loses
at most one path and a rerun (or a `--report-only` pass) picks up from what is already on disk.

Usage:

    # both studies, both plants, the full pilot sample (foreground; expect roughly two hours)
    .venv/bin/python examples/run_offtake_replication_pilot.py

    # one study, one plant, explicit path indices -- for splitting a long arm across processes.
    # Each shard checkpoints independently; run several concurrently, then a final --report-only
    # pass (no --paths) assembles the artifact from whatever is on disk.
    .venv/bin/python examples/run_offtake_replication_pilot.py \\
        --studies offtake_two_layer_agc --plant physics --paths "0 1 2" --no-report

    # assemble only, from whatever is already checkpointed
    .venv/bin/python examples/run_offtake_replication_pilot.py --report-only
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
from pathlib import Path

from greenflux.studies.multistage_value import (
    PairedRow,
    ci95_half_width,
    measure_paired_difference,
    minimum_detectable_effect,
    paired_statistics,
    relative_precision,
    required_sample_size_for_precision,
    row_schema,
)
from greenflux.studies.params import PlanningStudyParams

REPO_ROOT = Path(__file__).resolve().parents[1]

#: Both studies, read-only throughout. Never written by this script.
STUDY_PATHS = {
    "offtake_two_layer": REPO_ROOT / "studies" / "offtake_two_layer" / "study.json",
    "offtake_two_layer_agc": REPO_ROOT / "studies" / "offtake_two_layer_agc" / "study.json",
}

#: Task 1's own checkpoint directory. The plant_context.pkl files under here are READ, never
#: rebuilt -- see the module docstring. This script's own row/crash checkpoints live in a "pilot"
#: subdirectory so they are never mistaken for Task 1's context cache.
CHECKPOINT_ROOT = REPO_ROOT / "outputs" / "planning" / "_offtake_replication_pilot"
DEFAULT_OUT = REPO_ROOT / "outputs" / "planning" / "offtake_replication_pilot.json"

#: Fixed per 08-CONTEXT's own decision (Phase 5's closed-loop finding, re-checked by Task 1 on
#: both real instances at their own shipped sigma). Not re-litigated here.
LOOKBACK_REGIMES = 1

#: Within the plan's explicit bands: "~10-15 surrogate paths; a MINIMUM of 8-10 physics paths, not
#: fewer". 10 is chosen for both: the low end of the surrogate band (surrogate is the slower plant
#: per-path -- serial, ~280-300 CPU-path-s measured on offtake_two_layer's own L=1 cell in Task
#: 1 -- so 10 rather than 15 keeps the pilot itself well inside "not the full native-scale
#: measurement"), and the TOP of the physics floor (physics parallelizes well across paths, so the
#: extra 2 paths over the stated floor of 8 cost little wall time and buy a materially tighter sd
#: CI, which is the exact failure mode -- n=2-3 physics giving no usable sd information -- Phase 5
#: hit and this plan was told not to repeat).
N_SURROGATE_PILOT = 10
N_PHYSICS_PILOT = 10

#: The study's own native scale, read from EACH study's own study.json at runtime (see
#: ``_native_n``) -- these two numbers are recorded here only as the DEFAULT both studies happen
#: to share (both study.json files carry n_realized_paths=60 / n_physics_paths=24), never used as
#: a hardcoded substitute for reading the file.
EXPECTED_NATIVE_N_SURROGATE = 60
EXPECTED_NATIVE_N_PHYSICS = 24

ALPHA = 0.05
POWER = 0.80

#: Reused UNCHANGED from Phase 5's ``examples/run_affine_value_pilot.py`` (see that file's own
#: extensive rationale for +/-20%, recorded again here rather than re-derived): the loosest
#: interval that still supports a go/no-go on the affine rule's sign and order of magnitude. This
#: plan's own must_haves require reusing Phase 5's rule "not re-deriving a new one" -- done; no
#: different threshold is used on either study.
TARGET_RELATIVE_PRECISION = 0.20

CODE_FILES = (
    "src/greenflux/studies/multistage_value.py",
    "src/greenflux/studies/planning_common.py",
    "src/greenflux/studies/runners.py",
    "src/greenflux/studies/mpc_physics_sweep.py",
    "examples/run_offtake_replication_pilot.py",
)


# --- checkpointing -------------------------------------------------------------------------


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


# --- the resilient, crash-isolating runner (see module docstring: "MITIGATE") --------------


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
    """Run every index in ``indices`` for one (plant, L=1) cell, resuming from checkpoints.

    Returns a small run-log dict; the rows/crashes themselves are read back off disk by the
    caller (``_assemble_study``), which is what makes a ``--report-only`` pass equivalent to one
    that just finished running.
    """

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
                # every requested path landed before the raise (a landed-but-unread race in the
                # physics pool's as_completed loop); nothing to exclude, just recheck.
                remaining = []
                continue
            if len(still_missing) > 1 and not isolated:
                # a batched/parallel attempt raised and more than one index is unaccounted for:
                # cannot yet tell which one crashed. Switch to single-path execution so the NEXT
                # exception (if any) lands on an unambiguous, single index.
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


# --- reporting: rates, sd/CI, MDE, verdict, per plant ---------------------------------------


def _native_n(p: PlanningStudyParams, plant: str) -> int:
    return p.n_realized_paths if plant == "surrogate" else p.n_physics_paths


def _mtime_rate(directory: Path, plant: str, indices: list[int]) -> dict | None:
    """Reconstruct a per-path wall-clock rate from the checkpoint ROW FILES' OWN mtimes.

    Why this exists: the resilient runner (``run_cell_resilient``) times its own attempts
    in-process and prints them, but that timing is never written to disk -- it dies with the
    process that measured it, so a ``--report-only`` pass (or any run split across several
    processes, as this pilot's own launch was, four concurrent shards) has nothing durable to
    read the rate back from. The checkpoint row files DO have a durable, accurate timestamp
    (their own mtime: the moment ``on_row`` wrote them), so the rate is reconstructed from that
    rather than left at a placeholder 0.0 -- which is what an earlier version of this function
    did, silently, until this pilot's own dry run caught it.

    For the surrogate plant (strictly serial, one path at a time, in index order) the deltas
    between CONSECUTIVE index mtimes are the direct, unadjusted per-path solve time -- no
    correction needed. For the physics plant (up to several paths solving concurrently in a
    process pool), individual deltas are not individual path costs -- they are gaps between
    ARRIVALS in a many-workers stream. The total SPAN (last mtime minus first) divided by
    ``n-1`` intervals is reported as an "arrival rate", explicitly distinguished from a per-path
    CPU cost, with the caveat that it underestimates true CPU-path cost by roughly the worker
    count actually used (see the returned block's own ``note``).
    """

    mtimes = sorted(
        _row_file(directory, plant, i).stat().st_mtime
        for i in indices
        if _row_file(directory, plant, i).exists()
    )
    if len(mtimes) < 2:
        return None
    span_s = mtimes[-1] - mtimes[0]
    n_intervals = len(mtimes) - 1
    per_interval = span_s / n_intervals
    return {
        "method": "reconstructed post hoc from checkpoint row-file mtimes (see this pilot's own "
        "docstring on _mtime_rate for why this exists rather than an in-process timer)",
        "n_rows_used": len(mtimes),
        "span_s": span_s,
        "n_intervals": n_intervals,
        "per_interval_s": per_interval,
        "first_mtime": mtimes[0],
        "last_mtime": mtimes[-1],
        "excludes_first_path_solve_time": (
            "the FIRST row's own solve time (before the first mtime) is not observable this "
            "way -- there is no earlier timestamp to difference against -- so this rate is "
            "computed over n-1 intervals, not n paths. It is otherwise a real, disk-backed "
            "measurement, not a placeholder."
        ),
    }


def _rate_block(rows: list[PairedRow], crashes: list[dict], *, plant: str, directory: Path, indices: list[int]) -> dict:
    n = len(rows)
    reconstruction = _mtime_rate(directory, plant, indices)
    if reconstruction is None:
        elapsed_per_path = None
        note = "fewer than two checkpointed rows; no mtime interval could be formed."
    elif plant == "surrogate":
        elapsed_per_path = reconstruction["per_interval_s"]
        note = (
            "the surrogate plant is always executed serially, in-process, one path at a time, "
            "in the SAME order the row files were requested (index order), so the mtime delta "
            "between consecutive rows IS that path's own solve wall clock, unadjusted -- this is "
            "a real measured rate, reconstructed from durable on-disk timestamps rather than an "
            "in-process timer that would not have survived this pilot's own multi-process launch."
        )
    else:
        elapsed_per_path = reconstruction["per_interval_s"]
        note = (
            "the physics plant ran with several paths solving CONCURRENTLY in a process pool "
            "(this run used --max-workers=6 per study, an operator choice recorded in this "
            "pilot's own launch log, not persisted per-cell), so mtime deltas are inter-ARRIVAL "
            "gaps in a multi-worker stream, not individual path costs. elapsed_s_per_path here "
            "THEREFORE UNDERSTATES true CPU-path cost by roughly the worker count actually used "
            "-- a cpu_path_s estimate at ~6x this figure is the better basis for a native-scale "
            "projection, exactly Phase 5's own correction (see PHYSICS_WORKERS_USED_THIS_RUN "
            "applied in the study assembly)."
        )
    return {
        "plant": plant,
        "n_rows_this_run": n,
        "n_crashed_this_run": len(crashes),
        "elapsed_s_per_path": elapsed_per_path,
        "mtime_reconstruction": reconstruction,
        "note": note,
    }


def _precision_verdict(*, stats, n_target: int, threshold: float) -> str:
    """PROCEED / RESIZE / UNDERPOWERED for one (stats, n). Phase 5's rule, unmodified."""

    if stats.degenerate_sample or stats.sd is None or stats.sd_ci95_high is None:
        return "RESIZE"
    at_high = relative_precision(sd=stats.sd_ci95_high, n=n_target, effect=stats.mean)
    at_low = relative_precision(sd=stats.sd_ci95_low, n=n_target, effect=stats.mean)
    if at_high is None or at_low is None:
        return "RESIZE"
    half_high = ci95_half_width(sd=stats.sd_ci95_high, n=n_target) or 0.0
    separates = abs(stats.mean) > half_high
    if at_high <= threshold and separates:
        return "PROCEED"
    if at_low > threshold:
        return "UNDERPOWERED"
    return "RESIZE"


def _plant_block(
    rows: list[PairedRow],
    crashes: list[dict],
    *,
    plant: str,
    native_n: int,
    directory: Path,
    indices: list[int],
) -> dict:
    stats = paired_statistics(rows, exclude_non_optimal=True) if rows else None
    rate = _rate_block(rows, crashes, plant=plant, directory=directory, indices=indices)
    if stats is None or stats.degenerate_sample or stats.sd is None:
        return {
            "rate": rate,
            "n_pilot_requested": None,
            "paired": None if stats is None else stats.to_mapping(),
            "sd_ci95": None,
            "mde_at_native_n": None,
            "relative_precision_at_native_n": None,
            "native_n": native_n,
            "verdict": "RESIZE",
            "verdict_rationale": (
                "no usable paired sd from this pilot sample"
                if stats is None
                else f"degenerate sample: {stats.degenerate_reason}"
            ),
            "crashed_paths": crashes,
            "required_n_for_target_precision_at_upper_sd": None,
        }
    sd_ci95 = {
        "sd": stats.sd,
        "ci95_low": stats.sd_ci95_low,
        "ci95_high": stats.sd_ci95_high,
        "ci95_low_multiple": stats.sd_ci95_low / stats.sd if stats.sd else None,
        "ci95_high_multiple": stats.sd_ci95_high / stats.sd if stats.sd else None,
        "width_note": (
            f"the chi-square 95% interval on this pilot's own sd (n={stats.n}) spans "
            f"[{stats.sd_ci95_low / stats.sd:.3f}x, {stats.sd_ci95_high / stats.sd:.3f}x] of the "
            "point estimate -- reported explicitly so a reader can see whether the sizing "
            "verdict below rests on real information or on a coin flip."
        ),
    }
    mde = {
        "native_n": native_n,
        "power": POWER,
        "alpha": ALPHA,
        "at_sd_point": minimum_detectable_effect(sd=stats.sd, n=native_n, power=POWER, alpha=ALPHA),
        "at_sd_ci95_low": minimum_detectable_effect(
            sd=stats.sd_ci95_low, n=native_n, power=POWER, alpha=ALPHA
        ),
        "at_sd_ci95_high": minimum_detectable_effect(
            sd=stats.sd_ci95_high, n=native_n, power=POWER, alpha=ALPHA
        ),
        "interpretation": (
            "a null at the native n may only claim 'no effect larger than' the "
            "at_sd_ci95_high figure -- the pessimistic (upper) sd bound -- not the point estimate, "
            "per Phase 5's own discipline."
        ),
    }
    rel_prec = {
        "native_n": native_n,
        "at_sd_point": relative_precision(sd=stats.sd, n=native_n, effect=stats.mean),
        "at_sd_ci95_low": relative_precision(sd=stats.sd_ci95_low, n=native_n, effect=stats.mean),
        "at_sd_ci95_high": relative_precision(sd=stats.sd_ci95_high, n=native_n, effect=stats.mean),
        "target": TARGET_RELATIVE_PRECISION,
    }
    verdict = _precision_verdict(stats=stats, n_target=native_n, threshold=TARGET_RELATIVE_PRECISION)
    required = required_sample_size_for_precision(
        sd=stats.sd_ci95_high, effect=stats.mean, target_relative_precision=TARGET_RELATIVE_PRECISION
    )
    if verdict == "PROCEED":
        rationale = (
            f"at native n={native_n}, at the UPPER sd bound ({stats.sd_ci95_high:.6g}), relative "
            f"precision is {rel_prec['at_sd_ci95_high']:.2%}, inside the {TARGET_RELATIVE_PRECISION:.0%} "
            "target, and the interval excludes zero."
        )
    elif verdict == "UNDERPOWERED":
        rationale = (
            f"even at the LOWER sd bound ({stats.sd_ci95_low:.6g}), relative precision at native "
            f"n={native_n} is {rel_prec['at_sd_ci95_low']:.2%}, worse than "
            f"{TARGET_RELATIVE_PRECISION:.0%}. Reaching the target at the upper bound would need "
            f"n={required}."
        )
    else:
        rationale = (
            f"the sd interval straddles the decision at native n={native_n}: relative precision is "
            f"{rel_prec['at_sd_ci95_low']:.2%} at the lower sd bound and "
            f"{rel_prec['at_sd_ci95_high']:.2%} at the upper, against {TARGET_RELATIVE_PRECISION:.0%}. "
            f"Reaching the target at the upper bound needs n={required}."
        )
    return {
        "rate": rate,
        "n_pilot_retained": stats.n,
        "n_pilot_excluded_non_optimal": stats.n_excluded,
        "excluded_path_indices_non_optimal": list(stats.excluded_path_indices),
        "paired": stats.to_mapping(),
        "sd_ci95": sd_ci95,
        "mde_at_native_n": mde,
        "relative_precision_at_native_n": rel_prec,
        "native_n": native_n,
        "verdict": verdict,
        "verdict_rationale": rationale,
        "crashed_paths": crashes,
        "required_n_for_target_precision_at_upper_sd": required,
    }


_VERDICT_SEVERITY = {"PROCEED": 0, "RESIZE": 1, "UNDERPOWERED": 2, "BUDGET_EXCEEDED": 3}


def _combine_verdicts(a: str, b: str) -> str:
    return a if _VERDICT_SEVERITY[a] >= _VERDICT_SEVERITY[b] else b


# --- contract structure and the CO2-lever observation ----------------------------------------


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


def _co2_lever(context) -> dict:
    coeff = context.coefficients
    fit_to_zero = coeff.biomass_kg_per_co2_ppm == 0.0
    return {
        "biomass_kg_per_co2_ppm": coeff.biomass_kg_per_co2_ppm,
        "fit_to_zero": fit_to_zero,
        "observation": (
            f"biomass_kg_per_co2_ppm = {coeff.biomass_kg_per_co2_ppm!r} on this instance's own "
            "cached PlantContext.coefficients -- checked directly, not inferred."
        ),
        "why": (
            "_calibrate_macro's calibration runs hold CO2 at ambient (study.json declares no "
            "calibration_co2_ppm sweep, on either study), so the macro yield regression's CO2 "
            "term has nothing to identify against and calibrates to (numerically) zero -- the "
            "same structural mechanism docs/studies.md and docs/internal/roadmap.md name for the "
            "generic case ('With CO2 held at ambient during calibration, biomass_kg_per_co2_ppm "
            "~ 0') and PROJECT.md's affine-planner Limitations name for the Phase 4/5 controlled "
            "instance, where max_co2_ppm was deliberately fixed at 0.0. These two real studies "
            "ship max_co2_ppm=400.0 (a real, non-degenerate bound), so the mechanism here is the "
            "CALIBRATION gap, not a zeroed bound -- and it produces the identical fit-to-zero "
            "outcome anyway."
        ),
        "note": (
            "recorded as an OBSERVATION, per this task's own instruction and CLAUDE.md's "
            "clipping/conservation-diagnostic convention -- not a defect this task fixes. Its "
            "consequence: the affine rule's co2 lever has no fitted incentive to move on either "
            "study, so whatever closed-loop value Plans 08-02/08-03 measure is coming entirely "
            "from the temperature and light levers."
        ),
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


def _provenance(study_bytes: dict[str, bytes]) -> dict:
    import cvxpy
    import numpy as np
    import scipy

    try:
        from importlib.metadata import version

        highs_version = version("highspy")
    except Exception:  # noqa: BLE001
        highs_version = None
    return {
        "study_sha256": {
            study_id: hashlib.sha256(raw).hexdigest() for study_id, raw in study_bytes.items()
        },
        "study_sha256_note": (
            "recomputed from each file's bytes at run time. Task 1's own verification "
            "(git diff --quiet on both study.json files) already established read-only status "
            "for this wave; these hashes are for THIS artifact's own provenance, not a repeat of "
            "that check."
        ),
        "code_sha256": {name: _sha256_file(REPO_ROOT / name) for name in CODE_FILES},
        "multistage_value_untouched_by_task2": (
            "src/greenflux/studies/multistage_value.py is read but never written by this "
            "script, matching Task 1's own finding that it needed no extension."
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


# --- per-study assembly ------------------------------------------------------------------------


def _assemble_study(
    *,
    study_id: str,
    study: dict,
    context,
    p_native: PlanningStudyParams,
    directory: Path,
    n_surrogate_pilot: int,
    n_physics_pilot: int,
    physics_workers_used: int | None,
) -> dict:
    plants_out = {}
    for plant in ("surrogate", "physics"):
        rows_map = _load_rows(directory, plant)
        crashes_map = _load_crashes(directory, plant)
        rows = [_row_from_mapping(rows_map[i]) for i in sorted(rows_map)]
        crashes = [crashes_map[i] for i in sorted(crashes_map)]
        n_pilot = n_surrogate_pilot if plant == "surrogate" else n_physics_pilot
        plants_out[plant] = _plant_block(
            rows,
            crashes,
            plant=plant,
            native_n=_native_n(p_native, plant),
            directory=directory,
            indices=list(range(n_pilot)),
        )
    verdict = _combine_verdicts(plants_out["surrogate"]["verdict"], plants_out["physics"]["verdict"])
    native_surrogate = _native_n(p_native, "surrogate")
    native_physics = _native_n(p_native, "physics")
    surrogate_rate = plants_out["surrogate"]["rate"]["elapsed_s_per_path"]
    physics_arrival_rate = plants_out["physics"]["rate"]["elapsed_s_per_path"]
    # the physics rate reconstructed from checkpoint mtimes is an INTER-ARRIVAL gap in a
    # multi-worker stream, not a per-path CPU cost (see _rate_block's own note); correct it by
    # the actual worker count used in THIS run before projecting native-scale compute, exactly
    # the correction Phase 5's own _record_rate applied for the same reason.
    physics_cpu_path_s = (
        None
        if physics_arrival_rate is None or physics_workers_used is None
        else physics_arrival_rate * physics_workers_used
    )
    projected_cpu_path_hours = None
    if surrogate_rate is not None and physics_cpu_path_s is not None:
        projected_cpu_path_hours = (
            native_surrogate * surrogate_rate + native_physics * physics_cpu_path_s
        ) / 3600.0
    return {
        "study_id": study_id,
        "contract_structure": _contract_structure(study),
        "co2_lever": _co2_lever(context),
        "affine_lookback_regimes": LOOKBACK_REGIMES,
        "pilot_n": {"surrogate": n_surrogate_pilot, "physics": n_physics_pilot},
        "native_n": {"surrogate": native_surrogate, "physics": native_physics},
        "surrogate": plants_out["surrogate"],
        "physics": plants_out["physics"],
        "verdict": verdict,
        "verdict_rule": (
            "the WORST of the two plants' own verdicts (severity UNDERPOWERED > RESIZE > "
            "PROCEED > BUDGET_EXCEEDED is never emitted by either plant here -- see the module "
            "docstring): a study is not adequately powered at its native n if either arm is not."
        ),
        "target_relative_precision": TARGET_RELATIVE_PRECISION,
        "projected_native_scale_compute": {
            "cpu_path_hours": projected_cpu_path_hours,
            "surrogate_rate_s_per_path": surrogate_rate,
            "physics_arrival_rate_s_per_path": physics_arrival_rate,
            "physics_workers_used_this_run": physics_workers_used,
            "physics_cpu_path_s_corrected": physics_cpu_path_s,
            "basis": (
                "native_n[plant] * that plant's own rate, summed, in hours. Surrogate: "
                "elapsed_s_per_path IS the CPU-path cost (serial by construction). Physics: "
                "elapsed_s_per_path is an inter-arrival rate under this run's own worker count "
                "(physics_workers_used_this_run), corrected to a CPU-path cost by multiplying by "
                "that worker count before projecting -- otherwise the projection would understate "
                "native-scale compute by roughly the worker count, exactly the error Phase 5's "
                "own _record_rate was built to avoid. Still a WALL-clock-at-this-pilot's-own-"
                "concurrency projection, not a certified CPU-hour cost -- reported for Plans "
                "08-02/08-03 to weigh against their own schedule, not as a promise."
            ),
            "budget_ceiling": None,
            "budget_ceiling_note": (
                "no CPU-hour or wall-hour budget is declared anywhere in this phase's "
                ".planning documents for Wave 2 (08-CONTEXT's own compute table is explicitly a "
                "'rough projection, stated as unreliable', not a budget). This pilot therefore "
                "never emits BUDGET_EXCEEDED -- doing so would require a threshold this file was "
                "never given, and CLAUDE.md's lineage discipline forbids publishing a figure "
                "whose comparison basis is invented rather than sourced."
            ),
        },
    }


# --- main ----------------------------------------------------------------------------------------


def _parse_indices(text: str | None) -> list[int] | None:
    if not text:
        return None
    return [int(part) for part in text.replace(",", " ").split()]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--studies", default=",".join(STUDY_PATHS))
    parser.add_argument("--plant", choices=("surrogate", "physics", "both"), default="both")
    parser.add_argument("--paths", default=None, help="explicit path indices, e.g. '0 1 2'")
    parser.add_argument("--n-surrogate", type=int, default=N_SURROGATE_PILOT)
    parser.add_argument("--n-physics", type=int, default=N_PHYSICS_PILOT)
    parser.add_argument("--max-workers", type=int, default=None, help="physics pool size")
    parser.add_argument(
        "--physics-workers-used",
        type=int,
        default=None,
        help=(
            "the physics worker count to apply as the CPU-path correction factor on the "
            "mtime-reconstructed rate (see _rate_block). Defaults to --max-workers; only needs "
            "to be set explicitly on a --report-only pass whose --max-workers differs from "
            "whatever concurrency the checkpointed rows were actually produced under."
        ),
    )
    parser.add_argument("--checkpoint-root", default=str(CHECKPOINT_ROOT))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--no-report", action="store_true")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--mitigate-solver-error", dest="mitigate", action="store_true", default=True)
    parser.add_argument("--no-mitigate-solver-error", dest="mitigate", action="store_false")
    args = parser.parse_args(argv)

    studies = [s.strip() for s in args.studies.split(",") if s.strip()]
    for study_id in studies:
        if study_id not in STUDY_PATHS:
            parser.error(f"unknown study '{study_id}'; known: {sorted(STUDY_PATHS)}")
    plants = ("surrogate", "physics") if args.plant == "both" else (args.plant,)
    explicit = _parse_indices(args.paths)

    study_bytes: dict[str, bytes] = {}
    results: dict[str, dict] = {}
    started_total = time.perf_counter()

    for study_id in studies:
        study_path = STUDY_PATHS[study_id]
        raw = study_path.read_bytes()
        study_bytes[study_id] = raw
        study = json.loads(raw)

        study_dir = Path(args.checkpoint_root) / study_id
        cache = study_dir / "plant_context.pkl"
        if not cache.exists():
            raise SystemExit(
                f"no cached plant context for '{study_id}' at {cache}. Task 1 built this once "
                "(calibration + measured yield response, ~15 min); this script reads it and "
                "never rebuilds it, per the plan's explicit instruction. Run Task 1's context "
                "build first if this is a genuinely fresh checkout."
            )
        context = pickle.loads(cache.read_bytes())
        p_native = PlanningStudyParams.from_mapping(context.params_mapping)
        pilot_dir = study_dir / "pilot"
        pilot_dir.mkdir(parents=True, exist_ok=True)

        if not args.report_only:
            for plant in plants:
                n_default = args.n_surrogate if plant == "surrogate" else args.n_physics
                indices = list(explicit) if explicit is not None else list(range(n_default))
                workers = None if plant == "surrogate" else args.max_workers
                print(f"=== {study_id} / {plant} / L={LOOKBACK_REGIMES} / paths {indices} ===", flush=True)
                run_cell_resilient(
                    context,
                    plant=plant,
                    indices=indices,
                    full_draw_size=p_native.n_realized_paths,
                    directory=pilot_dir,
                    max_workers=workers,
                    mitigate_solver_error=args.mitigate,
                )

        if not args.no_report:
            physics_workers_used = (
                args.physics_workers_used
                if args.physics_workers_used is not None
                else args.max_workers
            )
            results[study_id] = _assemble_study(
                study_id=study_id,
                study=study,
                context=context,
                p_native=p_native,
                directory=pilot_dir,
                n_surrogate_pilot=args.n_surrogate,
                n_physics_pilot=args.n_physics,
                physics_workers_used=physics_workers_used,
            )

    if args.no_report:
        print("cells complete; --no-report, so no artifact was assembled")
        return 0

    artifact = {
        "plan": "08-01 Task 2 -- the dual-instance pilot",
        "affine_lookback_regimes": LOOKBACK_REGIMES,
        "target_relative_precision": TARGET_RELATIVE_PRECISION,
        "solver_error_risk": {
            "finding_from_task1": (
                "a deterministic, uncaught cvxpy.error.SolverError on AGC path index 0 at L=2 "
                "(week 15/120, after 15 clean replans); 0/10 failures at L=1 across every AGC "
                "path Task 1 tried (2 smoke-surrogate + 2 smoke-physics + 6-path sigma sweep)."
            ),
            "decision": "MITIGATE",
            "decision_rationale": (
                "L=1's clean record so far (10/10) does not rule out an untested fragility among "
                "the paths this pilot and Plans 08-02/08-03 actually run -- up to 84 path-arm "
                "solves at L=1 on AGC alone at native scale, of which only 10 had been tried "
                "before this task. analysis/stochastic_planning.py::_solve (forbidden to touch) "
                "has no exception handling around the HIGHS call anywhere in the shipped "
                "harness, so an uncaught SolverError on any untested path would otherwise kill "
                "the whole run past that point. Mitigating in this script's own resilient "
                "runner (run_cell_resilient) is cheap, purely additive, touches nothing "
                "forbidden, and turns a run-ending failure into a single excluded, explicitly "
                "reasoned row -- consistent with this agent's data-quality discipline: a crash "
                "is surfaced as a primary finding (crashed_paths), not silently dropped or "
                "allowed to erase the rest of an unattended run's work."
            ),
            "mechanism": (
                "every per-(study,plant) cell first attempts the whole requested batch (fast: "
                "full parallelism on physics, one pass on surrogate). On any exception, "
                "execution switches to single-path-at-a-time so the checkpoint state is "
                "unambiguous, isolates the exact index that raised, records it as an EXCLUDED "
                "row with the exception type/message (never fabricated as a zero difference), "
                "and resumes with the remaining indices. A crash costs at most one path's "
                "compute."
            ),
            "crashes_observed_this_run": {
                study_id: {
                    plant: results.get(study_id, {}).get(plant, {}).get("crashed_paths", [])
                    for plant in ("surrogate", "physics")
                }
                for study_id in results
            },
        },
        "cached_plant_contexts": {
            study_id: str(Path(args.checkpoint_root) / study_id / "plant_context.pkl")
            for study_id in studies
        },
        "cached_plant_contexts_note": (
            "built once by Task 1, read here and never rebuilt. Plans 08-02/08-03 should reuse "
            "the same files rather than rebuilding: a rebuild is not guaranteed to draw the same "
            "yield-response RNG sequence, which would break the 'pilot paths are a verifiable "
            "prefix' guarantee this artifact and Task 1's handoff both rely on."
        ),
        "studies": results,
        "provenance": _provenance(study_bytes),
        "timing_s": {"total_this_run": time.perf_counter() - started_total},
    }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True, allow_nan=False) + "\n")
    # re-read strictly: a bare NaN/Infinity literal is accepted by CPython's json but is not
    # valid JSON, and this artifact is what Plans 08-02/08-03 consume
    json.loads(
        out.read_text(),
        parse_constant=lambda c: (_ for _ in ()).throw(ValueError(f"non-finite literal: {c}")),
    )

    for study_id, block in results.items():
        print(
            f"\n{study_id}: verdict={block['verdict']} "
            f"(surrogate={block['surrogate']['verdict']}, physics={block['physics']['verdict']})"
        )
        for plant in ("surrogate", "physics"):
            p = block[plant]
            if p.get("paired"):
                print(
                    f"  {plant}: n={p['paired']['n']} mean={p['paired']['mean']} "
                    f"sd={p['paired']['sd']} native_n={p['native_n']}"
                )
    print(f"\nwritten {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
