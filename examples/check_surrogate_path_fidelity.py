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

A negative ``baseline`` correlation means the surrogate and the plant disagree about which weather
realizations are favourable. When that holds, a paired difference measured on the surrogate does
not transfer to the plant, and no amount of additional sampling fixes it -- the two plants are
answering different questions.

Reads the tracked replication artifacts; runs no simulation.
"""

from __future__ import annotations

import argparse
import json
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


def _rows_by_index(block: dict) -> dict[int, dict]:
    return {row["path_index"]: row for row in block.get("rows", [])}


def _cell(artifact: dict) -> dict:
    """The three correlations, over path indices both plants actually measured."""

    surrogate = _rows_by_index(artifact["surrogate"])
    physics = _rows_by_index(artifact["physics"])
    shared = sorted(set(surrogate) & set(physics))

    out: dict = {
        "study_id": artifact["study_id"],
        "n_shared_paths": len(shared),
        "n_surrogate_paths": len(surrogate),
        "n_physics_paths": len(physics),
        "shared_path_indices": shared,
    }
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

    record = {
        "what": "per-path surrogate-vs-physics fidelity, the check surrogate_bias cannot make",
        "studies": {cell["study_id"]: cell for cell in cells},
        "sources": [str(p) for p in args.artifacts],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(record, indent=2, sort_keys=True, allow_nan=False) + "\n")

    for cell in cells:
        print(f"\n{cell['study_id']}  (n={cell['n_shared_paths']} shared paths)")
        for name in ("baseline", "adaptive", "difference"):
            block = cell[name]
            tag = "  <- control, gates the verdict" if name == "baseline" else ""

            def _fmt(value: float | None, spec: str) -> str:
                return "n/a" if value is None else format(value, spec)

            print(
                f"    {name:<11} spearman={_fmt(block['spearman_rho'], '+.3f')}"
                f" (t={_fmt(block['spearman_t'], '+.2f')})"
                f"   pearson={_fmt(block['pearson_r'], '+.3f')}"
                f" (t={_fmt(block['t'], '+.2f')}){tag}"
            )
        state = cell["interpretable"]
        label = {
            True: "surrogate tracks the plant's ordering -- paired result transfers",
            False: "NO USABLE RANK FIDELITY -- paired result does not transfer",
            None: "undetermined",
        }[state]
        print(f"    -> {label}")
    print(f"\nwritten {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
