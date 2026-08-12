"""Phase 5 pilot: can the affine rule's closed-loop value be measured at all, and at what cost?

Runs the R6 paired instrument (``greenflux.studies.multistage_value``) on the REAL study
configuration — ``studies/offtake_two_layer/study.json``, full 112 days, the study's own nine
off-take contracts, ``cdd_required = 300``, ``n_scenarios = 20``, ``seed = 7``,
``use_weather_process = True``, at the calibrated season sigma ``0.3521728515625``. The ONLY
permitted reduction is ``n_realized_paths``.

What it produces, and why each piece is there:

- **Per-path rows**: both arms' margins, per-replan ``solve_status``, the difference and the
  ``margin_unit``. A season with any non-``optimal`` replan committed ``p.min_temperature_c``
  behind a literal ``status="ok"``, so it is excluded from the paired statistic and counted.
- **A confidence interval on the paired sd**, not a point estimate. At n=20 the chi-square
  interval on an sd spans about ``[0.76x, 1.46x]``, so a design sized on the point estimate is
  close to a coin flip.
- **MDE as an interval** at the pilot's n and at the design's n, evaluated at both sd bounds. A
  null may only claim what the MDE at the UPPER sd bound supports — stated in the artifact, in
  words, because a null reported against the point-estimate MDE overstates what was ruled out.
- **Measured per-cell wall clock**, and a projection built from EACH cell's OWN measured cost
  curve. The closed loop runs ``112 // 1 = 112`` replans on a shrinking horizon and the affine LP
  is strongly superlinear in ``n_regimes``; assuming a constant per-replan rate is exactly the
  ~30x compute error the plan critique caught, so the fitted exponent is reported alongside.
- **One of four verdicts**: ``PROCEED`` / ``RESIZE`` / ``UNDERPOWERED`` / ``BUDGET_EXCEEDED``.
  ``BUDGET_EXCEEDED`` is distinct: it means the design does not fit, not that the effect is small.

``UNDERPOWERED`` is not a failure. Handoff risk 3 records that only the affine intercept ``a_0``
is ever committed, so the rule reaches the applied action solely through the LP's valuation of
downstream recourse; handoff risk 6 records that the Phase 4 gate did NOT show this difference to
be non-zero. A near-null is the prior expectation here, and a bounded null is a result.

Resumable and checkpointed per (cell, path). Every completed path is written to its own file
under ``--checkpoint-dir`` as it lands, so an interrupted run loses at most one path and a rerun
with a larger ``--n-paths`` extends the sample instead of recomputing it. The realized paths are
drawn at ``--full-draw-size`` regardless of how many are run, so the pilot's paths are a
verifiable PREFIX of the full design's and Plans 05-02 / 05-03 reuse rather than discard them.

Usage:

    # the smoke pilot (proves the instrument on both plants, measures the rates)
    .venv/bin/python examples/run_affine_value_pilot.py --pilot-scale smoke

    # the full pilot; resumes from whatever the smoke run already checkpointed. --n-paths sizes
    # the HEADLINE cell only (the sd, the MDE and the verdict all come from it); the supporting
    # cells keep the paths they already have.
    .venv/bin/python examples/run_affine_value_pilot.py --pilot-scale full --n-paths 20

    # one cell only, one path, for splitting a long arm across processes
    .venv/bin/python examples/run_affine_value_pilot.py --cells surrogate_L2 --paths 7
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
from dataclasses import dataclass, replace
from pathlib import Path

from greenflux.studies.multistage_value import (
    ADAPTIVE_ARM,
    ARMS,
    BASELINE_ARM,
    PairedRow,
    build_plant_context,
    cell_params_mapping,
    draw_realized_paths,
    measure_paired_difference,
    minimum_detectable_effect,
    paired_statistics,
    probe_replan_cost,
    project_arm_path_wall_s,
    replan_sizes,
    required_sample_size,
    row_schema,
    stratified_probe_weeks,
)
from greenflux.studies.params import PlanningStudyParams

REPO_ROOT = Path(__file__).resolve().parents[1]
STUDY_PATH = REPO_ROOT / "studies" / "offtake_two_layer" / "study.json"
DEFAULT_OUT = REPO_ROOT / "outputs" / "planning" / "affine_value_pilot.json"
DEFAULT_CHECKPOINT = REPO_ROOT / "outputs" / "planning" / "_affine_value_pilot"

#: Re-hashed here, never copied from the Phase 4 gate: a copied hash re-checks nothing. The
#: instance is gitignored, so this is the only guard against a substituted configuration, and it
#: has to be recomputed in every wave that consumes it.
EXPECTED_STUDY_SHA256 = "34b735f3af4b705644cc72b830c2b57d791a932cf77ba6ccfb9defcc13fdeb59"

#: The Phase 3 calibrated season sigma (``outputs/planning/weather_process.json``), carried
#: through the Phase 4 gate's ``phase_5_handoff.sensitivity_sigmas``.
CALIBRATED_SIGMA = 0.3521728515625
SENSITIVITY_SIGMAS = (0.0, 0.3521728515625, 1.0, 2.0)

#: The study's own realized-path count. Every cell draws at this size and slices, so index ``i``
#: is the same realized season no matter how many paths a given run executes.
FULL_DRAW_SIZE = 60

#: The 05-CONTEXT design, for the projection.
DESIGN_N_PHYSICS = 65
DESIGN_N_SURROGATE = 24
DESIGN_BUDGET_HOURS = 19.0

ALPHA = 0.05
POWER = 0.80

#: **Declared before any Phase 5 number exists**, which is the point: a target effect chosen after
#: reading the pilot's mean is not a power calculation, it is a description. The anchor is
#: relative because the margin's scale is a property of the instance: a paired difference below
#: 0.5% of the baseline season margin would not change a grower's decision, and handoff risk 7
#: records the recommended lookback moving the closed-loop margin by ~0.02% — an order of
#: magnitude below this line. The observed-effect (circular) version is reported alongside as a
#: diagnostic, never as the verdict.
MATERIALITY_FRACTION = 0.005

CODE_FILES = (
    "src/greenflux/studies/multistage_value.py",
    "src/greenflux/studies/planning_common.py",
    "src/greenflux/studies/runners.py",
    "src/greenflux/studies/mpc_physics_sweep.py",
    "src/greenflux/analysis/receding_horizon.py",
    "src/greenflux/analysis/stochastic_planning.py",
    "src/greenflux/analysis/weather_process.py",
    "examples/run_affine_value_pilot.py",
)


@dataclass(frozen=True, kw_only=True)
class CellSpec:
    """One measured cell. ``paired`` produces rows; ``probe`` produces a cost curve only."""

    name: str
    kind: str
    plant: str
    lookback_regimes: int | None
    smoke_paths: tuple[int, ...] = ()
    probe_points: int = 5
    probe_modes: tuple[str, ...] = (ADAPTIVE_ARM, BASELINE_ARM)


CELLS: dict[str, CellSpec] = {
    spec.name: spec
    for spec in (
        CellSpec(
            name="probe_L2",
            kind="probe",
            plant="surrogate",
            lookback_regimes=2,
            probe_points=5,
        ),
        CellSpec(
            name="probe_L1",
            kind="probe",
            plant="surrogate",
            lookback_regimes=1,
            probe_points=5,
            probe_modes=(ADAPTIVE_ARM,),
        ),
        CellSpec(
            name="probe_LNone",
            kind="probe",
            plant="surrogate",
            lookback_regimes=None,
            probe_points=5,
            probe_modes=(ADAPTIVE_ARM,),
        ),
        CellSpec(
            name="surrogate_L2",
            kind="paired",
            plant="surrogate",
            lookback_regimes=2,
            smoke_paths=(0, 1, 2),
        ),
        CellSpec(
            name="surrogate_L1",
            kind="paired",
            plant="surrogate",
            lookback_regimes=1,
            smoke_paths=(0,),
        ),
        CellSpec(
            name="surrogate_LNone",
            kind="paired",
            plant="surrogate",
            lookback_regimes=None,
            smoke_paths=(0,),
        ),
        CellSpec(
            name="physics_L2",
            kind="paired",
            plant="physics",
            lookback_regimes=2,
            smoke_paths=(0, 1),
        ),
    )
}

#: The headline cell: the paired difference the sd, the MDE and the verdict are computed from.
HEADLINE_CELL = "surrogate_L2"

SMOKE_CELLS = (
    "probe_L2",
    "probe_L1",
    "probe_LNone",
    "surrogate_L2",
    "surrogate_L1",
    "physics_L2",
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
            "outputs/planning/affine_parity_gate.json — a copied hash re-checks nothing. The "
            "instance is gitignored, so this is the only guard against a substituted "
            "configuration and it must be re-verified in every wave."
        ),
        "code_sha256": {
            name: _sha256_file(REPO_ROOT / name) for name in CODE_FILES
        },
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


# --- checkpointing -----------------------------------------------------------------------------


def _row_file(directory: Path, cell: str, path_index: int) -> Path:
    return directory / f"row__{cell}__{path_index:03d}.json"


def _probe_file(directory: Path, cell: str) -> Path:
    return directory / f"probe__{cell}.json"


def _record_rate(
    directory: Path, cell: str, *, n_paths: int, wall_s: float, n_workers: int
) -> dict:
    """Measured wall clock survives the process that measured it, one SHARD per run.

    Sharded rather than appended, because a long cell is meant to be split across concurrent
    processes: a read-modify-write on one shared file would drop whichever measurement lost the
    race, and the projection — the part 05-02 and 05-03 read for their budget — would be quietly
    built from a subset of the work actually done.

    ``n_workers`` is what turns elapsed time into a COST. The physics cell runs its paths over a
    pool, so elapsed-divided-by-paths is elapsed-per-path-under-parallelism, which understates the
    cost of one path by the worker count — and a 65-path arm sized on that number would be
    budgeted at a fraction of what it takes.
    """

    effective = max(1, min(n_workers, n_paths))
    record = {
        "cell": cell,
        "n_paths": n_paths,
        "n_workers": n_workers,
        "effective_workers": effective,
        "elapsed_s": wall_s,
        "cpu_path_s": wall_s * effective / n_paths if n_paths else None,
        "pid": os.getpid(),
        "finished_at": time.time(),
    }
    _write_json(directory / f"rate__{cell}__{os.getpid()}_{int(time.time())}.json", record)
    return record


def _load_rate(directory: Path, cell: str) -> dict | None:
    """Pool every shard of a cell: total wall over total paths, never a mean of means."""

    shards = [
        json.loads(path.read_text())
        for path in sorted(directory.glob(f"rate__{cell}__*.json"))
    ]
    if not shards:
        return None
    missing = [shard for shard in shards if "cpu_path_s" not in shard]
    if missing:
        raise ValueError(
            f"rate shards for '{cell}' predate the worker-count correction and carry elapsed "
            "time only; their cost per path is unknown. Delete or migrate them rather than "
            f"letting an elapsed-under-parallelism figure be read as a cost: {missing}"
        )
    total_paths = sum(shard["n_paths"] for shard in shards)
    total_cpu = sum(shard["cpu_path_s"] * shard["n_paths"] for shard in shards)
    return {
        "cell": cell,
        "shards": shards,
        "n_paths_measured": total_paths,
        "cpu_path_s_total": total_cpu,
        "wall_s_per_path": total_cpu / total_paths if total_paths else None,
        "note": (
            "wall_s_per_path is CPU-PATH seconds: elapsed corrected by the worker count, so a "
            "cell whose paths ran concurrently is not budgeted at a fraction of its cost. "
            "Shards themselves may also have run concurrently, so the total is CPU-path "
            "seconds and not elapsed time; the design projection is in CPU-path hours."
        ),
    }


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n")
    temporary.replace(path)


def _load_rows(directory: Path, cell: str) -> dict[int, dict]:
    out = {}
    for path in sorted(directory.glob(f"row__{cell}__*.json")):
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


# --- running -----------------------------------------------------------------------------------


def _resolve_context(args, params_mapping, project_id) -> object:
    cache = Path(args.context_cache) if args.context_cache else None
    if cache is not None and cache.exists():
        return pickle.loads(cache.read_bytes())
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


def _run_paired_cell(context, spec: CellSpec, *, wanted, directory: Path, args) -> dict:
    """Run the paths of ``spec`` that are not already checkpointed; return a timing record."""

    existing = _load_rows(directory, spec.name)
    todo = [index for index in wanted if index not in existing]
    if not todo:
        return {"cell": spec.name, "ran": [], "wall_s": 0.0, "skipped_from_checkpoint": True}

    def checkpoint(row: PairedRow) -> None:
        _write_json(_row_file(directory, spec.name, row.path_index), row.to_mapping())
        print(
            f"  [{spec.name}] path {row.path_index}: "
            f"difference={row.difference:+.6f} "
            f"adaptive={row.margin_adaptive_mpc:.6f} baseline={row.margin_stochastic_mpc:.6f} "
            f"status=({row.solve_status_adaptive_mpc},{row.solve_status_stochastic_mpc})",
            flush=True,
        )

    started = time.perf_counter()
    measurement = measure_paired_difference(
        context,
        plant=spec.plant,
        lookback_regimes=spec.lookback_regimes,
        n_paths=len(todo),
        path_indices=todo,
        full_draw_size=args.full_draw_size,
        temperature_season_sigma_c=args.sigma,
        max_workers=args.max_workers,
        on_row=checkpoint,
    )
    wall = time.perf_counter() - started
    workers = 1
    if spec.plant == "physics":
        workers = args.max_workers or min(os.cpu_count() or 1, len(todo))
    rate = _record_rate(
        directory, spec.name, n_paths=len(todo), wall_s=wall, n_workers=workers
    )
    return {
        "cell": spec.name,
        "ran": list(todo),
        "elapsed_s": wall,
        "n_workers": workers,
        "cpu_path_s": rate["cpu_path_s"],
        "cumulative_rate": rate,
        "skipped_from_checkpoint": False,
        "notes": list(measurement.notes),
    }


def _cell_replan_sizes(context, spec: CellSpec, args):
    """``n_regimes`` at each replan of one cell's season — the shrinking horizon, explicitly."""

    p = PlanningStudyParams.from_mapping(
        cell_params_mapping(
            context.params_mapping,
            lookback_regimes=spec.lookback_regimes,
            temperature_season_sigma_c=args.sigma,
            full_draw_size=args.full_draw_size,
        )
    )
    return replan_sizes(p, len(context.days))


def _reproject_probe(record: dict, sizes) -> dict:
    """Recompute a cached probe's projection from its STORED per-replan measurements.

    The measurements are the expensive part and never change; how they are integrated over the
    shrinking horizon is a modelling choice that has already been improved once. Recomputing on
    read means a cached probe is never reported through a superseded projection.
    """

    from greenflux.studies.multistage_value import ReplanTiming

    for mode, arm in record.get("arms", {}).items():
        timings = tuple(
            ReplanTiming(
                week=int(t["week"]),
                n_regimes=int(t["n_regimes"]),
                wall_s=float(t["wall_s"]),
                solve_status=str(t["solve_status"]),
            )
            for t in arm["timings"]
        )
        record["arms"][mode] = {
            "timings": [t.to_mapping() for t in timings],
            "n_non_optimal_probes": sum(1 for t in timings if t.solve_status != "optimal"),
            **project_arm_path_wall_s(timings=timings, all_n_regimes=sizes),
        }
    return record


def _run_probe_cell(context, spec: CellSpec, *, directory: Path, args) -> dict:
    target = _probe_file(directory, spec.name)
    if target.exists() and not args.force_probe:
        return _reproject_probe(
            json.loads(target.read_text()), _cell_replan_sizes(context, spec, args)
        )
    sizes = _cell_replan_sizes(context, spec, args)
    weeks = stratified_probe_weeks(len(sizes), n_points=spec.probe_points)
    record = {
        "cell": spec.name,
        "lookback_regimes": spec.lookback_regimes,
        "probe_weeks": list(weeks),
        "n_replans_per_path": len(sizes),
        "arms": {},
        "note": (
            "timing only: the banked state is a ramp, not the season's own trajectory, so the "
            "SOLUTIONS are not the closed loop's. The LP SIZE at each week is exactly the "
            "season's, which is what the cost curve is a function of. Probe rows can never "
            "reach the paired statistic."
        ),
    }
    started = time.perf_counter()
    for mode in spec.probe_modes:
        timings = probe_replan_cost(
            context,
            mode=mode,
            lookback_regimes=spec.lookback_regimes,
            weeks=weeks,
            full_draw_size=args.full_draw_size,
            temperature_season_sigma_c=args.sigma,
        )
        projection = project_arm_path_wall_s(timings=timings, all_n_regimes=sizes)
        record["arms"][mode] = {
            "timings": [t.to_mapping() for t in timings],
            "n_non_optimal_probes": sum(1 for t in timings if t.solve_status != "optimal"),
            **projection,
        }
        print(
            f"  [{spec.name}] {mode}: week-0 {timings[0].wall_s:.2f}s, "
            f"exponent b={projection['fit']['b']:.2f}, "
            f"projected path {projection['projected_wall_s']:.0f}s",
            flush=True,
        )
    record["wall_s"] = time.perf_counter() - started
    _write_json(target, record)
    return record


# --- reporting ---------------------------------------------------------------------------------


def _mde_block(*, sd, sd_low, sd_high, n_values: dict[str, int]) -> dict:
    out = {}
    for label, n in n_values.items():
        out[label] = {
            "n": n,
            "at_sd_point": minimum_detectable_effect(sd=sd, n=n, power=POWER, alpha=ALPHA),
            "at_sd_ci95_low": minimum_detectable_effect(
                sd=sd_low, n=n, power=POWER, alpha=ALPHA
            ),
            "at_sd_ci95_high": minimum_detectable_effect(
                sd=sd_high, n=n, power=POWER, alpha=ALPHA
            ),
        }
    return out


def _required_n(*, sd, target: float) -> int | None:
    """Smallest n whose MDE at ``sd`` is at or below ``target``."""

    if sd is None:
        return None
    return required_sample_size(
        sd=sd, target_effect=target, power=POWER, alpha=ALPHA
    )


def _paths_prefix_check(context, p, *, sizes=(3, 20, 24, 60)) -> dict:
    """The pilot's realized paths must be a PREFIX of the full design's draw.

    Verified rather than asserted: the same index is drawn at several draw sizes and the weather,
    solar and gas price are hashed. ``sample_scenarios`` consumes a fixed number of RNG draws per
    scenario and never looks ahead, which is why this holds — but "which is why" is not evidence.
    """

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

    per_size = {}
    for size in sizes:
        paths = draw_realized_paths(context.days, p, full_draw_size=size)
        per_size[str(size)] = [digest(path) for path in paths[: min(size, sizes[0])]]
    reference = per_size[str(sizes[0])]
    return {
        "draw_sizes_compared": list(sizes),
        "prefix_digests": reference,
        "prefix_holds": all(value == reference for value in per_size.values()),
        "truth_seed": p.seed + 10_000,
        "note": (
            "index i is the same realized season at every draw size, so the pilot's rows extend "
            "to the full design rather than being discarded by it"
        ),
        "physics_and_surrogate_share_the_draw": _physics_draw_check(context, p, digest),
    }


def _physics_draw_check(context, p, digest) -> dict:
    """Do both plants execute the SAME realized path at index i?

    ``mpc_physics_sweep._run_one_path`` regenerates its own path in the child process, so the
    cross-plant pairing is only as good as that regeneration agreeing with the surrogate's draw.
    Checked here rather than argued: the worker's day slice is rebuilt from the resolved weather
    exactly as the worker builds it, the sampler is called with the worker's arguments, and the
    resulting paths are hashed against the surrogate's.

    The one structural way they can diverge is ``start_day_offset``: the worker slices
    ``days[:horizon_days]`` and ignores it, while the surrogate honours it. That is reported as
    its own field rather than folded into the boolean.
    """

    from greenflux.analysis.scenarios import (
        aggregate_weather_to_periods,
        estimate_weather_variability,
        sample_scenarios,
    )
    from greenflux.studies.planning_common import _resolve_project, _resolve_weather

    project = _resolve_project(context.project_id, projects_root=context.projects_root)
    weather = _resolve_weather(
        project, data_root=context.data_root, forcing_source=p.forcing_source
    )
    worker_days = aggregate_weather_to_periods(weather, period_days=1.0)[: p.horizon_days]
    tsig, ssig = estimate_weather_variability(worker_days)
    worker_paths = sample_scenarios(
        worker_days,
        n_scenarios=p.n_realized_paths,
        seed=p.seed + 10_000,
        temperature_season_sigma_c=p.temperature_season_sigma_c,
        temperature_ar1_rho=p.temperature_ar1_rho,
        temperature_daily_sigma_c=tsig,
        solar_relative_sigma=ssig,
        solar_season_sigma=p.solar_season_sigma,
        gas_price_mean=p.gas_price_mean,
        gas_price_sigma_log=p.gas_price_sigma_log,
    )
    surrogate_paths = draw_realized_paths(
        context.days, p, full_draw_size=p.n_realized_paths
    )
    compared = min(8, len(worker_paths), len(surrogate_paths))
    matches = [
        digest(worker_paths[i]) == digest(surrogate_paths[i]) for i in range(compared)
    ]
    return {
        "holds": all(matches) and bool(matches),
        "n_paths_compared": compared,
        "per_index_match": matches,
        "start_day_offset": p.start_day_offset,
        "start_day_offset_is_the_one_divergence_mode": (
            "the worker slices days[:horizon_days] and ignores start_day_offset; the surrogate "
            "honours it. At start_day_offset=0 the two slices are identical."
        ),
    }


def _projection(cells: dict, probes: dict, *, sigma: float, budget_workers: int) -> dict:
    """The 05-CONTEXT design's cost, built from EACH cell's OWN measured rate."""

    def paired_rate(name):
        record = cells.get(name, {}).get("rate")
        return None if record is None else record.get("wall_s_per_path")

    def probe_projection(name, mode):
        arms = probes.get(name, {}).get("arms", {})
        return arms.get(mode, {}).get("projected_wall_s")

    def arm_rate(name, mode):
        """The MEASURED per-arm planner wall clock, averaged over that cell's completed paths.

        Available on the surrogate only: the physics worker runs both arms in one process, so its
        rows carry no per-arm split (see PairedRow.wall_s_*).
        """

        return (cells.get(name, {}).get("measured_arm_wall_s") or {}).get(mode)

    surrogate_l2 = paired_rate("surrogate_L2")
    surrogate_l1 = paired_rate("surrogate_L1")
    physics_l2 = paired_rate("physics_L2")
    probe_l2_adaptive = probe_projection("probe_L2", ADAPTIVE_ARM)
    probe_l2_baseline = probe_projection("probe_L2", BASELINE_ARM)
    probe_l1_adaptive = probe_projection("probe_L1", ADAPTIVE_ARM)
    probe_lnone_adaptive = probe_projection("probe_LNone", ADAPTIVE_ARM)

    def hours(seconds):
        return None if seconds is None else seconds / 3600.0

    arms = {
        "surrogate_L2_paired_path_s": surrogate_l2,
        "surrogate_L1_paired_path_s": surrogate_l1,
        "physics_L2_paired_path_s": physics_l2,
        "probe_projected_adaptive_L2_path_s": probe_l2_adaptive,
        "probe_projected_baseline_path_s": probe_l2_baseline,
        "probe_projected_adaptive_L1_path_s": probe_l1_adaptive,
        "probe_projected_adaptive_LNone_path_s": probe_lnone_adaptive,
        "measured_arm_wall_s": {
            name: record.get("measured_arm_wall_s")
            for name, record in cells.items()
            if record.get("measured_arm_wall_s")
        },
    }
    design = {}
    design["physics_calibrated_sigma_L2"] = {
        "n": DESIGN_N_PHYSICS,
        "rate_source": "physics_L2 measured wall_s_per_path (both arms, one worker per path)",
        "per_path_s": physics_l2,
        "hours": hours(None if physics_l2 is None else physics_l2 * DESIGN_N_PHYSICS),
        "wall_hours_note": (
            "the physics sweep is embarrassingly parallel over paths, so the WALL time is this "
            "divided by the worker count; the hours here are CPU-path hours"
        ),
    }
    design["surrogate_sigma_sweep_L2"] = {
        "n": DESIGN_N_SURROGATE,
        "sigmas": list(SENSITIVITY_SIGMAS),
        "rate_source": (
            "surrogate_L2 measured wall_s_per_path at sigma="
            f"{sigma}; sigma changes the DRAW, not the LP's size or lookback, so the same rate "
            "is applied across the four sigma cells — stated as an assumption, not hidden"
        ),
        "per_path_s": surrogate_l2,
        "hours": hours(
            None
            if surrogate_l2 is None
            else surrogate_l2 * DESIGN_N_SURROGATE * len(SENSITIVITY_SIGMAS)
        ),
    }
    measured_l1_adaptive = arm_rate("surrogate_L1", ADAPTIVE_ARM)
    incremental_l1 = (
        measured_l1_adaptive if measured_l1_adaptive is not None else probe_l1_adaptive
    )
    incremental_l1_source = (
        "surrogate_L1's own MEASURED adaptive-arm wall clock"
        if measured_l1_adaptive is not None
        else "probe_L1's projected adaptive-arm cost (the paired cell has not run)"
    )
    design["surrogate_lookback_L1"] = {
        "n": DESIGN_N_SURROGATE,
        "rate_source": (
            f"{incremental_l1_source}. stochastic_mpc is lookback-invariant by construction "
            "(affine_active = adaptive and p.affine_rule), so the calibrated-sigma L=2 cell's "
            "baseline arm is reused rather than re-run and only the adaptive arm is incremental "
            "here — which removes ~25% of the compute and the spurious pairing 04-REVIEW.md "
            "criticised in Phase 4's lookback_effect_on_closed_loop."
        ),
        "per_path_s": incremental_l1,
        "hours": hours(
            None if incremental_l1 is None else incremental_l1 * DESIGN_N_SURROGATE
        ),
    }
    design["surrogate_sampler_cell_optional"] = {
        "n": DESIGN_N_SURROGATE,
        "rate_source": (
            "surrogate_L2 measured rate; use_weather_process=False changes which sampler draws "
            "the ensemble, not the LP's size"
        ),
        "per_path_s": surrogate_l2,
        "hours": hours(None if surrogate_l2 is None else surrogate_l2 * DESIGN_N_SURROGATE),
    }
    probe_vs_measured = {}
    for cell, probe_cell in (
        ("surrogate_L2", "probe_L2"),
        ("surrogate_L1", "probe_L1"),
        ("surrogate_LNone", "probe_LNone"),
    ):
        for mode in ARMS:
            measured = arm_rate(cell, mode)
            projected = probe_projection(probe_cell, mode)
            if measured is None or projected is None:
                continue
            probe_vs_measured[f"{cell}.{mode}"] = {
                "measured_s": measured,
                "probe_projected_s": projected,
                "projected_over_measured": projected / measured,
            }
    measured_lnone = arm_rate("surrogate_LNone", ADAPTIVE_ARM)
    measured_baseline = arm_rate("surrogate_L2", BASELINE_ARM)
    not_in_design = {
        "surrogate_LNone_adaptive_arm_s_measured": measured_lnone,
        "surrogate_LNone_adaptive_arm_s_probe_projected": probe_lnone_adaptive,
        "surrogate_LNone_per_path_s": (
            None
            if (measured_lnone or probe_lnone_adaptive) is None
            else (measured_lnone if measured_lnone is not None else probe_lnone_adaptive)
            + (measured_baseline if measured_baseline is not None else (probe_l2_baseline or 0.0))
        ),
        "why_not_in_design": (
            "L=None is the one lookback whose Phase 4 out-of-sample verdict was 'loses'; the "
            "design compares L=2 against L=1. Timed here because the first draft's pilot "
            "structurally could not see this cell, which is where its compute error lived."
        ),
    }
    total = [
        value["hours"]
        for key, value in design.items()
        if key != "surrogate_sampler_cell_optional" and value["hours"] is not None
    ]
    complete = len(total) == len(design) - 1
    cpu_hours = sum(total) if total else None
    wall_hours = None if cpu_hours is None else cpu_hours / max(budget_workers, 1)
    return {
        "measured_rates_s": arms,
        "probe_vs_measured": probe_vs_measured,
        "probe_vs_measured_note": (
            "the probe's projection is checked against the completed paths wherever both exist. "
            "It is a cost estimate built from five stratified replans with a ramped banked "
            "state, so it is not expected to be exact; the ratio is reported so a budget quoted "
            "from a probe alone carries its own calibration rather than being trusted."
        ),
        "design_cells": design,
        "not_in_design": not_in_design,
        "required_hours_core": cpu_hours,
        "required_cpu_path_hours": cpu_hours,
        "required_wall_hours_at_workers": wall_hours,
        "budget_workers": budget_workers,
        "required_hours_is_complete": complete,
        "budget_hours": DESIGN_BUDGET_HOURS,
        "budget_basis": (
            "WALL hours at budget_workers. Every cell is embarrassingly parallel over realized "
            "paths, so the schedule constraint the budget expresses is elapsed time on the host "
            "that runs it, not summed CPU. Both bases are reported because they differ by the "
            "worker count and 05-CONTEXT's own ~16-19 h figure mixes them: its ~11.5 h surrogate "
            "arm is serial CPU while its ~3.5 h physics arm is only reachable with parallelism."
        ),
        "fits_budget": (
            None if not complete else bool(wall_hours <= DESIGN_BUDGET_HOURS)
        ),
        "fits_budget_on_cpu_basis": (
            None if not complete else bool(cpu_hours <= DESIGN_BUDGET_HOURS)
        ),
        "constant_rate_assumption_rejected": (
            "every cell is projected from its own measured cost curve. The fitted exponent b in "
            "each probe's fit block is the evidence: b>0 means a per-replan rate taken from a "
            "small instance cannot be multiplied by the replan count, which is the ~30x error "
            "the plan critique found."
        ),
    }


def _verdict(*, stats, target_effect, projection) -> dict:
    """One of PROCEED / RESIZE / UNDERPOWERED / BUDGET_EXCEEDED, with the rule stated."""

    rule = (
        "sized on the sd's CONFIDENCE INTERVAL, never its point estimate. PROCEED only if the "
        "design's n is adequately powered (80%, alpha 0.05) to detect the declared target effect "
        "at the UPPER sd bound; UNDERPOWERED only if it fails at the LOWER bound; otherwise "
        "RESIZE. BUDGET_EXCEEDED is evaluated first and separately: it means the design does not "
        "fit the declared budget, not that the effect is too small to see."
    )
    if stats.degenerate_sample or stats.sd is None or stats.sd_ci95_high is None:
        return {
            "verdict": "RESIZE",
            "power_verdict": "RESIZE",
            "rule": rule,
            "rationale": (
                "the pilot's paired sample is degenerate ("
                f"{stats.degenerate_reason}), so no sd interval exists and no n can be "
                "defended. Resize means: run more paths before sizing anything."
            ),
            "required_n_at_sd_ci95_high": None,
            "target_effect": target_effect,
        }
    n_target = DESIGN_N_PHYSICS
    mde_high = minimum_detectable_effect(
        sd=stats.sd_ci95_high, n=n_target, power=POWER, alpha=ALPHA
    )
    mde_low = minimum_detectable_effect(
        sd=stats.sd_ci95_low, n=n_target, power=POWER, alpha=ALPHA
    )
    required = _required_n(sd=stats.sd_ci95_high, target=target_effect)
    if mde_high is not None and mde_high <= target_effect:
        power_verdict = "PROCEED"
        rationale = (
            f"at the design's n={n_target} the MDE is {mde_high:.6g} even at the upper sd bound "
            f"({stats.sd_ci95_high:.6g}), at or below the declared target effect "
            f"{target_effect:.6g}."
        )
    elif mde_low is not None and mde_low > target_effect:
        power_verdict = "UNDERPOWERED"
        rationale = (
            f"even at the LOWER sd bound ({stats.sd_ci95_low:.6g}) the MDE at n={n_target} is "
            f"{mde_low:.6g}, above the declared target effect {target_effect:.6g}. The design "
            "cannot resolve a material difference; the reportable result is a bounded null, and "
            "the bound it may claim is the MDE at the UPPER sd bound, not this one."
        )
    else:
        power_verdict = "RESIZE"
        rationale = (
            f"the sd interval straddles the decision: MDE at n={n_target} is {mde_low:.6g} at "
            f"the lower sd bound and {mde_high:.6g} at the upper, against a target effect of "
            f"{target_effect:.6g}. Powered at the upper bound requires n="
            f"{required}."
        )
    verdict = power_verdict
    if projection.get("fits_budget") is False:
        verdict = "BUDGET_EXCEEDED"
        rationale = (
            f"the design projects to {projection['required_wall_hours_at_workers']:.1f} wall "
            f"hours at {projection['budget_workers']} workers "
            f"({projection['required_cpu_path_hours']:.1f} CPU-path hours) from the measured "
            f"per-cell rates, against a declared budget of {DESIGN_BUDGET_HOURS:.0f} h. This is "
            f"a fit problem, not a power problem; the power verdict on the same data is "
            f"{power_verdict}. "
        ) + rationale
    observed = None if stats.mean is None else abs(stats.mean)
    return {
        "verdict": verdict,
        "power_verdict": power_verdict,
        "rule": rule,
        "rationale": rationale,
        "design_n_sized_on": n_target,
        "mde_at_design_n": {"at_sd_ci95_low": mde_low, "at_sd_ci95_high": mde_high},
        "required_n_at_sd_ci95_high": required,
        "required_n_at_sd_point": _required_n(sd=stats.sd, target=target_effect),
        "required_n_at_sd_ci95_low": _required_n(sd=stats.sd_ci95_low, target=target_effect),
        "required_n_note": (
            "the three required-n figures span the sd interval, and at a small pilot n they span "
            "it very widely: the chi-square upper bound at n=3 is about 6.3x the point estimate "
            "and n scales with sd SQUARED, so the upper-bound figure is dominated by the pilot's "
            "own scale rather than by the effect. That is the argument for finishing the pilot "
            "at n=20 before sizing anything, not for enlarging the design to match it."
        ),
        "target_effect": target_effect,
        "observed_effect_detectability": {
            "observed_abs_mean": observed,
            "detectable_at_design_n_and_upper_sd": (
                None if observed is None or mde_high is None else bool(observed >= mde_high)
            ),
            "observed_over_target_effect": (
                None if observed is None or target_effect <= 0 else observed / target_effect
            ),
            "note": (
                "diagnostic only, and circular by construction — a pilot that happened to draw a "
                "large difference would declare itself powered. It is reported because a design "
                "that cannot resolve the declared materiality anchor may still comfortably "
                "resolve the effect that is actually there, and those are different facts."
            ),
        },
    }


def _baseline_lookback_invariance(per_cell: dict) -> dict:
    """Is ``stochastic_mpc`` really the same season at every lookback, on the same path?

    ``affine_active = adaptive and p.affine_rule`` makes the baseline arm lookback-invariant BY
    CONSTRUCTION, and the whole design rests on it: 05-CONTEXT reuses one baseline across the
    ``L=2`` and ``L=1`` cells, which removes ~25% of the compute and removes the spurious pairing
    ``04-REVIEW.md`` criticised in Phase 4's ``lookback_effect_on_closed_loop``. A construction
    argument is not a measurement, so it is checked here: the same plant, sigma and path index
    must give a bit-identical baseline margin at every lookback.
    """

    by_key: dict = {}
    for name, cell in per_cell.items():
        for row in cell["rows"]:
            key = (row["plant"], row["temperature_season_sigma_c"], row["path_index"])
            by_key.setdefault(key, []).append(
                (name, row["lookback_regimes"], row["margin_stochastic_mpc"])
            )
    groups = []
    for key, entries in sorted(by_key.items(), key=lambda item: str(item[0])):
        if len(entries) < 2:
            continue
        margins = {entry[2] for entry in entries}
        groups.append(
            {
                "plant": key[0],
                "temperature_season_sigma_c": key[1],
                "path_index": key[2],
                "lookbacks": [
                    {"cell": name, "lookback_regimes": lookback, "margin": margin}
                    for name, lookback, margin in entries
                ],
                "identical": len(margins) == 1,
            }
        )
    return {
        "checked_groups": groups,
        "holds": bool(groups) and all(group["identical"] for group in groups),
        "n_groups_checked": len(groups),
        "why_it_matters": (
            "if it holds, Plans 05-02 and 05-03 run the baseline ONCE per (plant, sigma) and "
            "reuse it across lookbacks. If a group is not identical, the reuse is unsound and "
            "the lookback comparison would confound the baseline with the rule."
        ),
        "not_checked_when": (
            "no path index appears in two lookback cells; the check is silent rather than "
            "vacuously true (holds is False when no group could be formed)"
        ),
    }


def _arm_wall_s(rows) -> dict | None:
    """Mean per-arm planner wall clock over a cell's rows, or None where the plant cannot split it.

    The physics worker runs both arms in one process, so its rows carry ``None`` for both. That is
    a property of the payload, not a missing measurement, and it is returned as ``None`` rather
    than a zero that would read as "free".
    """

    adaptive = [r.wall_s_adaptive_mpc for r in rows if r.wall_s_adaptive_mpc is not None]
    baseline = [r.wall_s_stochastic_mpc for r in rows if r.wall_s_stochastic_mpc is not None]
    if not adaptive or not baseline:
        return None
    return {
        ADAPTIVE_ARM: statistics.fmean(adaptive),
        BASELINE_ARM: statistics.fmean(baseline),
        "n_paths": len(adaptive),
    }


def _assemble(*, args, context, p, probes, timings, study_bytes, wall_s) -> dict:
    directory = Path(args.checkpoint_dir)
    headline_rows = [
        _row_from_mapping(record)
        for _index, record in sorted(_load_rows(directory, HEADLINE_CELL).items())
    ]
    per_cell = {}
    for name, spec in CELLS.items():
        if spec.kind != "paired":
            continue
        records = _load_rows(directory, name)
        if not records:
            continue
        rows = [_row_from_mapping(record) for _i, record in sorted(records.items())]
        stats = paired_statistics(rows)
        per_cell[name] = {
            "plant": spec.plant,
            "lookback_regimes": spec.lookback_regimes,
            "n_rows": len(rows),
            "path_indices": sorted(records),
            "margin_unit": rows[0].margin_unit,
            "rows": [row.to_mapping() for row in rows],
            "paired": stats.to_mapping(),
            "rate": _load_rate(directory, name),
            "measured_arm_wall_s": _arm_wall_s(rows),
            "this_run": timings.get(name),
        }
    invariance = _baseline_lookback_invariance(per_cell)
    if not headline_rows:
        raise SystemExit(
            f"no rows checkpointed for the headline cell '{HEADLINE_CELL}'; nothing to report"
        )
    stats = paired_statistics(headline_rows)
    baseline_scale = statistics.fmean(
        abs(row.margin_stochastic_mpc) for row in headline_rows
    )
    target_effect = MATERIALITY_FRACTION * baseline_scale
    projection = _projection(
        per_cell, probes, sigma=args.sigma, budget_workers=args.budget_workers
    )
    verdict = _verdict(stats=stats, target_effect=target_effect, projection=projection)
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
            "why": (
                "sizing on a point estimate is close to a coin flip at a pilot's n: at n=20 the "
                "interval spans about [0.76x, 1.46x] of the point estimate"
            ),
        }
    )
    mde = None
    if sd_interval is not None:
        mde = _mde_block(
            sd=stats.sd,
            sd_low=stats.sd_ci95_low,
            sd_high=stats.sd_ci95_high,
            n_values={
                f"pilot_n_{stats.n}": stats.n,
                "n_24_surrogate": DESIGN_N_SURROGATE,
                "n_65_physics": DESIGN_N_PHYSICS,
            },
        )
        mde["power"] = POWER
        mde["alpha"] = ALPHA
        mde["interpretation"] = (
            "A NULL MAY ONLY CLAIM WHAT THE MDE AT THE UPPER SD BOUND SUPPORTS. Reporting "
            "'no effect larger than X' using the point-estimate MDE overstates what was ruled "
            "out, because the sd itself is estimated: at this pilot's n the true sd may be up "
            f"to {sd_interval['ci95_high_multiple']:.2f}x the point estimate, and the effect "
            "that could still be hiding scales with it."
        )
    measured_cells = sorted(per_cell)
    return {
        "pilot_scale": args.pilot_scale,
        "pilot_scale_note": (
            f"pilot_scale={args.pilot_scale!r}; the headline cell '{HEADLINE_CELL}' carries "
            f"n={stats.n} retained path(s). At smoke scale the sd estimate is very weak — the "
            "chi-square interval on it is what says how weak — and the verdict it supports is "
            "provisional. Rerunning at the full n resumes from the same checkpoint directory and "
            "OVERWRITES this artifact with the larger sample; the rows already here are kept."
        ),
        "cells_measured": measured_cells,
        "baseline_is_lookback_invariant": invariance,
        "cells_not_measured": [
            name
            for name, spec in CELLS.items()
            if spec.kind == "paired" and name not in per_cell
        ],
        "cells_not_measured_note": (
            "a paired cell with no rows was not run. The use_weather_process=False sampler cell "
            "is not one of these: it is not a cell of this pilot at all, and 05-CONTEXT records "
            "it as optional — R6 as measured here is at ONE sampler setting."
        ),
        "verdict": verdict["verdict"],
        "verdict_detail": verdict,
        "headline_cell": HEADLINE_CELL,
        "paired": stats.to_mapping(),
        "sd_interval": sd_interval,
        "mde": mde,
        "target_effect": {
            "value": target_effect,
            "materiality_fraction": MATERIALITY_FRACTION,
            "baseline_margin_scale": baseline_scale,
            "declared": (
                "fixed as a module constant before any Phase 5 number existed; relative because "
                "the margin's scale is a property of the instance"
            ),
            "observed_effect_diagnostic": (
                None if stats.mean is None else abs(stats.mean)
            ),
            "observed_effect_is_not_the_target": (
                "the observed |mean| is reported as a diagnostic only. Sizing on it would be "
                "circular: a pilot that happened to draw a large difference would declare "
                "itself powered."
            ),
        },
        "use_weather_process": True,
        "use_weather_process_consequence": (
            "R6 is measured at ONE sampler setting. The use_weather_process=False cell is the "
            "optional sampler arm in 05-CONTEXT; if it is not run, that is stated rather than "
            "left to be inferred."
        ),
        "cells": per_cell,
        "probes": probes,
        "projection": projection,
        "paths": _paths_prefix_check(context, p),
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
            "reductions_applied": ["n_realized_paths"],
            "reductions_note": (
                "the obligation, the contracts, cdd_required, the horizon and n_scenarios are "
                "the study's own; only the number of realized paths is reduced"
            ),
        },
        "carried_forward_sd": None,
        "carried_forward_sd_note": (
            "NO prior standard deviation is carried forward. Phase 4's 0.0158 came from n=2 on a "
            "substituted 28-day instance with one terminal obligation on a linear surrogate; "
            "this instance runs 112 days with nine cumulative deadlines. The design is sized "
            "only by the measurement in this file."
        ),
        "limitations": [
            "mode_divergence is unavailable on the physics plant: _picklable_outcome does not "
            "carry weekly_setpoints across the process pool, so ROADMAP criterion 2 is a "
            "surrogate-only claim.",
            "the probe cells time replans with a ramped banked state rather than the season's "
            "own trajectory; their LP SIZES are the season's, their solutions are not.",
            "handoff risk 3: only the affine intercept a_0 is committed, so the rule reaches the "
            "applied action solely through the LP's valuation of downstream recourse. A "
            "near-null is the prior expectation, not a harness failure.",
            "handoff risk 6: the Phase 4 gate did not show this difference to be non-zero.",
        ],
        "timing_s": {"total": wall_s, "per_cell": timings},
        "provenance": _provenance(study_bytes),
    }


# --- main ----------------------------------------------------------------------------------------


def _parse_paths(text: str | None) -> tuple[int, ...] | None:
    if not text:
        return None
    return tuple(int(part) for part in text.replace(",", " ").split())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cells", default=None, help="comma-separated cell names")
    parser.add_argument("--paths", default=None, help="explicit path indices for paired cells")
    parser.add_argument("--n-paths", type=int, default=None, help="paths = range(N)")
    parser.add_argument("--pilot-scale", default="smoke", choices=("smoke", "full"))
    parser.add_argument("--full-draw-size", type=int, default=FULL_DRAW_SIZE)
    parser.add_argument("--sigma", type=float, default=CALIBRATED_SIGMA)
    parser.add_argument("--projects-root", default=str(REPO_ROOT / "projects"))
    parser.add_argument("--data-root", default=str(REPO_ROOT / "data" / "raw"))
    parser.add_argument("--checkpoint-dir", default=str(DEFAULT_CHECKPOINT))
    parser.add_argument(
        "--context-cache",
        default=None,
        help=(
            "path to a pickled PlantContext. Defaults to plant_context.pkl inside the "
            "checkpoint directory, which is written on first use, so a resume never repeats "
            "the ~13 min macro calibration and yield-response measurement."
        ),
    )
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--max-workers", type=int, default=None)
    parser.add_argument(
        "--budget-workers",
        type=int,
        default=os.cpu_count() or 1,
        help="workers the FULL design would be run with, for the wall-hour projection",
    )
    parser.add_argument("--force-probe", action="store_true")
    parser.add_argument(
        "--no-report",
        action="store_true",
        help=(
            "run the requested cells and checkpoint them, but do not assemble the artifact. "
            "For splitting a cell across concurrent processes: only the final --report-only "
            "pass writes the artifact, so the shards cannot race on it."
        ),
    )
    parser.add_argument(
        "--report-only",
        action="store_true",
        help="assemble the artifact from the checkpoint without running anything",
    )
    args = parser.parse_args(argv)

    study_bytes = STUDY_PATH.read_bytes()
    study = json.loads(study_bytes)
    params_mapping = cell_params_mapping(
        study["params"],
        lookback_regimes=2,
        temperature_season_sigma_c=args.sigma,
        full_draw_size=args.full_draw_size,
    )
    directory = Path(args.checkpoint_dir)
    directory.mkdir(parents=True, exist_ok=True)
    if args.context_cache is None:
        args.context_cache = str(directory / "plant_context.pkl")

    started = time.perf_counter()
    print(
        "resolving the plant context "
        f"(study sha256 {hashlib.sha256(study_bytes).hexdigest()[:12]})",
        flush=True,
    )
    context = _resolve_context(args, params_mapping, study["project_id"])
    # the calibration and the yield response do not depend on the sigma or the lookback, so a
    # cached context may carry the RAW study mapping. Normalising it here means every cell, the
    # prefix check and the reported instance block all read the same configuration.
    context = replace(context, params_mapping=params_mapping)
    p = PlanningStudyParams.from_mapping(context.params_mapping)

    requested = (
        tuple(name.strip() for name in args.cells.split(",")) if args.cells else SMOKE_CELLS
    )
    for name in requested:
        if name not in CELLS:
            parser.error(f"unknown cell '{name}'; known: {sorted(CELLS)}")

    explicit = _parse_paths(args.paths)
    timings: dict = {}
    probes: dict = {}
    if not args.report_only:
        for name in requested:
            spec = CELLS[name]
            print(
                f"cell {name} ({spec.kind}, plant={spec.plant}, "
                f"L={spec.lookback_regimes})",
                flush=True,
            )
            if spec.kind == "probe":
                probes[name] = _run_probe_cell(context, spec, directory=directory, args=args)
                timings[name] = {"wall_s": probes[name].get("wall_s"), "kind": "probe"}
                continue
            if explicit is not None:
                wanted = explicit
            elif args.n_paths is not None and name == HEADLINE_CELL:
                # --n-paths sizes the HEADLINE cell only. The sd, the MDE and the verdict are all
                # computed from that cell, so it is the one the pilot's n refers to; pushing the
                # supporting cells to the same n would multiply the cost for nothing the verdict
                # reads. Name a cell with --cells and --paths to extend any of the others.
                wanted = tuple(range(args.n_paths))
            else:
                wanted = spec.smoke_paths
            timings[name] = _run_paired_cell(
                context, spec, wanted=wanted, directory=directory, args=args
            )

    for name, spec in CELLS.items():
        if spec.kind == "probe" and name not in probes:
            target = _probe_file(directory, name)
            if target.exists():
                probes[name] = _reproject_probe(
                    json.loads(target.read_text()), _cell_replan_sizes(context, spec, args)
                )

    if args.no_report:
        print("cells complete; --no-report, so no artifact was assembled")
        return 0

    artifact = _assemble(
        args=args,
        context=context,
        p=p,
        probes=probes,
        timings=timings,
        study_bytes=study_bytes,
        wall_s=time.perf_counter() - started,
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True, allow_nan=False) + "\n")
    # re-read strictly: a bare NaN literal is accepted by CPython's json but is not valid JSON,
    # and this artifact is what Plans 05-02 and 05-03 consume
    json.loads(
        out.read_text(),
        parse_constant=lambda c: (_ for _ in ()).throw(ValueError(f"non-finite literal: {c}")),
    )
    print(
        f"\nverdict: {artifact['verdict']} (power: {artifact['verdict_detail']['power_verdict']})"
    )
    print(f"paired n={artifact['paired']['n']} mean={artifact['paired']['mean']} "
          f"sd={artifact['paired']['sd']} se={artifact['paired']['se']}")
    print(f"written {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
