# Plan 05-03 Summary — the physics-plant arm

## Result

**Status**: Complete
**Wave**: 2 (concurrent with 05-02)
**Agent**: `data-analytics-engineer`
**Completed**: 2026-08-13

## The physics headline — the arm the value claim rests on

n = 65 (power-sized on Plan 05-01's pilot, at the upper sd bound), all replans optimal, zero
exclusions. Paths 0-1 reused from the pilot's smoke test, verified byte-identical against the
pilot's own tracked artifact before being accepted. Paths 2-64 (63 new) run fresh.

> mean **+1.0491500452330136**, sd `0.5487477`, se `0.0680638` (self-check holds), **t = 15.414**,
> p = `3.19e-23`, 95 % CI **`[+0.9132, +1.1851]`** — **13.45 %** of the baseline season margin.

Against the retired 0.5 % anchor's replacement — the 1.1343 % null bound Plan 05-01 fixed — the
observed effect is **~12×** the resolvable floor. `verdict: beats`, decided against the CI.

**One negative path**: index 21, difference `−0.291`. Reported as informative — a restricted
affine rule can lose on an individual realized season even while winning on average — not a data
defect.

## The caveat both prior agents flagged, checked and reported honestly

Both Plan 05-01's summary and this plan's own instructions warned: *the sd sizing the n = 65 design
was measured on the surrogate plant, not physics.* This plan checked it explicitly, mid-run
(`--record-early-sd-check` at n = 33, a genuine checkpoint, not reconstructed after the fact):

> physics sd = `0.5142`, surrogate pilot sd (n=20) = `0.19188` → **ratio ≈ 2.68×**. Final n = 65
> sd (`0.5487`) confirms it: **≈ 2.86×**.

**The sd transfer assumption was wrong.** The n = 65 `PROCEED` verdict holds anyway, but for a
different reason than the sizing assumed: the physics **effect size** scaled up proportionally too
(mean `1.049` vs the surrogate pilot's `0.528`, ≈2×), so relative precision — which depends on
`sd/mean`, not `sd` alone — stays inside the 20 % target: **15.67 % at the upper sd bound**,
`n_required_at_upper_sd = 41 ≤ 65`. The design was adequate by a coincidence of proportional
scaling, not because the transfer assumption held. Recorded as `early_sd_check.interpretation` in
the artifact rather than left implicit.

## A structural gap in the plan, found and resolved with a verified fix

**Design n = 65 exceeds the study's own `n_realized_paths = 60`.**
`PlanningStudyParams.validate()` enforces `n_physics_paths <= n_realized_paths`. Neither
`05-CONTEXT.md`, `05-03-PLAN.md`'s must-haves ("only `n_physics_paths` and
`temperature_season_sigma_c` differ from the study"), nor `05-01-SUMMARY.md` named this.

Resolved by widening `full_draw_size` to 65 — a **third** parameter that now differs from the
study's shipped configuration, beyond the two the plan named. Verified, not assumed, safe:
`sample_scenarios` is prefix-stable, so paths 0–59 (including the two seeded from the pilot's
60-draw smoke test) are bit-identical at the wider draw — checked directly (`60/60` matching
indices), not inferred from the pilot's smaller-scale check, which never drew past 60. Recorded as
`full_draw_size_caveat` and `prefix_stability_60_vs_65` in the artifact.

**Plan 05-04 must carry this forward**: the physics arm differs from the study's shipped
configuration on **three** parameters, not two — `n_physics_paths`, `temperature_season_sigma_c`,
and now `full_draw_size` / `n_realized_paths`.

## Measured wall-clock vs projection

Two batches at up to 16-way parallelism: batch 1 (15 paths, resumed from the stall) = 2206.43 s;
batch 2 (48 paths) = 11061.09 s. Total new compute **13267.52 s ≈ 3.69 wall hours** — roughly
**2.8×** the corrected projection in `05-01-SUMMARY.md` (~1.3 h at 16 workers).

**Root cause, verified not guessed**: Plan 05-02 was running concurrently on the same 16-core host
for most of batch 2 — confirmed via `ps`/`top` (up to 32 competing processes against 16 cores, load
average ~36–37, each worker throttled to ~52–57 % CPU). Batch 1's own rate was already ~1.9× the
pilot's rate measured with only 2 concurrent workers; batch 2's was ~3.2×. A host-scheduling
artifact of two independently-parallelized Phase 5 arms sharing one machine, not a script defect or
a change in the model's cost.

**Process note for the record**: this agent (and Plan 05-02's) initially paused mid-run, having
launched a background batch and ended its turn expecting to be "woken up" by the batch's
completion — which only notifies the orchestrator, not a subagent. Both were stalled for ~16 hours
before being resumed with an explicit instruction to stay alive across batches rather than assume
external resumption. Recorded here so the pattern is not repeated in Plan 05-04's dispatch.

## Delivered

- `examples/run_affine_value_physics.py` — drives `greenflux.studies.multistage_value`'s paired
  runner with `plant="physics"`, the same row schema and invariants Plan 05-01 built (no private
  re-implementation).
- `outputs/planning/affine_value_physics.json` — tracked, strict JSON (`allow_nan=False`), fully
  provenanced (`study_sha256` independently re-hashed, code hashes, solver/version, `git_commit`).

## Verification

- Independently recomputed by me (the orchestrator) from the raw 65 rows: mean/sd/se bit-identical
  to the artifact's `paired` block.
- `study_sha256` re-verified against the file on disk.
- `mode_divergence_available: false` present with its reason — ROADMAP criterion 2 stays a
  surrogate-only claim, stated rather than silently omitted.
- Row schema (`margin_unit: "margin_closed_loop_112d_cumulative_offtake"`) matches the surrogate
  arm's convention.
- `git diff --quiet -- src/ tests/` → exit 0. Only this plan's two files touched.
- Artifact git-tracked (`git check-ignore` non-zero).

## Issues encountered

None blocking. The 16-hour stall (see Process note above) and the `n_physics_paths >
n_realized_paths` validation conflict were both found and resolved within this plan's execution.
