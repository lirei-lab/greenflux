# Phase 8: Re-run the off-take studies — Context

> **Revised 2026-08-14 after the plan critique returned REWORK (both agents).** The first draft had
> a mechanically-verified critical gap — `studies/offtake_two_layer/` and `studies/offtake_two_layer_agc/`
> were entirely untracked by git (`git ls-files` returned nothing for either), so every plan's
> "study.json is read-only" guarantee was checked with `git diff --quiet` against a file with no
> tracked baseline — the check passed unconditionally regardless of what happened on disk. Fixed
> before anything else: `.gitignore` now grants both files a real tracked baseline (commit
> `14dc31f`), the same granular pattern `outputs/planning/` already uses. Nine further findings
> applied below, in "Critique findings applied".

## Phase Goal

Rebuild `studies/offtake_two_layer` and `studies/offtake_two_layer_agc` on the affine planner
(`adaptive_mpc`, `affine_lookback_regimes=1`) instead of the two-stage `stochastic_mpc`, and report
what the two-stage approximation was costing — on the studies themselves, not on Phase 5's separate
controlled instance. This is R10, and `PROJECT.md` names it the Core Value: the two off-take
studies and the external manuscript they replicate share the two-stage approximation, and neither
declares it. This phase is what lets the repository say something the manuscript cannot.

## Requirements Covered

- **R10** *(reinstated 2026-08-13)*: re-run both off-take studies on the multistage planner and
  report what the two-stage approximation was costing.

`.planning/REQUIREMENTS.md` does not exist at this milestone; requirement text comes from
`.planning/PROJECT.md` and `.planning/ROADMAP.md`.

## What Already Exists

| Asset | Path | State |
|---|---|---|
| The paired runner | `src/greenflux/studies/multistage_value.py` | Built and mutation-verified in Phase 5. Seven invariants: single shared draw (no sampler fork), `use_weather_process=True` enforced, one row schema across plants, typed margins with cross-unit refusal, sample-sd SE with a `<1e-12` self-check, solve-status exclusion of non-optimal replans, degenerate-sample labelling. Not `offtake_two_layer`-hardcoded except one docstring reference — built generically against a `params_mapping` override, not a fixed instance. |
| The harness | `analysis/receding_horizon.py`, `studies/{planning_common,runners,mpc_physics_sweep}.py` | `adaptive_mpc` in `MODES`; `make_mode_plan_remaining`; `run_physics_sweep(return_per_path=True)`; `ReplanDiagnostics.solve_status`. All built and tested across Phases 4-5. |
| `studies/offtake_two_layer/` | `study.json`, `README.md`, `results/` | `study.json`/`README.md` now **tracked** (commit `14dc31f`, this phase); `results/` stays gitignored ("not yet fully verified"). 112-day horizon, `n_scenarios=20`, `n_realized_paths=60`, `n_physics_paths=24`, seed 7, nine deliveries every 7 days from day 56, `quantity_kg_m2=0.045` each, `temperature_season_sigma_c=2.0`. |
| `studies/offtake_two_layer_agc/` | `study.json`, `README.md`, `results/` | Same tracked/ignored split. **A genuinely different instance**, not a variant: 120-day horizon (not 112), `forcing_source="agc:Reference"` (a different weather dataset), first delivery day 60 (not 56), `quantity_kg_m2=0.0732` (not 0.045), `temperature_season_sigma_c=2.0` (same as the base study). Same `n_scenarios/n_realized_paths/n_physics_paths/seed`. |
| Phase 5's evidence | `outputs/planning/affine_rule_closed_loop_value.json`, `docs/affine_decision_rule_value.md` | `AFFINE_VALUE_MEASURED` on both plants; `L=1` beats the gate's `L=2` in closed loop (p=2.1e-8) on `offtake_two_layer`'s own instance, but at a **reduced, power-sized n** (30 surrogate, 65 physics), not the study's own native n (60/24). |

## Key Design Decisions

**Reuse `multistage_value.py`; do not fork the study definitions (user decision, 2026-08-14).**
Investigated before asking: `greenflux study run` (the CLI) takes only `study.json`,
`--projects-root`, `--data-root`, `--run-id` — no parameter-override mechanism.
`run_study(study: StudyDefinition, ...)` reads only from the file `StudyDefinition.from_mapping`
was built from. The only way to run a study with `affine_rule=True` through the CLI unmodified
would be to bake those fields into `study.json` (breaking "both existing off-take studies must
remain runnable" — a plain `stochastic_mpc` run against the file would no longer reproduce today's
baseline) or to create duplicate sibling study files (contracts, forcing, everything, forked —
exactly what `PROJECT.md`'s "Must reuse, not fork" constraint forbids, and a drift hazard if the
base study is ever edited). Phase 5 already built and tested the third option: override
`PlanningStudyParams` at the Python level via `cell_params_mapping`, bypassing the CLI/
`StudyDefinition` layer entirely. **The original `study.json` files are read but never written.**

**`affine_lookback_regimes=1`, not the Phase 4 gate's `L=2`.** Phase 5 measured `L=1` significantly
beating `L=2` in closed loop (`adaptive(L=2) − adaptive(L=1)`: mean `−0.352`, t=−7.62, p=2.1e-8).
`L=2` was selected in Phase 4 in-sample on the open-loop objective and that selection did not
transfer. This phase does not repeat that mistake — `L=1` is the default, and this phase does not
re-litigate the lookback choice (that question is answered; re-running the `L=2`-vs-`L=1` sweep
here would duplicate Phase 5's work for no new information).

**`use_weather_process=True` on both arms**, matching Phase 4's closed-loop configuration and
Phase 5's design — R6 was measured at one sampler setting, and R10 stays comparable to it only if
it is measured the same way.

**Run at each study's own native scale by default; the pilot may recommend otherwise.** R10 asks
what the two-stage approximation costs *on these studies* — the natural reading is running them at
their own configured `n_realized_paths=60` / `n_physics_paths=24`, not re-deriving a fresh
power-optimized `n` the way Phase 5 did for its own controlled instance. But Phase 5's effect size
and variance were measured on `offtake_two_layer` specifically; `offtake_two_layer_agc` has a
different horizon, forcing, and contract structure, and nothing guarantees its effect size or
variance transfer. Plan 08-01's pilot reuses Phase 5's `PROCEED / RESIZE / UNDERPOWERED /
BUDGET_EXCEEDED` sizing discipline (relative precision at the upper sd bound, not a point estimate)
on **both** instances before Wave 2 commits to native-scale runs.

**The compute basis is a projection, not a measurement, and should not be trusted past Wave 1.**
Phase 5's own compute estimate was wrong twice — by ~30× in the first draft (the closed loop runs
`horizon_days // regime_length_days` replans per path per mode, not a constant-rate assumption) and
by 5.9× in the second (mixing a serial-CPU estimate with a parallel-wall one). Extrapolating from
Phase 5's `offtake_two_layer` rates to `offtake_two_layer_agc` is exactly the kind of cross-instance
transfer that has already been wrong twice this project (Phase 4's rates did not transfer to Phase
5's host, in either direction). Rough projection, stated as unreliable:

| quantity | source | value |
|---|---|---|
| surrogate paired path at `L=1` (`offtake_two_layer`, calibrated sigma) | Plan 05-02, measured | 327.3 s |
| physics paired path at `L=2` (`offtake_two_layer`) | Plan 05-03, measured | 1149.8 CPU-path-s |
| physics paired path at `L=1` | — | not measured; `L=1` is cheaper than `L=2` on the surrogate (327 s vs 395 s, ~83%), so a naive guess is ~950-1000 CPU-path-s, **unverified** |
| `offtake_two_layer` native run (60 surrogate + 24 physics) | projected from the above | ~5.5 + ~6.5 ≈ **12 CPU-path-h**, unverified |
| `offtake_two_layer_agc` native run | unknown — 120-day horizon, different forcing | **not projected; Plan 08-01 must measure it directly, not extrapolate** |

Plan 08-01's pilot measures actual rates on **both** instances before Wave 2 is sized.

## What This Phase Does Not Do

- Does not re-litigate the `L=1`-vs-`L=2` lookback question — Phase 5 answered it.
- Does not modify `study.json` for either study, or the incumbent `stochastic_mpc` baseline path —
  both stay exactly as they are today, runnable via the plain CLI unchanged.
- Does not modify `analysis/scenarios.py`, `analysis/weather_process.py`,
  `analysis/stochastic_planning.py`'s two-stage path, or any Phase 4/5 harness invariant
  (`use_weather_process` enforcement, sample-sd SE, solve-status exclusion) — those are frozen and
  reused, not re-derived.
- Does not build a new statistical framework. `multistage_value.py`'s paired-difference machinery
  (mean/sd/se/t/p/CI, the relative-precision sizing rule) is reused as-is; Wave 1 verifies it works
  against both instances, and extends it only if something concretely breaks.
- Does not compute a fresh EVPI/VSS headroom or a perfect-foresight arm — those were Phase 5's
  instruments for interpreting a possible null on its own controlled instance. R10's studies are
  measured to have a large, well-powered effect already (Phase 5); if either study's own measurement
  comes back as a null, Plan 08-01's pilot is the place that finding is reported, not invented ad hoc
  downstream.
- Does not touch `docs/affine_decision_rule_value.md` (Phase 5's public account) or
  `outputs/planning/affine_rule_closed_loop_value.json` (Phase 5's synthesis artifact) — those stay
  as the record of the controlled measurement; this phase's own findings go into the studies' own
  READMEs and `PROJECT.md`'s R10 entry.

## Plan Structure

- **08-01 (Wave 1)**: Verify/generalize the runner against both real instances at native scale;
  smoke test with an explicit AGC banked-state correctness check; a bounded `L=1`-vs-`L=2` sanity
  check at each study's own shipped sigma; the pilot, measuring rates on **both** studies and
  sizing each independently, with a numeric floor on the physics sample.
- **08-02 (Wave 2, depends on 08-01)**: Run `offtake_two_layer` — the paired `adaptive_mpc`
  (`L=1`) vs `stochastic_mpc` measurement, at the n the pilot names, reporting its own paired
  baseline margin explicitly.
- **08-03 (Wave 2, concurrent with 08-02, depends on 08-01)**: The same, for
  `offtake_two_layer_agc`. Disjoint output files from 08-02.
- **08-04 (Wave 3, depends on 08-02 and 08-03)**: Update both studies' own `README.md` with the
  finding, disclosing the sampler and SE-convention differences from the existing table, and
  connecting the finding back to what the manuscript itself claims.

Three waves, mirroring Phase 5's structure exactly, because the underlying problem shape is the
same (pilot-then-measure, two concurrent instances, then synthesis) and that structure caught real
problems there.

**Correction (critique-driven): 08-04 does NOT touch `.planning/`.** The first draft of this
document claimed 08-04 "updates `PROJECT.md` to move R10 from Active to Answered" while every
plan's own `files_forbidden` blocks `.planning/` — a direct, mechanically-verified contradiction
the critique found. Fixed by removing the claim, not by granting the access: **the orchestrator**
updates `PROJECT.md`, `ROADMAP.md`, and `STATE.md` after Wave 3 completes, exactly as it did at the
close of every prior phase in this project (Phases 1-5 never had an executing agent touch
`.planning/` either). No plan is authorized to close R10 in the document that names it; that
remains a build-time step, not a planned one.

## Critique findings applied (2026-08-14)

Both the pre-mortem and the assumption hunt returned REWORK — the sixth cycle in a row that has
found real, structural problems in this project's own plans. Beyond the tracked-baseline fix
above:

**The `stochastic_mpc` baseline Plans 08-02/08-03 measure is NOT the same quantity as the studies'
existing `stochastic` column.** `multistage_value.py` hard-enforces `use_weather_process=True`;
both studies' `study.json` files have the key absent, defaulting to `False`. The existing README
tables' `stochastic` figures were produced by the native `run_stochastic_mpc_study`/
`monte_carlo_modes` pipeline at `use_weather_process=False`. A reader who tries to reconcile the
new `paired vom` column against the printed `adaptive_mpc` and existing `stochastic` rows by
subtraction will get a different number than what is printed, because the paired comparison's own
baseline was never the one shown in the table. Plans 08-02/08-03 now report their own paired
baseline margin explicitly (not only the difference); Plan 08-04 discloses the distinction in
prose rather than presenting the two `stochastic_mpc` figures as interchangeable.

**The existing `paired vos` and the new `paired vom` use different standard-error conventions.**
The native pipeline's `_paired_standard_error` (`receding_horizon.py`) and `_se`
(`mpc_physics_sweep.py`) both use the *population* sd; `multistage_value.py` deliberately uses the
*sample* sd (05-CONTEXT.md's own named, still-live discrepancy in this codebase). The numeric gap
is small (~1-2% at native n) but the two `±`/`σ` figures in one table are not computed the same
way. Plan 08-04 discloses this once, matching the README's own habit of stating real limitations
plainly rather than letting a reader assume two adjacent numbers were produced identically.

**`L=1` was only ever measured against `L=2` at Phase 5's *calibrated* sigma (0.3521728515625),
never at either study's own *shipped* sigma (2.0), and never on the AGC instance at all.** Both
studies ship `temperature_season_sigma_c=2.0`. Given this project has already found cross-instance
transfer assumptions wrong twice (Phase 4's rates to Phase 5's host; the surrogate-to-physics sd
transfer within Phase 5 itself), carrying `L=1` across both an instance boundary and a sigma
boundary unexamined is the same class of risk. Plan 08-01 now runs a small, bounded `L=1`-vs-`L=2`
check (not a full sweep) at each study's own sigma before Wave 2 commits the full budget to `L=1`.

**The macro/surrogate step-week closure has a documented history of exactly the failure mode a
"solves to optimal" smoke test would miss.** `offtake_two_layer_agc/README.md`'s own "Configuration
history" records a prior incident where banked state leaked across modes and produced surrogate
margins of −289 — silently wrong, not infeasible, so a naive smoke test would not have caught it.
Phase 5's `make_macro_step_week` extraction has only ever run against `offtake_two_layer`, never
AGC. Plan 08-01's Task 1 now includes an explicit banked-state correctness check for AGC
specifically, not only a "does it solve" check.

**The Wave-2 stall Phase 5 hit twice (05-02 and 05-03, ~16 hours each) is not automatically
inherited by 08-02/08-03 just because 08-01 read about it.** The two plans that actually reproduce
the exact stall-prone shape — same agent, same wave, concurrent, hours-long background compute —
did not have the lesson in their own context. Both now read the Phase 5 Wave-2 summaries directly
and carry an explicit "do not end your turn assuming external resumption" instruction.

**The physics pilot sample size was left as vague as "a smaller sample."** Phase 5 already showed
n=2-3 gives no usable information (it needed a mid-run check at n=33 before trusting its own
physics-sd read). Plan 08-01 now pins a floor: at least 8-10 physics paths per study before
computing the sd confidence interval and the sizing verdict.

**Nothing connected the measured finding back to what `PROJECT.md`'s Core Value is actually about
— the manuscript's own undeclared approximation, not just an internal comparison.** Plan 08-04 now
requires reading the "Where this came from" section of both READMEs and stating explicitly what
the measured finding implies about the manuscript's own claims — or, if the manuscript's numbers
are not quantitatively comparable to this study's units, stating that plainly as the reason a
direct comparison is not drawn.

**A null or negative result on either physics cell is chemically as valid an R10 answer as a large
positive one, and nothing said so at the phase level.** `value_of_feedback` is already negative on
one physics cell in the existing `offtake_two_layer` data — a null adaptive_mpc result there would
not be a surprise. Plan 08-04's synthesis paragraph now states explicitly that "the approximation
cost X" and "was not distinguishable from zero at this resolution" are equally complete answers.

**The Wave-2 `.gitignore` collision Phase 5 hit (both `08-02` and `08-03` append a negation line
to the same file) recurs here identically.** The orchestrator pre-adds both
`outputs/planning/offtake_two_layer{,_agc}_replication.json` negations to `.gitignore` before Wave
2 dispatch, exactly as it did for Phase 5's `05-02`/`05-03` — documented here so it is not silently
relied on as institutional memory alone.
