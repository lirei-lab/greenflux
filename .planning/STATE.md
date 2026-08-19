# Project State

## Current Position
- **Phase**: Milestone 1 (Phases 1-5) **complete, review passed**. Milestone 3 / Phase 8 (R10)
  **executed, closed, AND reviewed — 2026-08-15**. Every phase in this project has now gone
  through both execution and review. Nothing Active, nothing unreviewed, nothing unpublished.
- **Status**: All 5 phases of Milestone 1 executed AND reviewed (Phase 5's review passed
  2026-08-15 — 1 cycle, 0 blockers, 3 low-severity fixes; see
  `.planning/phases/05-value-of-multistage/05-REVIEW.md`). Phase 8 (R10, the project's Core Value)
  is complete AND reviewed (same three-reviewer panel, 1 cycle, 0 blockers, 5 low-severity fixes —
  a cache-validation gap two reviewers found independently, an under-disclosed mode-divergence
  caveat, a latent status-flag bug, a schema-drift bug, dead imports; see
  `.planning/phases/08-offtake-replication-rebuild/08-REVIEW.md`): both off-take studies rebuilt on
  `adaptive_mpc(L=1)` and measured against their own `stochastic_mpc` two-stage baseline, at native
  n, on both plants. `offtake_two_layer` beats on both plants; `offtake_two_layer_agc` beats on
  surrogate and returns an honest, unresolved null on physics. Findings are written into both
  studies' own `README.md` and into `PROJECT.md`'s Answered section.
- **Last Activity**: Phase 8 review passed, 1 cycle (2026-08-15)

## Phase 5 complete — Milestone 1 closed (2026-08-13)

**All 4 plans executed across 3 waves** (Wave 2's two plans ran concurrently). See
`.planning/phases/05-value-of-multistage/05-04-SUMMARY.md` for the full synthesis.

**R6 verdict: `AFFINE_VALUE_MEASURED`.** Both plants, both strongly significant, same direction:

| Plant | n | mean | se | t | p | 95 % CI | % of baseline |
|---|---|---|---|---|---|---|---|
| Surrogate | 30 | +0.6050 | 0.0586 | 10.32 | 3.2e-11 | [+0.4851, +0.7249] | 6.68 % |
| Physics | 65 | +1.0492 | 0.0681 | 15.41 | 3.19e-23 | [+0.9132, +1.1851] | 13.45 % |

Both clear the 1.1343 % retired-anchor null bound by 5.9× and 11.9× respectively. Artifacts:
`outputs/planning/affine_rule_closed_loop_value.json` (the synthesis) and
`docs/affine_decision_rule_value.md` (the public account).

**Handoff risk 7 inverted the plan's own framing.** `L=2` is Phase 5's headline lookback because
Phase 4's gate selected it in-sample on the open-loop objective — but Plan 05-02 measured `L=1`
significantly beating `L=2` in closed loop (mean `−0.352`, t = `−7.62`, p = `2.1e-8`). A future
R10 rebuild should use `L=1`, not `L=2`.

**Sigma-dependence not material** (`0.786 < 2.0`, the threshold `05-CONTEXT.md` fixed before this
wave ran) — the conditional second physics sigma was correctly declined.

**A genuine puzzle, investigated and resolved, not just flagged.** The closed-loop
perfect-foresight arm gave `WS_closed − RP_closed = +0.2531`, smaller than the R6 gain itself
(`gap_fraction_r6_over_evpi_closed = 2.39`) — odd on its face. Plan 05-04 traced it: on 29 of 30
paths `adaptive_mpc` strictly beats `ws_closed` on the identical realized weather, which would be
impossible for a genuine clairvoyant optimum. Resolution: `ws_closed` is a receding-horizon
re-solve of the same recourse LP (daily replan, only day-1 committed), not a single-shot optimum —
a lossy heuristic proxy for the information ceiling, not the ceiling itself. Its edge concentrates
in one heavy-tailed outlier path, consistent with Phase 3's forecast-spread-narrows-with-lead
finding.

**Milestone 1 is closed.** `PROJECT.md`'s Core Value (R10, the off-take replication rebuild) is
**not delivered** — cut with Phase 8 on 2026-08-06 — and remains deliverable on the affine planner
with no SDDP, using the corrected lookback. What Milestone 1 does deliver: convexity refuted
(Phases 1-2, SDDP ruled out on that basis, not on gap size), the stagewise weather process
(Phase 3), affine decision rules behind a flag (Phase 4), and now a measured, well-powered,
positive effect on both plants (Phase 5) — the *measurement* that would justify R10, not R10 itself.

**Process note carried forward**: two Wave-2 subagents (05-02, 05-03) each launched a background
compute batch and ended their turn assuming external resumption when it finished — which only
notifies the orchestrator, not a subagent. Both stalled ~16 hours before being manually resumed
with an explicit stay-alive instruction. Worth encoding into future long-running dispatch prompts
directly rather than relying on each agent to discover the pattern independently.

## Phase 5 Wave 1 result (2026-08-12)

**Plan 05-01 complete.** See `.planning/phases/05-value-of-multistage/05-01-SUMMARY.md`.

**The headline measurement**, surrogate `L=2`, n=20, on the study's own 112-day configuration with
its nine contracts, `use_weather_process=True`, calibrated sigma:

> mean **+0.5284840048964294**, sd `0.19188`, se `0.04291`, **t = 12.317**, p = `1.67e-10`,
> 95 % CI `[+0.4387, +0.6183]` — **6.06 % of the 8.717 baseline season margin**. 20/20 rows
> optimal in both arms, zero exclusions.

**Handoff risk 6 is refuted on this instance.** Phase 4 told Phase 5 to expect a near-null and to
"power the design accordingly rather than assuming the effect is there to be found". That rested on
per-path differences of ±0.006-0.017 measured on a **substituted** 28-day instance with one terminal
obligation. On the study's own configuration every `L=2` and `L=1` path is positive, +0.217 to
+1.067, 2-12 % of season margin, **on both plants**. The substitution appears to have removed most
of the effect along with the intertemporal shaping its own artifact warned about. Waves 2-3 are
sized for a measurement, not a bounded null.

Corroborating: `L=None` goes **negative** (−0.072) on the same path where `L=2` gives +0.306 —
independently consistent with Phase 4's out-of-sample `loses` verdict for the unrestricted rule.

**The verdict was re-anchored mid-wave (user decision).** The pilot first returned `UNDERPOWERED`
against a `MATERIALITY_FRACTION = 0.005` anchor the executing agent had to invent because no plan
specifies one — correct against its rule, and misleading as an instruction at t=12.3. Re-anchored to
R6's own criterion (relative precision at the upper sd bound, threshold declared before
recomputation and audited across alternatives). **The retired anchor survives as a recorded limit:
any Phase 5 null must be stated against 1.1 % of baseline margin, not 0.5 %.**

**Per-arm sizing — the headline conceals it.** Physics n=65 reaches 13.14 % relative precision;
surrogate n=24 reaches only 22.39 % and needs **n = 30**. Plan 05-02 updated. Read
`verdict_detail.per_design_n`, not `verdict`.

**Headroom** (open-loop unit, calibrated sigma): `RP −13.802`, `EEV −14.257`, `WS −13.280`,
**VSS 0.4548** (3.295 % of |RP|), **EVPI 0.5219** (3.782 % of |RP|). The closed-loop gain (0.5285)
nearly equals the open-loop EVPI (0.5219); the artifact records this as an open question and
**refuses to compute the ratio**. The evidence says it is not meaningful — EVPI is nearly invariant
to the season sigma (3.790 % → 3.735 %) and moves 3.2× on whether `yield_response` is threaded into
the LP. The correct instrument is a **closed-loop perfect-foresight arm**, recommended to 05-02
(~0.63 CPU-path h surrogate measured, ~4.84 h physics apportioned).

**Compute, measured on this host** — two corrections to 05-CONTEXT: the physics estimate was wrong
by 5.9× (it mixed a serial-CPU surrogate figure with a parallel-wall physics one), and Phase 4's
per-path rates do not transfer across hosts in either direction (`L=None` whole path 2341 s here vs
3319 s there, while week-0 is 27 % *slower*). Revised total **≈36 CPU-path h ≈ 2.3 wall hours at
16 workers**.

**Also delivered**: `studies/multistage_value.py` (seven mutation-verified invariants); 43 tests
including the macro-plant digest `_mpc_monte_carlo` never had — it had **zero coverage**, and the
`week == 0 → banked.reset()` guard whose removal starves every mode after the first was protected by
nothing; three additive harness changes proven bit-for-bit; and the gate repaired (`study_sha256`
pinned with a tamper-demonstrated blocker, `allow_nan=False` so the handoff artifact is valid JSON,
regenerated clean with all seven code hashes matching).

## Status

Phase 4 complete — 4/4 plans executed, review passed after 3 cycles. 11 blockers and 27 warnings
found and resolved; see `.planning/phases/04-affine-decision-rules/04-REVIEW.md`.

The gate (`outputs/planning/affine_parity_gate.json`) is PASS. Scope of each arm, stated precisely
because the original summary conflated them:

- **On the real 112-day instance** (`n_scenarios=20`, seed 7): two-stage reproduces the pre-Phase-4
  reference bit-for-bit (`-22.820502837750922`, delta `0.0` on all 112 regimes), affine-on-zero
  equals off, the affine problem is a genuine LP (`is_dcp`, piecewise-linear objective, 0 of 28
  non-affine constraints), and the out-of-sample arm selects `affine_lookback_regimes = 2`.
- **On a substituted 28-day instance** (`cdd 140` vs the study's `300`, one obligation replacing
  nine) run against a **linear surrogate plant** (`n_physics_paths = 0`):
  `adaptive_vs_stochastic_mpc_differ` is true — a **structural existence** claim, not a measurement.

**The headline correction.** As executed, the affine rule was unidentifiable against a 20-scenario
tree — rank saturates at `n_scenarios − 1` by regime 15 of 112 — so it captured 99.74 % of the
wait-and-see bound, and the reported `+1.673` was an in-sample relaxation gap that is non-negative
by construction. Out of sample the unrestricted rule **loses** to the two-stage plan. Restricted to
a 2-regime lookback it wins by `+1.388` (95 % CI `[+1.200, +1.577]`, t = 16.18, n = 12). Rank
saturation turned out to be sufficient for collapse but not necessary, so the gate selects on the
**overfit gap** instead.

## Last Activity

Phase 4 review passed (2026-08-11), 3 cycles.

## Phase 4 Plan

- Plan 04-01 (Wave 1): Affine decision-rule LP formulation behind `affine_rule` (defaults off),
  causal mask, `scenario_disturbances` contract, bit-for-bit off-path tests, and the recorded
  pre-Phase-4 two-stage reference (Task 0).
- Plan 04-02 (Wave 2): Conditioned-ensemble wiring (carried `WeatherProcessState`, resolve
  `_forecast_center` double-count and `path=None`) behind `use_weather_process`.
- Plan 04-03 (Wave 3): `adaptive_mpc` closed-loop mode in `receding_horizon.MODES`, scored by the
  harness on the same paths/seeds, with mode divergence and determinism.
- Plan 04-04 (Wave 4): Parity/determinism gate — two-stage bit-for-bit vs the pre-edit reference,
  affine stays LP, controlled decomposition arms, hard `adaptive_vs_stochastic_mpc_differ` gate.

## Phase 3 Results

- Plan 03-01 (Wave 1): Forward-samplable weather process — complete; 37 coordinator-verified tests and 8 subtests passed, incumbent sampler unchanged.
- Plan 03-02 (Wave 2): Weather-process calibration and spread attribution — complete; artifact `CALIBRATED`, deterministic SHA-256 `4a9996b6e8f6f72c681d510b0dd6e3aa680d07fb700a3b55e6f107d60510fe04`.

## Progress
```
[####################] 100% — 17/17 plans complete (live scope: Phases 1-5). Milestone 1 closed.
```

## What was settled, and how

Two gates, two refutations, both reproducible from one command each and both recorded as
git-tracked artifacts.

**Phase 1 — R1 refuted.** The cost-to-go is not convex in the state under the incumbent transition.
`gain_t = f_{t+1}(L_t + l_t) − f_t(L_t)` is a *difference of concave functions*: concave in the
stage control by inheritance — the half that structurally cannot fail — but carrying a convex
`−f_t(L_t)` term in the state, so the Hessian determinant is `−f''(L)·f''(L+l) < 0` for any strictly
concave response. Measured joint violation 8.94e-03 against gains of 1.9e-02, worst on the
anti-diagonal, so two axis-aligned checks would have missed it.
Evidence: `outputs/planning/convexity_gate.json`.

**Phase 2 — R11 refuted.** Dropping cumulative light from the state makes joint concavity
structural (`B_{t+1} = B_t + g_t(l_t)` is affine in the state). But on the measured plant the
per-day response `g_t` is itself non-concave on **19 of 112 days**, worst relative slope increase
35.27 against a 9.20e-06 tolerance, while the cumulative control computed from the identical runs is
clean at 0 of 112. Structural convexity buys nothing when the control-side response is not concave.
Evidence: `outputs/planning/reformulation_gate.json`.

**The unexpected result, still live.** On three matched-total-light profiles the per-day form is the
**better predictor by 16×** — mean relative error 0.018 against the cumulative form's 0.298, which
misses the front- and back-loaded arms by 40-49 % because it returns one prediction for all three by
construction. The per-day form was refused on *LP-representability*, not accuracy. Adopting it as a
production surrogate independent of SDDP is a separate open option for Phases 4 and 5.

## The re-scope (user decision, applied 2026-08-06)

Phases 6 (SDDP), 7 (exact validation reference) and 8 (re-run the off-take studies) are **CUT** —
marked with their evidence in `ROADMAP.md`, not deleted, per this repo's own convention. Milestone 2
is cut; Milestone 1 (Phases 1-5) is now the whole project. R7-R10 moved to a Cut section in
`PROJECT.md`; R1 and R11 moved to Answered.

**What the cut costs, stated plainly.** R10 — rebuilding the off-take replication on a formulation
that does not share the manuscript's undeclared two-stage approximation — is what `PROJECT.md` calls
the **Core Value**, and it goes with Phase 8. Affine decision rules *are* a restricted multistage
formulation, so R10 stays deliverable on the affine planner with no SDDP. That is recorded in the
Phase 8 cut note.

## What the project now delivers

Phases 3-5, unchanged by the re-scope: a stagewise weather process whose spread widens with lead
time (R2, R3), affine decision rules behind an option defaulting off (R4, R5), and the first
measured value of going multistage as a paired difference against `stochastic_mpc` with a standard
error (R6). Plus the two gate artifacts, which are the defensible account of why the harder method
was not justified.

**Carry into Phase 5**: if the per-day surrogate is adopted in any arm, Phase 5 must score a third
arm (`stochastic_mpc` on the per-day form), or the paired difference confounds
*multistage-vs-two-stage* with *daily-vs-cumulative surrogate* and R6 becomes uninterpretable.

## Instruments built (all committed, baseline untouched)
- `stage_gain`, `stage_gain_segments`, `stage_gain_concavity_violation` (f257e22);
  `stage_gain_state_curvature`, `stage_gain_joint_violation` (adcf94b)
- `analysis/cost_to_go.py` — value-function probe with convexity verdict (58ffb9f)
- `examples/run_convexity_gate.py` + tracked artifact (832ad33)
- `examples/measure_yield_trajectories.py` + `outputs/planning/yield_trajectories.json` (6e68d33) —
  the plant's measured response persisted for the first time, removing Phase 1's largest limit
- `DailyYieldCurve` / `DailyYieldResponse` behind a shared `_ConcaveSamples` core (bfff765)
- `examples/run_reformulation_gate.py` + tracked artifact (4f26c76)

`stochastic_planning.py` is byte-identical throughout both phases — the two-stage baseline remains
the measuring stick `PROJECT.md` requires.

## Process notes worth keeping
- Both phases' plan critiques returned REWORK and both were right. Phase 1's added the joint
  curvature check without which the phase would have shipped `CONVEX` on the axis that cannot fail.
  Phase 2's refuted the draft's premise by computation and replaced two broken metrics — one that
  measured an artefact, one that condemned its own control.
- Standing rule adopted from that: **every verdict-deciding diagnostic carries a control arm**, and
  a metric that fails its own control makes the verdict `BLOCKED`, not a finding.

## Phase 3 — planned (2026-08-06)

**Phase 3: Stagewise weather process**, 2 plans across 2 waves. R2, and R3 re-scoped.

**Two scope decisions taken before decomposition:**
- **R3 lost half its question with SDDP.** The belief-state-vs-Markov-regimes choice served an SDDP
  state vector; affine rules are affine in observed disturbances and carry no belief. Cut. What
  survives is the component separation and the spread measurement.
- **The 4.7 % target is an external assumption.** The dataset holds **113 days** — one partial
  season — and the figure appears nowhere in the repo outside one ROADMAP line. Calibrate to it,
  record it as unverifiable here.

**The plan critique returned REWORK again, and the calibration I specified was infeasible.** I
verified both decisive findings myself:
- The **total** ensemble HDD CV at `season_sigma = 0` is **0.0495**, already above the 0.047 target.
  The objective is monotone, so no root exists and the bisection would have blocked on iteration 1 —
  the phase would have shipped nothing.
- The cause was my category error: **interannual dispersion is between-season variation — the season
  factor itself.** Calibrating the total (which also contains within-season AR(1) noise) against it
  conflates two quantities. Under the correct reading, `sigma ≈ 0.35` gives a season-only CV of
  `0.0472`. The stagewise floor exceeding the target becomes a **finding**: this model's day-to-day
  noise alone exceeds a decade of claimed interannual dispersion.
- **"The season share is the ceiling on what feedback can buy" is wrong.** The LP's temperature,
  light and CO2 levers are all first-stage, so an affine rule adds adaptivity that does not exist
  today, with value even against an unpredictable disturbance. Renamed; a verification command now
  fails if "ceiling" appears.
- Three verified defects in the process spec: a `ZeroDivisionError` on the `season_only` ablation;
  `_initial_deviation_sigma` mis-stating the incumbent by a factor of 2.02; and AR(1)
  over-confidence of **2.29× at n=40**, which I had called "mild" — fixed with a one-line `n_eff`.
- The special-case metric divided by temperatures crossing zero (the base runs `+6.97` to
  `−3.50 °C`); `sample_scenarios` compared against **itself** failed my own tolerance in 8 of 8 seed
  pairs. Now absolute °C for the mean, relative for sd.
- `spread_attribution.py` **dropped** — the split is recoverable analytically from the CV table, and
  the module's headline interpretation was the wrong "ceiling" claim. 3 plans → 2.

**Three integration hazards named for Phase 4**, recorded in the tracked artifact so they cannot be
inherited silently: `_forecast_center` already re-centres on the realized path and would
double-count against `advance`; `runners.py` has `path=None` call sites where the process would
silently degenerate to the incumbent; and both R6 arms must use the same sampler, or the paired
difference measures sampler-plus-planner rather than the planner alone.

## Phase 5 Plan (2026-08-11)

**Phase 5: Value of multistage — the first number**, 4 plans across 3 waves. R6.

- **05-01 (Wave 1)**: repair the handoff inputs (`study_sha256`, `allow_nan=False`) and re-verify
  the reference on this backend; three narrow additive harness changes; the paired runner for
  **both plants**; the pilot, timing both lookbacks and both plants and sizing on a confidence
  interval for the paired sd.
- **05-02 (Wave 2)**: the surrogate arm — 4-sigma sweep at `L=2` with a shared baseline, the `L=1`
  lookback cell, the EVPI/VSS headroom, `mode_divergence` on the real configuration.
- **05-03 (Wave 2, concurrent with 05-02)**: the physics arm at n≈65, calibrated sigma, `L=2`.
  Depends only on 05-01. Disjoint writes from 05-02.
- **05-04 (Wave 3)**: the conditional second physics sigma against a pre-committed threshold, the
  R6 synthesis across both plants, `docs/affine_decision_rule_value.md`, Milestone 1 close.

**The plan critique returned REWORK for the fifth time in five phases, and it was right again.**
Both agents verified their decisive findings by running code:

- **The compute basis was wrong by ~30×.** The closed loop runs `112 // 1 = 112` replans per path
  per mode (`runners.py:352`), not the 16 I assumed, and the affine LP is strongly superlinear in
  `n_regimes`. Measured per path: two-stage **91 s**, `L=2` **339 s**, `L=None` **3319 s** — a
  single week-0 `L=None` replan is 132 s. The first draft's Wave 2 was a **256-hour** run against a
  projected 8.5 h, 88.8 % of it in the `L=None` cells I had made mandatory.
- **The pilot could not have caught it** — I pinned it to `L=2`, the one cheap configuration. It
  would have projected `PROCEED` and sent Wave 2 into a run that cannot finish. That is the
  "metric that cannot fire" pattern from the Phase 4 review, reproduced one phase later.
- **The physics arm was unreachable.** `run_physics_sweep` discards `per_path`,
  `aggregate_physics_results` computes no adaptive paired difference, and the last wave forbade
  `src/` — so R6's physics half, the half handoff risk 1 says the value claim depends on, could not
  have been produced.
- **`use_weather_process` was never set** by any plan. It defaults to `False` and is absent from
  `study.json`; at `False`, Phase 3 contributes nothing to R6 and Phase 4's closed-loop
  configuration is not reproduced. Now `True` on both arms, with the consequence recorded.
- **Physics n=24 near-predetermined a null** (MDE ≈ 1.65× the only effect estimate). Now n≈65.
- **The baseline was being re-run per lookback** — it is lookback-invariant by construction, the
  exact pooling defect `04-REVIEW.md` criticised in Phase 4. Now shared.
- **No headroom denominator.** Without EVPI/VSS a null cannot distinguish "captured nothing
  available" from "nothing was available". `stochastic_value_metrics` already ships; now reported.

Also corrected: the lookback comparison is `L=2` vs `L=1` (both beat two-stage out of sample)
rather than `L=2` vs `L=None` (the known worst, and 10× the cost); the SE convention is pinned to
sample sd after finding two conventions coexisting in the repo; an infeasible replan's silent 16 °C
fallback now surfaces as `solve_status`; the sigma sweep is labelled matched-belief-and-truth
(0 of 60 realized paths are shared between the 0.352 and 2.0 cells); and the deliverables are
renamed for the measured quantity — one restricted affine rule of which only `a_0` is committed —
rather than "the value of multistage", since the repo is public.

**My framing of the first scope decision was also unfair** and was re-presented: I gave the user
hours when the governing axis was power, and called the surrogate "the cheap plant" when it was
~87 % of the budget.

Design as re-decided: physics n≈65 at the calibrated sigma (~3.5 h); surrogate n=24 across all four
sigmas (~11.5 h); `L=1` cell (~1 h); EVPI/VSS headroom. ≈16-19 h.

## Phase 8 Plan (2026-08-14)

**Phase 8: Offtake replication rebuild**, 4 plans across 3 waves. R10 — `PROJECT.md`'s Core Value.

- **08-01 (Wave 1)**: verify `multistage_value.py` against both real study instances (an AGC
  banked-state regression check against the study's own documented -289-margin incident; a bounded
  `L=1`-vs-`L=2` sigma-transfer check on each study's own sigma before trusting the transferred
  finding), then a dual-instance pilot sizing each study's measurement independently (physics floor:
  8-10 paths minimum, from Phase 5's own under-sampling lesson).
- **08-02 (Wave 2)**: the paired `adaptive_mpc(L=1)` vs `stochastic_mpc` measurement on
  `offtake_two_layer`'s own 112-day configuration, on both plants.
- **08-03 (Wave 2, concurrent with 08-02)**: the same measurement on `offtake_two_layer_agc`'s own
  120-day, `agc:Reference`-forced configuration — a genuinely different instance, never assumed to
  share 08-02's rate or variance.
- **08-04 (Wave 3)**: write both findings into the studies' own `README.md`, extending their
  existing `paired vos` table convention with a new `paired vom` (value of multistage) column, and
  the cross-study comparison in both directions.

**The plan critique returned REWORK for the sixth time in six phases**, 2 CRITICAL + 7 HIGH/MEDIUM
findings, all applied before this plan set was considered ready:

- **CRITICAL — both study directories were entirely untracked by git.** Every plan's own
  "`study.json` is read-only" check (`git diff --quiet`) was a no-op against files `git ls-files`
  didn't know about. Fixed: granular `.gitignore` re-inclusion (`study.json` + `README.md` tracked,
  `results/` stays ignored), tracked baseline commit `14dc31f`.
- **CRITICAL — `08-CONTEXT.md` contradicted every plan's own `files_forbidden`**, claiming Plan
  08-04 would update `PROJECT.md` when `.planning/` is blocked everywhere. Corrected: the
  orchestrator does that bookkeeping after Wave 3, as in every prior phase.
- AGC banked-state regression check and bounded sigma-transfer check added to 08-01 as escalation
  gates, not just verification steps.
- Physics-sample floor (8-10 paths) pinned in 08-01, from Phase 5's own `n=2-3 gives no usable sd`
  lesson.
- The Phase 5 Wave-2 16-hour background-stall lesson injected directly into 08-02/08-03's context
  and execution contract, rather than left for each agent to rediscover.
- Two measurement-convention mismatches disclosed as explicit `must_haves`: `multistage_value.py`'s
  sample sd vs the existing README pipeline's population sd (`statistics.pstdev`); and 08-02/08-03's
  own paired `stochastic_mpc` baseline vs the existing README's `stochastic` row (different
  pipelines, not guaranteed to match exactly).
- 08-04 required to connect the finding to the manuscript's own two-stage-planner claims (or state
  explicitly why the data is too weak to), and to state a null/negative result as a complete, valid
  R10 answer rather than softening it toward a positive framing.
- The `.gitignore` shared-file collision the Wave-2 concurrent-write pattern creates (both 08-02 and
  08-03 needing to add their own negation line to the same file) was resolved by pre-adding both
  lines ahead of dispatch and dropping `.gitignore` from both plans' `files_modified` — the same fix
  Phase 5's Wave 2 needed for its own two artifact negations.

All fixes verified programmatically: dependency graph is well-ordered (08-02/08-03 both depend only
on 08-01, wave 2 < wave 3), and Wave 2's two plans now have fully disjoint `files_modified`.

Committed as `110fe22`. Executed 2026-08-15 — see the next section.

## Phase 8 complete — R10 answered (2026-08-15)

**All 4 plans executed across 3 waves** (Wave 2's two plans ran concurrently, same shape as Phase
5's Wave 2). Commits `e1b6297` (08-01), `a694546` (08-03), `e1dc7e4` (08-02), `78aed7b` (08-04).

**08-01 (Wave 1).** Verified `multistage_value.py` against both real instances with zero
modifications needed. Both critique-driven escalation gates cleared: the AGC banked-state check
(bit-identical trajectories, ruling out a recurrence of the study's own documented −289-margin
2026-08-05 incident) and the bounded `L=1`-vs-`L=2` sigma check (both studies agreed in direction
with Phase 5's finding at their own shipped `sigma=2.0`). The dual-instance pilot returned
**UNDERPOWERED on both studies' physics arm** (n=10 physics gives a real, informative sd this
time — not Phase 5's own n=2-3 under-sample — but required n for 20% relative precision is 830-932
physics paths, far outside this phase's budget). Recommendation carried forward: run at native n
anyway and report the honest precision — a null is a valid R10 answer. Also found and mitigated: a
real, deterministic, uncaught `cvxpy.error.SolverError` on one AGC path at `L=2` (not the `L=1`
design lookback) — never fired again across 40 pilot paths or either Wave-2 native run.

**08-02 (Wave 2) — `offtake_two_layer`.** Clean win on both plants: surrogate +0.8271 (+8.02%,
n=60, p=1.06e-13), physics +1.0160 (+11.96%, n=24, p=8.90e-4). Physics moved from the pilot's own
"indistinguishable" at n=10 to a clean "beats" at native n=24 — the extended sample resolved a
genuinely underpowered pilot.

**08-03 (Wave 2, concurrent) — `offtake_two_layer_agc`.** Surrogate beats (+3.4286, +12.46%, n=60,
p≈2e-9); physics is a genuine, honestly-reported null (−6.7766, 95% CI [−14.56, +1.01] includes
zero, MDE=11.01, n=24) — not a proven loss. The negative point estimate is concentrated in 6 of 24
paths (25%) with large outliers (worst −77.12), all `solve_status=optimal` on both arms — not a
solver artifact; the other 18 paths sum mildly positive, agreeing with the surrogate's direction.
This agent was interrupted once by a transient server-side API error mid-run (no data lost, resumed
from checkpoint) — see Process note below.

**08-04 (Wave 3).** Both findings written into the studies' own `README.md`, extending the existing
`paired vos` table convention with a new `paired vom` column, both required disclosures (sample-sd
vs population-sd SE convention; each measurement's own paired baseline vs the existing `stochastic`
column's different pipeline), a mechanism paragraph per study, and the cross-study "Against the
companion study" comparison in both directions (agrees on the surrogate plant across both seasons,
diverges on physics — one clean win, one honest null).

**R10's headline, in `PROJECT.md`'s Answered section now**: the two-stage approximation this
project set out to measure the cost of is real and positive everywhere it resolves (3 of 4
study/plant cells), and the one cell that does not resolve is reported as an open question, not
smoothed into a claim the data doesn't support.

**Process note.** Three separate agents in this wave individually ended their own turn assuming
external resumption after launching background compute — the exact Phase 5 Wave-2 stall pattern,
despite the plan's own context explicitly warning about it. Each was caught (by checking process
state on disk, confirming real work was in flight, not idle) and resumed via `SendMessage` with an
explicit "block within this turn, do not hand back control" instruction; none lost checkpointed
work. This is now three-for-three across two phases — worth encoding as a stronger constraint in
future dispatch prompts (e.g. requiring the agent's own final message to include a completion
timestamp check) rather than relying on the warning alone.

## Next Action
None outstanding. Both remaining review gaps are closed: Phase 5's review passed 2026-08-15 (1
cycle, 0 blockers), and Phase 8's review — the project's Core Value (R10), the one result that had
never been independently re-verified — also passed 2026-08-15 (1 cycle, 0 blockers, 5 low-severity
fixes applied). No requirements remain Active in `PROJECT.md` — R1 through R11 are all Answered,
Cut, or Out of Scope. Every phase in this project has now been both executed and reviewed. All
commits through the Phase 5 review were pushed to `origin/main`; the Phase 8 review's fix-cycle
commit (`aa634a3`) has not yet been pushed — a user decision, not yet made.

All five phases of Milestone 1 are executed. Phase 5's four plans, their evidence, and the
Milestone 1 close are recorded in `.planning/phases/05-value-of-multistage/05-0{1,2,3,4}-SUMMARY.md`
and the headline artifacts `outputs/planning/affine_rule_closed_loop_value.json` +
`docs/affine_decision_rule_value.md`.
