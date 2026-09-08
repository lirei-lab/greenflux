"""Per-path fidelity between the macro surrogate plant and the full-physics plant.

``surrogate_bias`` (``studies/runners.py:_attach_surrogate_bias``) compares the two plants'
**mean margin per mode**. That check is structurally blind to a *ranking* disagreement: the two
plants can agree on every mode's mean while disagreeing about which realized paths are the good
ones, because averaging discards the pairing. A paired difference measured through the surrogate
is only interpretable if the surrogate ranks paths the way the plant does, so the mean-level check
is not sufficient to license one.

This computes what the mean-level check cannot see: the correlation, across the SAME path indices,
between the two plants' outcomes. Three quantities, because the third is only interpretable
against the first:

* ``baseline`` — the two-stage arm's margin, surrogate vs physics. This is the **control**: it
  carries no adaptivity, so a disagreement here is the surrogate's own approximation error and
  nothing else.
* ``adaptive`` — the same, for the adaptive arm.
* ``difference`` — the paired gain itself (adaptive minus baseline), surrogate vs physics. This is
  the quantity a value claim rests on.

Three things the whole-sample correlations cannot say, added 2026-09-08 after the first version of
this check was over-read:

* ``tail_decomposition`` — a near-zero correlation is ambiguous between "carries no information"
  and "ranks the bulk well and inverts on one tail", and those want opposite responses. Reported as
  a curve over k rather than at one k, because a k chosen after seeing the data is not a finding.
* ``mechanism_axis`` — which weather channel the disagreement ranks with. A fidelity failure that
  ranks with a physical channel is diagnosable; one that ranks with nothing is not. Optional: it
  needs the untracked cached ``PlantContext``, and records its own absence rather than raising.
* the Phase 5 affine-value cell, so the contrast has three points rather than two.

**A verdict of "no usable rank fidelity" does not on its own say which model is wrong.** On
``offtake_two_layer_agc`` the follow-up found the disagreement ranks with light and the PLANT is the
one at fault there -- it runs sealed, at 131-269 ppm CO2 against 649-1041 ppm measured in the real
greenhouses. See ``examples/trace_sealed_greenhouse.py``. This check locates a disagreement; it does
not adjudicate it.

A negative ``baseline`` correlation means the surrogate and the plant disagree about which weather
realizations are favourable. When that holds, a paired difference measured on the surrogate does
not transfer to the plant, and no amount of additional sampling fixes it -- the two plants are
answering different questions.

Reads the tracked replication artifacts; runs no simulation.
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import statistics
from pathlib import Path

DEFAULT_ARTIFACTS = (
    Path("outputs/planning/offtake_two_layer_replication.json"),
    Path("outputs/planning/offtake_two_layer_agc_replication.json"),
)

#: Control-arm rank correlation at or below which the surrogate is judged to carry no usable
#: ordering information about the plant. Declared here rather than inline because it is a
#: threshold, and a threshold chosen after seeing the answer is not a threshold. 0.3 is a
#: conventional weak-correlation boundary; the two measured cells (+0.96 and -0.06) sit far
#: enough either side that nothing here turns on its exact value.
RANK_FIDELITY_FLOOR = 0.3

#: Tail sizes the decomposition is reported at. A CURVE rather than one number, deliberately: the
#: whole-sample correlation on `offtake_two_layer_agc` is two opposite behaviours cancelling, and
#: the k at which that becomes visible was found by looking. Reporting one k chosen after seeing
#: the answer would repeat the mistake this script's own floor is already caveated for, so the
#: reader gets the shape and can see whether the split is a real regime or an artefact of one k.
TAIL_SIZES = (1, 2, 3, 4, 5, 6, 8)

#: Where the cached ``PlantContext`` for a study lives, if Plan 08-01's pilot ran locally. Needed
#: only for the mechanism axis, which regenerates the realized draw to recover each path's weather.
#: NOT tracked, so the axis is optional and its absence is recorded rather than raised.
PLANT_CONTEXT_TEMPLATE = "outputs/planning/_offtake_replication_pilot/{study_id}/plant_context.pkl"

#: The Phase 5 affine-value cell, assembled from two artifacts rather than one. Same instance as
#: `offtake_two_layer` at a different sigma and lookback, so it is a robustness check rather than
#: an independent third instance -- but it does rule out sigma and lookback as the discriminator
#: between the cell that transfers and the cell that does not.
AFFINE_VALUE_PHYSICS = Path("outputs/planning/affine_value_physics.json")
AFFINE_VALUE_SURROGATE_ROWS = (
    "outputs/planning/_affine_value_surrogate/row__L2_sigma_0.3521728515625__*.json"
)


def _pearson(xs: list[float], ys: list[float]) -> tuple[float, float] | tuple[None, None]:
    """Return ``(r, t)`` for the paired samples, or ``(None, None)`` if undefined.

    ``t = r * sqrt((n - 2) / (1 - r^2))`` on ``n - 2`` degrees of freedom. Undefined for n < 3, for
    a zero-variance sample, and at ``|r| == 1`` -- each is returned as ``None`` rather than raised,
    because a degenerate cell is a finding about that cell, not a reason to abandon the others.
    """

    n = len(xs)
    if n < 3 or len(ys) != n:
        return None, None
    sx, sy = statistics.stdev(xs), statistics.stdev(ys)
    if sx == 0.0 or sy == 0.0:
        return None, None
    mx, my = statistics.mean(xs), statistics.mean(ys)
    r = sum((a - mx) * (b - my) for a, b in zip(xs, ys)) / ((n - 1) * sx * sy)
    if abs(r) >= 1.0:
        return r, None
    return r, r * ((n - 2) / (1.0 - r * r)) ** 0.5


def _ranks(values: list[float]) -> list[float]:
    """Ascending ranks, ties averaged."""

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


def _spearman(xs: list[float], ys: list[float]) -> tuple[float, float] | tuple[None, None]:
    """Pearson on ranks.

    Reported alongside ``_pearson`` because these samples are small (n ~ 24) and carry heavy tails:
    a single extreme path can drive a product-moment correlation on its own. Where the two
    statistics disagree, the rank one is the claim about ordering, and the gap between them is the
    influence of the tail -- both belong in the record rather than whichever is more convenient.
    """

    if len(xs) < 3 or len(ys) != len(xs):
        return None, None
    return _pearson(_ranks(xs), _ranks(ys))


def _tail_overlap_p(n: int, k: int, observed: int) -> float | None:
    """P(overlap >= ``observed``) between a fixed k-set and a random k-subset of n, hypergeometric.

    The surrogate's top-k is fixed by the surrogate; the physics plant's bottom-k is what is being
    asked about. Under "the plant orders paths independently of the surrogate", the bottom-k is a
    uniformly random k-subset, so the overlap is hypergeometric and this is its upper tail.
    """

    if n <= 0 or k <= 0 or k > n or observed > k:
        return None
    total = math.comb(n, k)
    return sum(math.comb(k, j) * math.comb(n - k, k - j) for j in range(observed, k + 1)) / total


def _tail_decomposition(xs: list[float], ys: list[float]) -> list[dict]:
    """Is a near-zero whole-sample correlation an absence of signal, or two behaviours cancelling?

    For each k: the rank correlation over the sample with the k paths the SURROGATE rates highest
    removed, and how many of those k land in the plant's own worst k. A surrogate that simply
    carries no information gives a flat curve near zero and a chance-level overlap; one that ranks
    the ordinary paths well and inverts on the ones it likes best gives a rising curve and an
    overlap that does not happen by accident.

    Reported over a range of k because a single k chosen after seeing the data is not a finding.
    """

    n = len(xs)
    surrogate_desc = sorted(range(n), key=lambda i: xs[i], reverse=True)
    physics_asc = sorted(range(n), key=lambda i: ys[i])
    out = []
    for k in TAIL_SIZES:
        if k >= n - 2:
            continue
        top = set(surrogate_desc[:k])
        bottom = set(physics_asc[:k])
        keep = [i for i in range(n) if i not in top]
        rho, _ = _spearman([xs[i] for i in keep], [ys[i] for i in keep])
        overlap = len(top & bottom)
        out.append(
            {
                "k": k,
                "spearman_excluding_surrogate_top_k": rho,
                "n_remaining": len(keep),
                "surrogate_top_k_in_physics_bottom_k": overlap,
                "overlap_p_value": _tail_overlap_p(n, k, overlap),
            }
        )
    return out


def _mechanism_axis(study_id: str, shared: list[int], xs: list[float], ys: list[float]) -> dict:
    """Which weather channel does the two plants' disagreement rank with?

    A fidelity failure that ranks with a physical channel is diagnosable; one that ranks with
    nothing is not. Regenerates the study's realized draw -- sampling, not simulation, so this stays
    cheap -- and correlates each plant's margin, and the rank disagreement between them, against
    the path's mean daily light and mean outdoor temperature.

    Needs the cached ``PlantContext`` (untracked). Absent, this returns the reason rather than
    raising: the correlations above are the check's core and must not depend on a local cache.
    """

    context_path = Path(PLANT_CONTEXT_TEMPLATE.format(study_id=study_id))
    if not context_path.exists():
        return {"available": False, "reason": f"no cached PlantContext at {context_path}"}
    try:
        import pickle

        from greenflux.studies.multistage_value import draw_realized_paths
        from greenflux.studies.params import PlanningStudyParams

        context = pickle.loads(context_path.read_bytes())
        params = PlanningStudyParams.from_mapping(context.params_mapping)
        paths = draw_realized_paths(
            context.days, params, full_draw_size=int(params.n_realized_paths)
        )
    except Exception as exc:  # noqa: BLE001 -- the axis is optional; the reason is the result
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}

    dli = [statistics.mean(paths[i].period_solar_light_sum_mol_m2_day) for i in shared]
    temperature = [statistics.mean(paths[i].period_outdoor_temperature_c) for i in shared]
    disagreement = [a - b for a, b in zip(_ranks(xs), _ranks(ys))]
    out: dict = {
        "available": True,
        "arm": "baseline (control)",
        "mean_dli_range_mol_m2_day": [min(dli), max(dli)],
        "mean_outdoor_temperature_range_c": [min(temperature), max(temperature)],
    }
    for name, channel in (("dli", dli), ("outdoor_temperature", temperature)):
        out[name] = {
            "vs_surrogate_margin": _spearman(channel, xs)[0],
            "vs_physics_margin": _spearman(channel, ys)[0],
            "vs_rank_disagreement": _spearman(channel, disagreement)[0],
        }
    return out


def _affine_value_cell() -> dict | None:
    """The Phase 5 affine-value cell, assembled from its own two artifacts.

    Returns ``None`` when either side is missing (the surrogate rows are per-path checkpoints and
    are not tracked), so a machine without that cache runs the two replication cells unchanged.
    """

    surrogate_files = sorted(glob.glob(AFFINE_VALUE_SURROGATE_ROWS))
    if not surrogate_files or not AFFINE_VALUE_PHYSICS.exists():
        return None
    surrogate = {}
    for path in surrogate_files:
        row = json.loads(Path(path).read_text())["row"]
        surrogate[row["path_index"]] = row
    physics = _rows_by_index(json.loads(AFFINE_VALUE_PHYSICS.read_text()))
    if not physics:
        return None
    return _correlations(
        "affine_value_L2_sigma_0.352",
        surrogate,
        physics,
        note=(
            "Phase 5's affine-value measurement on the offtake_two_layer instance at L=2, "
            "sigma=0.3521728515625. The same instance as offtake_two_layer at a different sigma "
            "and lookback -- a robustness check, not an independent third instance, but it does "
            "rule out sigma and lookback as the discriminator between the transferring cell and "
            "the failing one."
        ),
    )


def _rows_by_index(block: dict) -> dict[int, dict]:
    return {row["path_index"]: row for row in block.get("rows", [])}


def _cell(artifact: dict) -> dict:
    """One replication artifact's cell."""

    return _correlations(
        artifact["study_id"],
        _rows_by_index(artifact["surrogate"]),
        _rows_by_index(artifact["physics"]),
    )


def _correlations(
    study_id: str, surrogate: dict[int, dict], physics: dict[int, dict], *, note: str | None = None
) -> dict:
    """The three correlations, over path indices both plants actually measured, plus what the
    whole-sample correlations cannot say: the shape of any disagreement, and the channel it ranks
    with."""

    shared = sorted(set(surrogate) & set(physics))

    out: dict = {
        "study_id": study_id,
        "n_shared_paths": len(shared),
        "n_surrogate_paths": len(surrogate),
        "n_physics_paths": len(physics),
        "shared_path_indices": shared,
    }
    if note is not None:
        out["note"] = note
    for name, field in (
        ("baseline", "margin_stochastic_mpc"),
        ("adaptive", "margin_adaptive_mpc"),
        ("difference", "difference"),
    ):
        xs = [surrogate[i][field] for i in shared]
        ys = [physics[i][field] for i in shared]
        r, t = _pearson(xs, ys)
        rho, rho_t = _spearman(xs, ys)
        out[name] = {"field": field, "pearson_r": r, "t": t, "spearman_rho": rho, "spearman_t": rho_t}

    # The gate is the CONTROL arm's RANK correlation. Rank, not product-moment: with n ~ 24 and
    # heavy tails a single path can carry a Pearson coefficient by itself, and the question here is
    # strictly about ordering -- does the surrogate know which paths are the good ones?
    baseline_surrogate = [surrogate[i]["margin_stochastic_mpc"] for i in shared]
    baseline_physics = [physics[i]["margin_stochastic_mpc"] for i in shared]
    # both read the CONTROL arm, for the same reason the verdict does: it is the only arm whose
    # cross-plant relation is the surrogate's own fidelity rather than fidelity plus adaptivity
    out["tail_decomposition"] = _tail_decomposition(baseline_surrogate, baseline_physics)
    out["mechanism_axis"] = _mechanism_axis(
        study_id, shared, baseline_surrogate, baseline_physics
    )

    rho = out["baseline"]["spearman_rho"]
    out["baseline_rank_agreement"] = rho
    out["interpretable"] = None if rho is None else rho >= RANK_FIDELITY_FLOOR
    out["rank_fidelity_floor"] = RANK_FIDELITY_FLOOR
    out["verdict_note"] = (
        "the control arm's RANK correlation is the gate. The two-stage arm carries no adaptivity, "
        "so this is the surrogate's own ordering fidelity and nothing else. At or below the floor "
        "the surrogate carries no usable information about which realized paths the plant favours, "
        "so a paired difference measured through it does not transfer to the plant and is not "
        "interpretable as a value claim on it -- regardless of that difference's own significance. "
        "Pearson is reported alongside because the gap between the two is the tail's influence, "
        "which is itself worth seeing; the rank statistic is the one the verdict reads."
    )
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "artifacts",
        nargs="*",
        type=Path,
        default=list(DEFAULT_ARTIFACTS),
        help="replication artifacts carrying per-path rows for both plants",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("outputs/planning/surrogate_path_fidelity.json"),
        help="where to write the JSON record",
    )
    args = parser.parse_args()

    cells = []
    for path in args.artifacts:
        if not path.exists():
            raise SystemExit(f"artifact not found: {path}")
        cells.append(_cell(json.loads(path.read_text())))
    third = _affine_value_cell()
    if third is not None:
        cells.append(third)

    record = {
        "what": "per-path surrogate-vs-physics fidelity, the check surrogate_bias cannot make",
        "studies": {cell["study_id"]: cell for cell in cells},
        "sources": [str(p) for p in args.artifacts],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(record, indent=2, sort_keys=True, allow_nan=False) + "\n")

    for cell in cells:
        print(f"\n{cell['study_id']}  (n={cell['n_shared_paths']} shared paths)")
        def _fmt(value: float | None, spec: str) -> str:
            return "n/a" if value is None else format(value, spec)

        for name in ("baseline", "adaptive", "difference"):
            block = cell[name]
            tag = "  <- control, gates the verdict" if name == "baseline" else ""
            print(
                f"    {name:<11} spearman={_fmt(block['spearman_rho'], '+.3f')}"
                f" (t={_fmt(block['spearman_t'], '+.2f')})"
                f"   pearson={_fmt(block['pearson_r'], '+.3f')}"
                f" (t={_fmt(block['t'], '+.2f')}){tag}"
            )
        tail = cell["tail_decomposition"]
        if tail:
            print("    tail: dropping the surrogate's top k leaves")
            for row in tail:
                rho = row["spearman_excluding_surrogate_top_k"]
                p_value = row["overlap_p_value"]
                print(
                    f"      k={row['k']}  spearman={_fmt(rho, '+.3f')} on {row['n_remaining']}"
                    f"   top-k in the plant's bottom-k: {row['surrogate_top_k_in_physics_bottom_k']}"
                    f"/{row['k']}  (p={_fmt(p_value, '.2e')})"
                )
        axis = cell["mechanism_axis"]
        if axis.get("available"):
            lo, hi = axis["mean_dli_range_mol_m2_day"]
            for name in ("dli", "outdoor_temperature"):
                block = axis[name]
                print(
                    f"    {name:<20} vs surrogate={_fmt(block['vs_surrogate_margin'], '+.3f')}"
                    f"  vs physics={_fmt(block['vs_physics_margin'], '+.3f')}"
                    f"  vs disagreement={_fmt(block['vs_rank_disagreement'], '+.3f')}"
                    + (f"   (DLI {lo:.2f}-{hi:.2f})" if name == "dli" else "")
                )
        else:
            print(f"    mechanism axis unavailable: {axis['reason']}")
        state = cell["interpretable"]
        label = {
            True: "surrogate tracks the plant's ordering -- paired result transfers",
            False: "NO USABLE RANK FIDELITY over the whole sample -- see the tail decomposition "
            "before reading that as an absence of signal",
            None: "undetermined",
        }[state]
        print(f"    -> {label}")
    print(f"\nwritten {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
