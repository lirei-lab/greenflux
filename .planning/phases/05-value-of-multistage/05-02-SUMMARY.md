# Plan 05-02 Summary — the surrogate-plant arm

## Result

**Status**: Complete
**Wave**: 2 (concurrent with 05-03)
**Agent**: `data-analytics-engineer`
**Completed**: 2026-08-13

## The primary R6 number, calibrated sigma, `L=2`

n = 30 (resized from 24 per the pilot's per-arm precision check), all 120 `L=2` replans optimal
across all four sigma cells, zero exclusions.

> mean **+0.6050288848**, sd `0.3210799`, se `0.0586209` (self-check holds), **t = 10.32**,
> p = `3.2e-11`, 95 % CI **`[+0.4851, +0.7249]`** — **6.68 %** of the calibrated-sigma baseline
> season margin (`9.055`). Verdict `beats`, decided against the CI.

All four sensitivity sigmas independently reach `beats`: means `0.585 / 0.605 / 0.574 / 0.531` at
`sigma = 0.0 / 0.3521728515625 / 1.0 / 2.0`. Recomputed independently by me from the 30 raw
checkpoint files at the calibrated sigma — **bit-identical** to the artifact.

## Handoff risk 7 settled — and the answer inverts the plan's own framing

**`adaptive(L=2) − adaptive(L=1)`**, paired per path at the calibrated sigma:

> mean **−0.351565**, se `0.046145`, **t = −7.62**, p = `2.1e-8`, 95 % CI `[−0.446, −0.257]`.
> Verdict **`loses`**. Recomputed independently from the raw checkpoints — bit-identical.

**`L=1` significantly outperforms `L=2` in closed loop.** `L=1`-vs-baseline mean `0.957` against
`L=2`-vs-baseline mean `0.605`. Combined with the pilot's earlier single-path signal
(`L=None` negative on the same path where `L=2` was positive), the pattern across all three
lookbacks measured so far is **`L=1 > L=2 > L=None`**, now well-powered (n=30, p=2e-8) rather than
a one-path anecdote.

**05-CONTEXT and 05-02-PLAN both describe `L=2` as "the selected winner" being tested against
`L=1`.** That framing is now empirically wrong for this instance. `L=2` was selected in Phase 4 on
the **open-loop** objective, in-sample; that selection does not transfer to this closed-loop,
cumulative-offtake instance, where `L=1`'s narrower regressor (`n_rule=333` vs `L=2`'s wider one)
is strictly better — cheaper to solve *and* higher-margin. **Plan 05-04 must not inherit the
"L=2 is the winner" framing.** The honest synthesis is: the phase's primary R6 number (measured at
`L=2`, because that was the Phase 4 gate's recommendation) is a real, strongly-significant result,
but a cheaper and better-performing lookback was available and not the one carried forward.

## Sigma-dependence — not material, threshold applied as pre-committed

Largest cross-sigma difference in the paired mean: `0.0738` (sigma `2.0` vs calibrated). Pooled
within-cell SE (pooled-variance estimator across the four independent cells, common n=30):
`0.0939`. **Ratio `0.786 < 2.0`** — the threshold fixed in `05-CONTEXT.md` before this wave ran,
applied verbatim (the threshold text in the artifact matches character-for-character). **No second
physics sigma is required.** Plan 05-04 reads this boolean; it was not re-chosen here.

## The perfect-foresight arm — built as recommended, settles the EVPI question further than expected

Plan 05-01 recommended (but did not build) a closed-loop perfect-foresight arm to give an EVPI
analogue in the closed-loop unit, directly comparable to the R6 gain. This plan built it: each
replan's ensemble collapsed to the one realized remaining path at probability 1, replanned every
week, same shared baseline reused as `RP_closed`.

> mean `WS_closed − RP_closed` = **+0.2531**, 95 % CI `[+0.0152, +0.4910]`, t = 2.18, p = `0.038` —
> barely separated from zero. **`gap_fraction_r6_over_evpi_closed = 2.39`** — the R6 paired gain is
> **~2.4× larger** than the closed-loop perfect-foresight gap.

This is the **one sanctioned ratio** in the artifact between a paired difference and a
value-of-information quantity, because both sides now share the closed-loop unit — unlike the
pilot's open-loop EVPI, which the artifact still refuses to ratio against the closed-loop gain.

**It settles the pilot's open question in the "not meaningful" direction, more strongly than
expected.** Not only was the open-loop EVPI ≈ closed-loop-gain numerical coincidence (`0.5219` vs
`0.5285` in the pilot) not mechanistic — the *correct*, same-unit analogue is **smaller** than the
affine rule's own measured advantage, which is odd on its face: a restricted policy appearing to
outperform perfect information's own closed-loop advantage over the same baseline. Flagged for
05-04's scrutiny, not resolved here.

**One heavy-tailed outlier is the largest driver**: path index 4, perfect-foresight difference
`+3.58` (`z ≈ 5.23`), `solve_status: optimal` on both arms — not a solver artifact. That path's
baseline margin is `3.56` against a typical `8–12`: the two-stage plan was badly caught out by that
season's realized weather, and perfect information recovers most of it. Flagged, not excluded
(the plan's exclusion rule is non-optimal solves, not statistical outliers).

## Measured wall-clock vs projection

**2.83 wall hours** (stage 1, the 4-sigma sweep: 2.59 h; stage 2, `L=1` + perfect-foresight:
0.23 h), **42.9 CPU-path-hours** total, against the plan's ~1 h / ~14 CPU-hour projection.

Two measured causes, both recorded in `provenance`: this host ran the surrogate rate ~1.5–1.6×
slower than Plan 05-01's host even in isolation (`643 s/path` fresh at `sigma=0.0` vs the pilot's
`404 s/path` at the calibrated sigma); and sustained CPU contention from Plan 05-03's concurrent
physics run sharing the same 16 cores (`/proc/loadavg` held ~35–38 throughout, roughly 2.2×
oversubscribed) — corroborating Plan 05-03's own report of the same contention.

## A scope note on the delivered script

`examples/run_affine_value_surrogate.py` imports several underscore-prefixed helpers from
`greenflux.studies.multistage_value` (`_build_row`, `_economics`, `_timed_planner`,
`_rounded_plan`, `_ensembles_agree`, `_statuses`) rather than only the public
`measure_paired_difference`. Reason, documented in the script's own module docstring: the shipped
public API always solves both arms together with no way to **reuse a baseline across sigma cells
and lookbacks**, and has no fourth (perfect-foresight) mode. This is read-only reuse of existing
building blocks, not a duplication of logic, and does not touch `src/` or `tests/` — but it is a
private-API dependency worth naming, since a future refactor of `multistage_value.py`'s internals
could break this script silently.

## Delivered

- `examples/run_affine_value_surrogate.py` (1598 lines).
- `outputs/planning/affine_value_surrogate.json` (820 lines) — tracked, strict JSON
  (`allow_nan=False`), fully provenanced.
- `outputs/planning/_affine_value_surrogate/` — gitignored, resumable checkpoint directory.

## Verification

- Independently recomputed by me from the raw checkpoint files (not the artifact's own numbers):
  the calibrated-`L=2` headline and the `L2 − L1` lookback comparison both **bit-identical** to
  the artifact.
- All 120 `L=2` rows + 30 `L=1` rows + 30 perfect-foresight rows: zero non-optimal replans.
- Baseline margins spot-checked byte-identical across `L=2`/`L=1`/perfect-foresight at path indices
  0, 5, 15, 25, 29 — confirms `baseline_shared_across_lookbacks`.
- `study_sha256` re-verified against the file on disk.
- Sigma-dependence threshold text matches `05-CONTEXT.md` verbatim.
- `git diff --quiet -- src/ tests/` → exit 0. Only this plan's two files touched.
- Artifact git-tracked (`git check-ignore` non-zero).

## Issues encountered

None blocking. The `minimum_detectable_effect` field required by the plan's artifact check was
initially only carried forward as the pilot's retired-anchor reference; fixed by adding a per-cell
MDE computed at each cell's own n=30 (both point and CI-bound sd) alongside the pilot's block under
`null_discipline.pilot_mde_reference`, so a null in this artifact is readable against either. The
16-hour dispatch stall (documented in `05-03-SUMMARY.md`'s Process note) applied to this plan too.
