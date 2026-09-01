"""Decompose the realized margin of `offtake_two_layer_agc`'s collapsed physics paths.

The per-path fidelity check (``examples/check_surrogate_path_fidelity.py``) established that this
study's macro surrogate does not rank realized paths the way the full-physics plant does, and the
follow-up measurement localised the failure: the five paths the surrogate rates HIGHEST are the
physics plant's five worst, and they are the five brightest in the draw. That is a *disagreement*.
It does not by itself say which of the two models is wrong, and the whole reading of R10's AGC cell
turns on the answer:

* **planner over-commitment** — the planner's yield surrogate extrapolates light, so on bright paths
  it commits to deliveries the plant cannot make and the season eats contract shortfall penalties.
  Then the surrogate is at fault, the physics number is a real control failure, and the fix is the
  production form.
* **plant misbehaviour** — the full-physics plant itself degrades at high light (crop stress, a
  state blow-up, a clipping pathology), in which case the physics arm is the unreliable one and the
  finding inverts.

``mpc_physics_sweep._picklable_outcome`` already carries what separates them — ``revenue``,
``penalty``, the three cost terms, ``realized_biomass_kg_m2`` and every delivery's target/realized/
shortfall — but the replication run flattened each season to its margin before checkpointing
(``multistage_value.physics_row_from_payload``), so the decomposition is not recoverable from the
tracked artifact and the paths have to be re-run. One path is ~950 CPU-seconds (all four modes).

**This carries a control arm**, per the project's standing rule that a verdict-deciding diagnostic
must: alongside the collapsed paths it re-runs a path where the two plants AGREE, so "penalty
dominates" or "biomass is low" is read against the same quantities on a path that went fine rather
than against an intuition about their scale.

Reproduces rather than re-derives: each re-run path's ``stochastic_mpc`` and ``adaptive_mpc``
margins are checked against the tracked replication artifact's own row, and a mismatch is reported
as a finding about the run's determinism instead of being silently accepted.

Usage:

    uv run --frozen python examples/decompose_bright_path_collapse.py
    uv run --frozen python examples/decompose_bright_path_collapse.py --paths "18 6 21"
"""

from __future__ import annotations

import argparse
import json
import pickle
import statistics
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

#: Paths the surrogate ranks in its top five and the physics plant ranks in its bottom five.
#: 18 is the worst (adaptive -89.08 against a +31 typical); 6 is the second worst and the single
#: brightest path in the draw.
DEFAULT_COLLAPSED = (18, 6)

#: The control. Path 21 is where the two plants agree most closely at the top of the physics
#: ordering (surrogate 29.71, physics 31.33) and its light sits in the bulk, so it is the "a season
#: that went fine" reference the collapsed paths are read against.
DEFAULT_CONTROL = (21,)

#: The two arms R10's paired difference is built from, and the two the reproduction check reads.
ARMS = ("stochastic_mpc", "adaptive_mpc")

#: Every mode the worker runs, all of them recorded. ``open_loop`` is the discriminator the paired
#: arms cannot supply: it commits one plan up front and never re-plans, so it carries no adaptation
#: to the realized path at all. If a bright path collapses on ``open_loop`` too, the collapse is a
#: property of the season on this plant rather than of anything the planner did in response to it;
#: if ``open_loop`` comes through intact while the re-planning arms do not, the collapse is
#: something the planner decided. It costs nothing to record -- the worker runs all four modes
#: regardless, and the earlier draft of this script threw two of them away.
MODES = ("open_loop", "deterministic_mpc", "stochastic_mpc", "adaptive_mpc")

DEFAULT_CONTEXT = Path(
    "outputs/planning/_offtake_replication_pilot/offtake_two_layer_agc/plant_context.pkl"
)
DEFAULT_ARTIFACT = Path("outputs/planning/offtake_two_layer_agc_replication.json")
DEFAULT_OUTPUT = Path("outputs/planning/agc_bright_path_decomposition.json")

#: The replication run's own lookback. Not a free parameter -- reading a decomposition at a
#: different one would not be a decomposition of the cell this is about.
LOOKBACK_REGIMES = 1


def _payload(context, mapping, *, index: int, seed: int) -> tuple:
    """The exact payload tuple ``mpc_physics_sweep._run_one_path`` consumes.

    Mirrors ``multistage_value._physics_payloads``; kept local rather than imported so this script
    reads as one piece, and asserted against that function's field order by the margin check.
    """

    return (
        context.project_id,
        str(context.projects_root),
        str(context.data_root),
        dict(mapping),
        context.coefficients,
        context.yield_response,
        index,
        int(mapping["n_realized_paths"]),
        seed,
    )


def _delivery_summary(deliveries: list[dict]) -> dict:
    """Totals over one season's contracted deliveries.

    ``shortfall_kg_m2`` is the settled miss per delivery, non-negative by construction upstream; a
    delivery that is met contributes zero, so ``n_missed`` counts the deliveries that were actually
    short rather than the ones whose target merely moved.
    """

    shortfalls = [float(d["shortfall_kg_m2"]) for d in deliveries]
    return {
        "n_deliveries": len(deliveries),
        "n_missed": sum(1 for s in shortfalls if s > 0.0),
        "total_shortfall_kg_m2": sum(shortfalls),
        "worst_shortfall_kg_m2": max(shortfalls) if shortfalls else 0.0,
        "final_target_kg_m2": float(deliveries[-1]["target"]) if deliveries else None,
        "final_realized_kg_m2": float(deliveries[-1]["realized"]) if deliveries else None,
    }


def _arm_record(outcome: dict) -> dict:
    """One arm's season, decomposed into the terms the margin is built from."""

    delivered = _delivery_summary(outcome["deliveries"])
    costs = {
        "gas_cost": outcome["gas_cost"],
        "electricity_cost": outcome["electricity_cost"],
        "co2_cost": outcome["co2_cost"],
    }
    known = [v for v in costs.values() if v is not None]
    return {
        "realized_margin": outcome["realized_margin"],
        "realized_biomass_kg_m2": outcome["realized_biomass_kg_m2"],
        "revenue": outcome["revenue"],
        "penalty": outcome["penalty"],
        **costs,
        "total_cost": sum(known) if len(known) == len(costs) else None,
        "delivery": delivered,
    }


def _path_light(context, params, *, index: int) -> dict:
    """Mean daily light and mean outdoor temperature of the realized path.

    Regenerated from the same draw the run scored, so a path's brightness travels with its
    decomposition instead of having to be looked up in a second artifact.
    """

    from greenflux.studies.multistage_value import draw_realized_paths

    scenario = draw_realized_paths(context.days, params, full_draw_size=params.n_realized_paths)[
        index
    ]
    return {
        "mean_dli_mol_m2_day": statistics.mean(scenario.period_solar_light_sum_mol_m2_day),
        "mean_outdoor_temperature_c": statistics.mean(scenario.period_outdoor_temperature_c),
    }


def _rank_correlation(xs: list[float], ys: list[float]) -> float | None:
    """Spearman rho, ties averaged. ``None`` when undefined (n < 3, or a constant sample).

    Local rather than imported: this script's only dependency beyond the study package is the
    standard library, and one rank correlation does not justify making SciPy a requirement of a
    diagnostic whose expensive part is the simulation.
    """

    n = len(xs)
    if n < 3 or len(ys) != n:
        return None

    def _ranks(values: list[float]) -> list[float]:
        order = sorted(range(len(values)), key=lambda i: values[i])
        out = [0.0] * len(values)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
                j += 1
            shared = (i + j) / 2.0 + 1.0
            for k in range(i, j + 1):
                out[order[k]] = shared
            i = j + 1
        return out

    rx, ry = _ranks(xs), _ranks(ys)
    mx, my = statistics.mean(rx), statistics.mean(ry)
    sx, sy = statistics.stdev(rx), statistics.stdev(ry)
    if sx == 0.0 or sy == 0.0:
        return None
    return sum((a - mx) * (b - my) for a, b in zip(rx, ry)) / ((n - 1) * sx * sy)


def _verdict(paths: dict[str, dict]) -> dict:
    """Separate the plant's own light response from what the planner did on top of it.

    Two questions, and the modes answer them separately:

    * **the plant** — ``open_loop`` commits ONE plan up front and never re-plans, and that plan is
      built from the planner's belief about the season rather than from the realized path, so it is
      the same schedule on every path here. Its biomass across paths is therefore the physics
      plant's own response to light, with no planner decision in it.
    * **the planner** — on a path where the fixed plan met every contracted delivery, the season was
      deliverable on this plant. If a re-planning arm then misses deliveries on that same season,
      that is a decision, not a limit.
    """

    ordered = sorted(paths.values(), key=lambda r: r["weather"]["mean_dli_mol_m2_day"])
    dli = [r["weather"]["mean_dli_mol_m2_day"] for r in ordered]
    open_loop_biomass = [r["arms"]["open_loop"]["realized_biomass_kg_m2"] for r in ordered]
    open_loop_margin = [r["arms"]["open_loop"]["realized_margin"] for r in ordered]
    paired = [
        r["arms"]["adaptive_mpc"]["realized_margin"] - r["arms"]["stochastic_mpc"]["realized_margin"]
        for r in ordered
    ]
    half = len(ordered) // 2
    deliverable = [
        {
            "path_index": r["path_index"],
            "mean_dli_mol_m2_day": r["weather"]["mean_dli_mol_m2_day"],
            "open_loop_margin": r["arms"]["open_loop"]["realized_margin"],
            "adaptive_missed": r["arms"]["adaptive_mpc"]["delivery"]["n_missed"],
            "adaptive_margin": r["arms"]["adaptive_mpc"]["realized_margin"],
            "purchased_cost_open_loop": r["arms"]["open_loop"]["total_cost"],
            "purchased_cost_adaptive": r["arms"]["adaptive_mpc"]["total_cost"],
            "biomass_open_loop": r["arms"]["open_loop"]["realized_biomass_kg_m2"],
            "biomass_adaptive": r["arms"]["adaptive_mpc"]["realized_biomass_kg_m2"],
        }
        for r in ordered
        if r["arms"]["open_loop"]["delivery"]["n_missed"] == 0
        and r["arms"]["adaptive_mpc"]["delivery"]["n_missed"] > 0
    ]
    return {
        "n_paths": len(ordered),
        "plant_layer": {
            "what": (
                "open_loop runs the same committed plan on every path, so this is the physics "
                "plant's own light response with no planner decision in it"
            ),
            "rank_correlation_dli_vs_open_loop_biomass": _rank_correlation(dli, open_loop_biomass),
            "rank_correlation_dli_vs_open_loop_margin": _rank_correlation(dli, open_loop_margin),
            "mean_open_loop_biomass_dimmest_half": statistics.mean(open_loop_biomass[:half]),
            "mean_open_loop_biomass_brightest_half": statistics.mean(open_loop_biomass[half:]),
        },
        "planner_layer": {
            "what": (
                "paths the FIXED plan delivered in full and a re-planning arm did not -- the "
                "season was deliverable on this plant, so the misses are decisions"
            ),
            "rank_correlation_dli_vs_paired_difference": _rank_correlation(dli, paired),
            "deliverable_seasons_lost_by_replanning": deliverable,
        },
    }


def _tracked_margins(artifact: Path) -> dict[int, dict]:
    """The replication run's own physics margins, keyed by path index."""

    rows = json.loads(artifact.read_text())["physics"]["rows"]
    return {
        row["path_index"]: {arm: row[f"margin_{arm}"] for arm in ARMS} for row in rows
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--paths",
        type=str,
        default=None,
        help="space-separated collapsed path indices (default: the two worst)",
    )
    parser.add_argument(
        "--control",
        type=str,
        default=None,
        help="space-separated control path indices (default: one agreeing path)",
    )
    parser.add_argument(
        "--rerun",
        action="store_true",
        help="re-run paths already present in --output instead of keeping them",
    )
    parser.add_argument("--context", type=Path, default=DEFAULT_CONTEXT)
    parser.add_argument("--artifact", type=Path, default=DEFAULT_ARTIFACT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--max-workers", type=int, default=None)
    args = parser.parse_args()

    from greenflux.studies.mpc_physics_sweep import _run_one_path
    from greenflux.studies.multistage_value import TRUTH_SEED_OFFSET, cell_params_mapping
    from greenflux.studies.params import PlanningStudyParams

    collapsed = (
        list(DEFAULT_COLLAPSED) if args.paths is None else [int(x) for x in args.paths.split()]
    )
    control = (
        list(DEFAULT_CONTROL) if args.control is None else [int(x) for x in args.control.split()]
    )
    indices = collapsed + control

    context = pickle.loads(args.context.read_bytes())
    mapping = cell_params_mapping(
        context.params_mapping,
        lookback_regimes=LOOKBACK_REGIMES,
        n_paths=len(indices),
        full_draw_size=int(context.params_mapping["n_realized_paths"]),
    )
    params = PlanningStudyParams.from_mapping(mapping)
    seed = params.seed + TRUTH_SEED_OFFSET
    tracked = _tracked_margins(args.artifact)

    # every path is ~950 CPU-seconds, so widening this sweep keeps what is already measured
    # rather than re-paying for it; --rerun forces the recomputation when that is what is wanted
    existing: dict[str, dict] = {}
    if args.output.exists() and not args.rerun:
        existing = json.loads(args.output.read_text()).get("paths", {})
    todo = [i for i in indices if str(i) not in existing]
    if existing:
        print(f"keeping {len(existing)} already-measured path(s); running {len(todo)}")

    payloads = [_payload(context, mapping, index=i, seed=seed) for i in todo]
    started = time.perf_counter()
    workers = args.max_workers or min(max(len(payloads), 1), 8)
    if not payloads:
        results = []
    elif workers == 1:
        results = [_run_one_path(payload) for payload in payloads]
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(_run_one_path, payloads))

    paths: dict[str, dict] = dict(existing)
    for index, outcomes in results:
        record = {
            "path_index": index,
            "role": "collapsed" if index in collapsed else "control",
            "weather": _path_light(context, params, index=index),
            "arms": {mode: _arm_record(outcomes[mode]) for mode in MODES},
        }
        record["difference"] = (
            record["arms"]["adaptive_mpc"]["realized_margin"]
            - record["arms"]["stochastic_mpc"]["realized_margin"]
        )
        # a re-run that does not land on the tracked margins is decomposing a different season
        # than the one the finding is about, which is a result about this harness rather than a
        # reason to read the decomposition anyway
        record["reproduces_tracked_margins"] = {
            arm: (
                None
                if index not in tracked
                else record["arms"][arm]["realized_margin"] == tracked[index][arm]
            )
            for arm in ARMS
        }
        record["tracked_margins"] = tracked.get(index)
        paths[str(index)] = record

    for index in indices:
        paths[str(index)]["role"] = "collapsed" if index in collapsed else "control"

    record = {
        "what": (
            "realized-margin decomposition of the physics paths where the AGC surrogate and the "
            "physics plant part company, against a path where they agree"
        ),
        "lookback_regimes": LOOKBACK_REGIMES,
        "collapsed_path_indices": collapsed,
        "control_path_indices": control,
        "paths": paths,
        "verdict": _verdict(paths),
        "sources": {"context": str(args.context), "artifact": str(args.artifact)},
        "wall_s": time.perf_counter() - started,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(record, indent=2, sort_keys=True, allow_nan=False) + "\n")

    for index in indices:
        row = paths[str(index)]
        print(f"\npath {index} ({row['role']}, DLI {row['weather']['mean_dli_mol_m2_day']:.2f})")
        for mode in MODES:
            a = row["arms"][mode]
            ok = row["reproduces_tracked_margins"].get(mode)
            flag = "" if ok is not False else "  <- DOES NOT REPRODUCE THE TRACKED MARGIN"
            print(
                f"  {mode:<18} margin={a['realized_margin']:+9.3f}"
                f"  revenue={a['revenue']:+9.3f}  penalty={a['penalty']:+9.3f}"
                f"  cost={a['total_cost']:+8.3f}"
                f"  biomass={a['realized_biomass_kg_m2']:.4f}"
                f"  missed={a['delivery']['n_missed']}/{a['delivery']['n_deliveries']}"
                f"  short={a['delivery']['total_shortfall_kg_m2']:.4f}{flag}"
            )
    verdict = record["verdict"]
    plant, planner = verdict["plant_layer"], verdict["planner_layer"]
    print(f"\nplant layer   rho(DLI, open_loop biomass) = "
          f"{plant['rank_correlation_dli_vs_open_loop_biomass']:+.3f}"
          f"   biomass {plant['mean_open_loop_biomass_dimmest_half']:.4f} (dim half)"
          f" -> {plant['mean_open_loop_biomass_brightest_half']:.4f} (bright half)")
    print(f"planner layer rho(DLI, paired difference)   = "
          f"{planner['rank_correlation_dli_vs_paired_difference']:+.3f}")
    for row in planner["deliverable_seasons_lost_by_replanning"]:
        print(f"  path {row['path_index']} (DLI {row['mean_dli_mol_m2_day']:.2f}): the fixed plan met "
              f"9/9 at {row['open_loop_margin']:+.2f}; adaptive missed "
              f"{row['adaptive_missed']}/9 at {row['adaptive_margin']:+.2f}")
    print(f"\nwritten {args.output}  ({record['wall_s']:.1f} s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
