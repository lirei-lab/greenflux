"""Plan 08-02 -- the R10 measurement for ``studies/offtake_two_layer``.

What the two-stage approximation costs on `offtake_two_layer`'s own real instance: the paired
difference between ``adaptive_mpc`` (``affine_lookback_regimes=1``) and ``stochastic_mpc``, at
the study's own shipped configuration (``temperature_season_sigma_c=2.0``,
``use_weather_process=True`` on both arms), on both plants, at the study's own native scale
(``n_realized_paths=60`` surrogate, ``n_physics_paths=24`` physics -- read from ``study.json``,
never hardcoded).

This is a SINGLE paired comparison, not a sweep: Phase 5 already answered the lookback
(``L=1`` beats the gate's ``L=2``) and Plan 08-01 already re-checked that direction on this
study's own shipped sigma. This script measures what the approximation costs on this study's own
fixed configuration, once, at scale.

Reuses Plan 08-01's cached ``PlantContext`` (``outputs/planning/_offtake_replication_pilot/
offtake_two_layer/plant_context.pkl``) and its own 10-path-per-plant pilot sample
(``outputs/planning/_offtake_replication_pilot/offtake_two_layer/pilot/``) as a verified PREFIX
of the same ``n_realized_paths=60`` draw this script runs at native scale --
``multistage_value.draw_realized_paths`` draws once at the full size and slices, so index ``i``
is the identical realized season whether 10 or 60 paths were requested. Those 10 rows are copied
byte-for-byte into this script's own checkpoint directory
(``outputs/planning/_offtake_two_layer_replication/``) rather than recomputed, and this script
only runs the REMAINING native-n indices (10-59 surrogate, 10-23 physics).

The SolverError risk Plan 08-01 found (a deterministic, uncaught ``cvxpy.error.SolverError`` on
one AGC path at ``L=2``, never at ``L=1``) is mitigated the same way Plan 08-01's own pilot
mitigated it: ``run_cell_resilient`` tries the whole requested batch first (fast path), and on
any exception switches to single-path execution, isolates the exact index that raised, records it
as an EXCLUDED "crashed" row with the exception type/message (never fabricated as a zero
difference), and resumes with the remaining indices.

Resumable and checkpointed per path: every completed or crashed path is written to its own file
under ``outputs/planning/_offtake_two_layer_replication/`` as it lands, so an interrupted run
loses at most one path and a rerun (or a ``--report-only`` pass) picks up from what is already on
disk.

Concurrency budgeting: Plan 08-03 (``offtake_two_layer_agc``) runs concurrently in the same wave,
on the same host. Physics defaults to ``--max-workers 4`` here (not the pilot's 6) specifically
because both plans may have physics pools active at once; surrogate is always single-process,
serial, by construction. 4 (this plan) + up to 6-8 (08-03, if concurrent) + 2 serial surrogate
processes stays comfortably under a 16-core host, matching 08-01's own documented lesson
(over-parallelizing physics across concurrent studies produced zero completions for 35 minutes).

Usage::

    # both plants, the full remaining native-n sample (foreground; expect several hours on
    # surrogate specifically -- see the module docstring's own rate note)
    .venv/bin/python examples/run_offtake_two_layer_replication.py

    # one plant, explicit path indices -- for splitting a long arm across several invocations.
    # Each call checkpoints independently; a later --report-only pass (no --paths) assembles the
    # artifact from whatever is on disk, complete or not.
    .venv/bin/python examples/run_offtake_two_layer_replication.py \\
        --plant surrogate --paths "10 11 12" --no-report

    # assemble only, from whatever is already checkpointed (marks complete=False if short)
    .venv/bin/python examples/run_offtake_two_layer_replication.py --report-only
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pickle
import platform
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
    sample_standard_error,
)
from greenflux.studies.params import PlanningStudyParams

REPO_ROOT = Path(__file__).resolve().parents[1]
STUDY_ID = "offtake_two_layer"
STUDY_PATH = REPO_ROOT / "studies" / STUDY_ID / "study.json"

#: Plan 08-01's own checkpoint dir. Read-only throughout this script -- never written.
PILOT_STUDY_DIR = REPO_ROOT / "outputs" / "planning" / "_offtake_replication_pilot" / STUDY_ID
PLANT_CONTEXT_CACHE = PILOT_STUDY_DIR / "plant_context.pkl"
PILOT_ROWS_DIR = PILOT_STUDY_DIR / "pilot"
PILOT_ARTIFACT_PATH = REPO_ROOT / "outputs" / "planning" / "offtake_replication_pilot.json"

#: This plan's own checkpoint dir -- new, extends the pilot's prefix, never overwrites it.
OWN_ROWS_DIR = REPO_ROOT / "outputs" / "planning" / "_offtake_two_layer_replication"
DEFAULT_OUT = REPO_ROOT / "outputs" / "planning" / "offtake_two_layer_replication.json"

#: Fixed per 08-CONTEXT's own decision (Phase 5's closed-loop finding, re-checked by Plan 08-01
#: on this study's own shipped sigma). Not re-litigated here -- this is a single paired
#: comparison, not a sweep.
LOOKBACK_REGIMES = 1
SIGMA_C = 2.0  # the study's OWN shipped temperature_season_sigma_c, not Phase 5's calibrated 0.352...

ALPHA = 0.05
POWER = 0.80

#: Plan 08-01's own pilot sample size per plant -- the verified prefix this script extends.
PILOT_PREFIX_N = 10

CODE_FILES = (
    "src/greenflux/studies/multistage_value.py",
    "src/greenflux/studies/planning_common.py",
    "src/greenflux/studies/runners.py",
    "src/greenflux/studies/mpc_physics_sweep.py",
    "src/greenflux/analysis/receding_horizon.py",
    "examples/run_offtake_two_layer_replication.py",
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
    kwargs = {}
    for name in row_schema():
        value = mapping[name]
        if name.startswith("replan_wall_s_"):
            value = tuple(value)
        kwargs[name] = value
    return PairedRow(**kwargs)


def _seed_own_dir_from_pilot(plant: str, n_prefix: int) -> None:
    """Copy Plan 08-01's own pilot rows (indices 0..n_prefix-1) into this script's own
    checkpoint directory, byte-for-byte, if not already present there.

    Never writes into ``PILOT_ROWS_DIR`` -- only reads it. This is what makes the pilot's own
    10-path sample a genuine PREFIX of this script's native-n sample rather than a discarded,
    re-drawn one: ``draw_realized_paths`` is deterministic in the index, so path index ``i`` here
    is bit-identical to path index ``i`` in the pilot, and copying (rather than recomputing) is
    both correct and free.
    """

    for index in range(n_prefix):
        dst = _row_file(OWN_ROWS_DIR, plant, index)
        if dst.exists():
            continue
        src = _row_file(PILOT_ROWS_DIR, plant, index)
        if not src.exists():
            raise SystemExit(
                f"pilot prefix row missing at {src} -- Plan 08-01's pilot must have completed "
                f"{n_prefix} {plant} paths for this study before this script can extend it."
            )
        record = json.loads(src.read_text())
        if record["temperature_season_sigma_c"] != SIGMA_C:
            raise SystemExit(
                f"pilot row {src} was measured at sigma={record['temperature_season_sigma_c']}, "
                f"not this plan's {SIGMA_C} -- refusing to treat it as a prefix of this sample."
            )
        if record["lookback_regimes"] != LOOKBACK_REGIMES:
            raise SystemExit(
                f"pilot row {src} was measured at L={record['lookback_regimes']}, not this "
                f"plan's L={LOOKBACK_REGIMES} -- refusing to treat it as a prefix of this sample."
            )
        _write_json(dst, record)


# --- the resilient, crash-isolating runner (Plan 08-01's own MITIGATE pattern, reused) ------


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

    Reused pattern from Plan 08-01's own pilot (``examples/run_offtake_replication_pilot.py``,
    read but not modified here -- this is an independent implementation against the same public
    ``multistage_value`` API, not an import of the forbidden file): try the whole batch first; on
    any exception, isolate to single-path execution so a crash costs at most one path.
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
                temperature_season_sigma_c=SIGMA_C,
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

    return {
        "plant": plant,
        "ran": indices,
        "wall_s": total_wall,
        "attempts": attempts,
        "skipped": False,
    }


# --- statistics: paired difference, own baseline arm, mode divergence -----------------------


def _arm_stats(values: list[float]) -> dict:
    """Mean, sample sd, se, n for ONE arm's margins -- reusing ``sample_standard_error`` (the
    module's own sd/se implementation, sample convention) rather than recomputing it."""

    n = len(values)
    if n == 0:
        return {"mean": None, "sd": None, "se": None, "n": 0, "degenerate_reason": "no retained rows"}
    if n < 2:
        import statistics as _st

        return {
            "mean": _st.fmean(values),
            "sd": None,
            "se": None,
            "n": n,
            "degenerate_reason": f"n={n}: a sample sd needs at least two retained paths",
        }
    import statistics as _st

    sd, se = sample_standard_error(values)
    return {"mean": _st.fmean(values), "sd": sd, "se": se, "n": n, "degenerate_reason": None}


def _verdict(stats) -> tuple[str, str]:
    """``beats`` / ``indistinguishable`` / ``loses``, decided strictly against the CI.

    Never reports a null as equivalence: an indistinguishable verdict is always paired with the
    literal CI and, by the caller, the realized MDE.
    """

    if stats.degenerate_sample or stats.ci95_low is None or stats.ci95_high is None:
        return (
            "indistinguishable",
            f"n={stats.n}: degenerate sample ({stats.degenerate_reason}); no CI is computable, "
            "so this is not distinguishable from zero at this n by construction.",
        )
    if stats.ci95_low > 0.0:
        return (
            "beats",
            f"95% CI [{stats.ci95_low:.4f}, {stats.ci95_high:.4f}] excludes zero, entirely positive.",
        )
    if stats.ci95_high < 0.0:
        return (
            "loses",
            f"95% CI [{stats.ci95_low:.4f}, {stats.ci95_high:.4f}] excludes zero, entirely negative.",
        )
    return (
        "indistinguishable",
        f"95% CI [{stats.ci95_low:.4f}, {stats.ci95_high:.4f}] contains zero -- not "
        "distinguishable from zero at this n",
    )


def _mode_divergence_summary(plant: str, rows: list[PairedRow]) -> dict:
    if plant == "physics":
        return {
            "available": False,
            "n_total": 0,
            "n_diverged": None,
            "fraction_diverged": None,
            "reason": PHYSICS_DIVERGENCE_NOTE,
        }
    retained = [r for r in rows if r.all_replans_optimal and r.mode_divergence_available]
    n_total = len(retained)
    n_diverged = sum(1 for r in retained if r.mode_divergence)
    return {
        "available": True,
        "n_total": n_total,
        "n_diverged": n_diverged,
        "fraction_diverged": (n_diverged / n_total) if n_total else None,
        "reason": None,
        "granularity_note": (
            "this is a PER-PATH (whole-season) divergence flag -- did the two arms commit a "
            "different plan ANYWHERE across the season's replans -- not a per-replan fraction or "
            "a magnitude of the first-regime lever difference. PairedRow (multistage_value.py) "
            "does not retain weekly_setpoints in its row schema (only mpc_physics_sweep's "
            "process-pool boundary is documented as dropping it, but the surrogate row schema is "
            "shared and equally does not carry it), so a per-replan fraction or a first-regime "
            "lever magnitude is not computable from the stored rows without a materially separate "
            "re-solve pass outside this plan's scope. Stated here rather than fabricated."
        ),
    }


def _cost_of_approximation(stats, baseline_stats: dict) -> dict:
    baseline_mean = baseline_stats["mean"]
    pct = None
    if baseline_mean not in (None, 0.0) and stats.mean is not None:
        pct = (stats.mean / baseline_mean) * 100.0
    return {
        "absolute_margin_units": stats.mean,
        "margin_unit": stats.margin_unit,
        "percent_of_this_study_own_mean_baseline": pct,
        "note": (
            "the percentage denominator is THIS run's own mean stochastic_mpc realized margin on "
            "offtake_two_layer (contract notional 0.045 kg/m^2 per delivery, 0.405 kg/m^2 total, "
            "112-day horizon, falling-light GreenLight LED Bleiswijk season) -- this study's own "
            "scale, not offtake_two_layer_agc's (0.0732 kg/m^2 per delivery, 0.6588 kg/m^2 total, "
            "120-day horizon, rising light). The two studies' percentages are not on the same "
            "denominator and should not be compared as if they were without restating this."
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
            "recomputed from studies/offtake_two_layer/study.json's own bytes at run time; "
            "the study is frozen throughout this plan (files_forbidden), and this hash is this "
            "artifact's own re-verification, not merely inherited from Plan 08-01's."
        ),
        "code_sha256": {name: _sha256_file(REPO_ROOT / name) for name in CODE_FILES},
        "multistage_value_untouched": (
            "src/greenflux/studies/multistage_value.py is read but never written by this "
            "script -- Plan 08-01 already established it needed no extension for this study."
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


# --- per-plant assembly -----------------------------------------------------------------------


def _pilot_comparison(pilot_artifact: dict | None, plant: str, realized) -> dict | None:
    if pilot_artifact is None:
        return None
    block = pilot_artifact.get("studies", {}).get(STUDY_ID, {}).get(plant)
    if not block or not block.get("paired"):
        return None
    mde = block.get("mde_at_native_n") or {}
    return {
        "note": (
            "the pilot's own MDE at native n was projected from a 10-path sample's sd, before "
            "this run existed; this run's own 'mde_realized' (in the 'paired' block above) is "
            "computed from THIS run's actual measured sd and n and is the number that should be "
            "trusted for what this run itself can and cannot claim. This block is retained only "
            "so a reader can see how the pilot's projection compares to what was actually found."
        ),
        "pilot_verdict": block.get("verdict"),
        "pilot_n": block["paired"]["n"],
        "pilot_mean": block["paired"]["mean"],
        "pilot_sd": block["paired"]["sd"],
        "pilot_mde_at_native_n_at_sd_point": mde.get("at_sd_point"),
        "pilot_mde_at_native_n_at_sd_ci95_low": mde.get("at_sd_ci95_low"),
        "pilot_mde_at_native_n_at_sd_ci95_high": mde.get("at_sd_ci95_high"),
        "this_run_mean": realized.mean,
    }


def _plant_block(
    *, plant: str, native_n: int, directory: Path, pilot_artifact: dict | None
) -> dict:
    rows_map = _load_rows(directory, plant)
    crashes_map = _load_crashes(directory, plant)
    present_indices = sorted(i for i in rows_map if 0 <= i < native_n)
    rows = [_row_from_mapping(rows_map[i]) for i in present_indices]
    crashes = [crashes_map[i] for i in sorted(crashes_map) if 0 <= i < native_n]
    # A path can legitimately land as a crashed/excluded row (the resilient runner's own
    # isolation path) without ever landing in present_indices -- counting only present_indices
    # would report complete=False forever once that happens, even though the run reached its
    # correct terminal state. Mirrors the AGC sibling script's `len(rows) + len(crashes) >= native_n`.
    complete = len(present_indices) + len(crashes) >= native_n

    stats = paired_statistics(rows, exclude_non_optimal=True) if rows else None
    retained_rows = [r for r in rows if r.all_replans_optimal]
    adaptive_stats = _arm_stats([r.margin_adaptive_mpc for r in retained_rows])
    baseline_stats = _arm_stats([r.margin_stochastic_mpc for r in retained_rows])

    paired_mapping = None
    verdict, verdict_rationale = "indistinguishable", "no rows landed yet"
    mde_realized = None
    relative_precision_realized = None
    if stats is not None:
        paired_mapping = stats.to_mapping()
        verdict, verdict_rationale = _verdict(stats)
        if stats.sd is not None:
            mde_realized = minimum_detectable_effect(sd=stats.sd, n=stats.n, power=POWER, alpha=ALPHA)
            if stats.mean is not None:
                relative_precision_realized = relative_precision(
                    sd=stats.sd, n=stats.n, effect=stats.mean
                )
        paired_mapping["verdict"] = verdict
        paired_mapping["verdict_rationale"] = verdict_rationale
        paired_mapping["mde_realized"] = mde_realized
        paired_mapping["mde_realized_note"] = (
            "the smallest paired mean this run's OWN measured sd and n would detect at 80% "
            "power, alpha=0.05 -- computed from the realized sample, not the pilot's projection."
        )
        paired_mapping["relative_precision_realized"] = relative_precision_realized

    return {
        "plant": plant,
        "native_n": native_n,
        "n_rows_total": len(present_indices),
        "n_rows_expected": native_n,
        "complete": complete,
        "n_crashed": len(crashes),
        "crashed_paths": crashes,
        "row_schema": list(row_schema()),
        "rows": [row.to_mapping() for row in rows],
        "paired": paired_mapping,
        "baseline_stochastic_mpc": baseline_stats,
        "adaptive_mpc": adaptive_stats,
        "cost_of_two_stage_approximation": (
            _cost_of_approximation(stats, baseline_stats) if stats is not None else None
        ),
        "mode_divergence": _mode_divergence_summary(plant, rows),
        "pilot_comparison": _pilot_comparison(pilot_artifact, plant, stats) if stats else None,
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


def _co2_lever(context) -> dict:
    coeff = context.coefficients
    return {
        "biomass_kg_per_co2_ppm": coeff.biomass_kg_per_co2_ppm,
        "fit_to_zero": coeff.biomass_kg_per_co2_ppm == 0.0,
        "note": (
            "checked directly against this instance's own cached PlantContext.coefficients, not "
            "inferred; matches Plan 08-01's own finding for this study (the calibration sweep "
            "never varies CO2, so the term is structurally unidentifiable and fits to zero even "
            "though max_co2_ppm=400.0 is a real, non-degenerate bound). Consequence: whatever "
            "closed-loop value this artifact measures is coming entirely from the temperature and "
            "light levers, not CO2."
        ),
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
    parser.add_argument("--max-workers", type=int, default=4, help="physics pool size")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--no-report", action="store_true")
    parser.add_argument("--mitigate-solver-error", dest="mitigate", action="store_true", default=True)
    parser.add_argument("--no-mitigate-solver-error", dest="mitigate", action="store_false")
    args = parser.parse_args(argv)

    plants = ("surrogate", "physics") if args.plant == "both" else (args.plant,)
    explicit = _parse_indices(args.paths)

    started_total = time.perf_counter()

    study_bytes = STUDY_PATH.read_bytes()
    study = json.loads(study_bytes)

    if not PLANT_CONTEXT_CACHE.exists():
        raise SystemExit(
            f"no cached plant context at {PLANT_CONTEXT_CACHE}. Plan 08-01 built this once "
            "(calibration + measured yield response, ~15 min); this script reads it and never "
            "rebuilds it. Run Plan 08-01's pilot first if this is a genuinely fresh checkout."
        )
    context = pickle.loads(PLANT_CONTEXT_CACHE.read_bytes())
    p_native = PlanningStudyParams.from_mapping(context.params_mapping)
    if p_native.temperature_season_sigma_c != SIGMA_C:
        raise SystemExit(
            f"expected sigma={SIGMA_C}, cached context has {p_native.temperature_season_sigma_c} "
            "-- the cache under PLANT_CONTEXT_CACHE may belong to a different study or a stale "
            "study.json; rebuild it via Plan 08-01's pilot before trusting this run."
        )
    if p_native.horizon_days != study["params"]["horizon_days"]:
        raise SystemExit(
            f"expected horizon_days={study['params']['horizon_days']} (from study.json), cached "
            f"context has {p_native.horizon_days} -- same staleness risk as the sigma check above."
        )
    native_n = {"surrogate": p_native.n_realized_paths, "physics": p_native.n_physics_paths}

    OWN_ROWS_DIR.mkdir(parents=True, exist_ok=True)
    for plant in ("surrogate", "physics"):
        _seed_own_dir_from_pilot(plant, PILOT_PREFIX_N)

    run_log = {}
    if not args.report_only:
        for plant in plants:
            indices = list(explicit) if explicit is not None else list(range(native_n[plant]))
            workers = None if plant == "surrogate" else args.max_workers
            print(f"=== {STUDY_ID} / {plant} / L={LOOKBACK_REGIMES} / paths {indices} ===", flush=True)
            run_log[plant] = run_cell_resilient(
                context,
                plant=plant,
                indices=indices,
                full_draw_size=p_native.n_realized_paths,
                directory=OWN_ROWS_DIR,
                max_workers=workers,
                mitigate_solver_error=args.mitigate,
            )

    if args.no_report:
        print("cells complete for this invocation; --no-report, so no artifact was assembled")
        return 0

    pilot_artifact = None
    if PILOT_ARTIFACT_PATH.exists():
        pilot_artifact = json.loads(PILOT_ARTIFACT_PATH.read_text())

    surrogate_block = _plant_block(
        plant="surrogate", native_n=native_n["surrogate"], directory=OWN_ROWS_DIR, pilot_artifact=pilot_artifact
    )
    physics_block = _plant_block(
        plant="physics", native_n=native_n["physics"], directory=OWN_ROWS_DIR, pilot_artifact=pilot_artifact
    )

    margin_unit = (
        surrogate_block["paired"]["margin_unit"]
        if surrogate_block["paired"]
        else physics_block["paired"]["margin_unit"] if physics_block["paired"] else None
    )

    artifact = {
        "plan": "08-02 -- offtake_two_layer R10 measurement",
        "study_id": STUDY_ID,
        "affine_lookback_regimes": LOOKBACK_REGIMES,
        "temperature_season_sigma_c": SIGMA_C,
        "use_weather_process": True,
        "horizon_days": study["params"]["horizon_days"],
        "forcing_source": study["params"].get("forcing_source", "GreenLight LED Bleiswijk default (unset)"),
        "margin_unit": margin_unit,
        "native_n": native_n,
        "contract_structure": _contract_structure(study),
        "co2_lever": _co2_lever(context),
        "sample_prefix_note": (
            f"path indices 0-{PILOT_PREFIX_N - 1} on both plants are Plan 08-01's own pilot rows, "
            f"copied byte-for-byte from {PILOT_ROWS_DIR} into this run's own checkpoint directory "
            "-- a verifiable prefix of the same n_realized_paths=60 draw "
            "(multistage_value.draw_realized_paths draws once at full size and slices), not a "
            "fresh, independently-drawn sample."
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
        "se_convention_caveat": (
            "multistage_value.sample_standard_error (confirmed by reading its source: "
            "statistics.stdev, the SAMPLE standard deviation, then se = sd / sqrt(n)) is what "
            "every number in this artifact's 'paired' and 'baseline_stochastic_mpc'/'adaptive_mpc' "
            "blocks uses. The existing studies/offtake_two_layer/README.md 'paired vos' figures "
            "were produced by a DIFFERENT pipeline -- receding_horizon._paired_standard_error and "
            "mpc_physics_sweep._se, both confirmed by reading their source to divide the "
            "POPULATION standard deviation (statistics.pstdev) by sqrt(n). The two conventions "
            "differ by a factor of sqrt(n/(n-1)) -- small at native n (about 0.8% at n=60, about "
            "2.1% at n=24) but real, and Plan 08-04 must not present this artifact's se/sd figures "
            "as computed the same way as the README's existing ones without saying so."
        ),
        "mode_divergence_note_physics": PHYSICS_DIVERGENCE_NOTE,
        "pilot_verdict_caveat": (
            "Plan 08-01's own pilot verdict for this study was RESIZE (surrogate) / "
            "UNDERPOWERED (physics) -- overall UNDERPOWERED -- at native n, per its own "
            "20%-relative-precision-at-upper-sd-bound rule. Per 08-01-SUMMARY.md's explicit "
            "recommendation, this run proceeds at native n anyway (resizing to the pilot's own "
            "required-n of 108/932 was never a real option within this phase's budget) and reports "
            "the resulting precision honestly, including 'not distinguishable from zero at this "
            "resolution' as a complete, valid R10 answer if that is what the realized sample shows."
        ),
        "surrogate": surrogate_block,
        "physics": physics_block,
        "provenance": _provenance(study_bytes),
        "timing_s": {"run_log": run_log, "total_this_invocation": time.perf_counter() - started_total},
    }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True, allow_nan=False) + "\n")
    # re-read strictly: a bare NaN/Infinity literal is accepted by CPython's json but is not
    # valid JSON, and this artifact is what Plan 08-04 consumes
    json.loads(
        out.read_text(),
        parse_constant=lambda c: (_ for _ in ()).throw(ValueError(f"non-finite literal: {c}")),
    )

    for plant in ("surrogate", "physics"):
        block = artifact[plant]
        p = block["paired"]
        print(
            f"\n{plant}: complete={block['complete']} n={block['n_rows_total']}/{block['n_rows_expected']} "
            + (f"mean={p['mean']} sd={p['sd']} verdict={p['verdict']}" if p else "(no rows yet)")
        )
    print(f"\nwritten {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
