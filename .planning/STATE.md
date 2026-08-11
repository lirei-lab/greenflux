# Project State

## Current Position
- **Phase**: 4 of 5 planned (Phases 6-8 cut) — **complete**
- **Status**: Phase 4 complete — review passed (3 cycles)
- **Last Activity**: Phase 4 review passed (2026-08-11)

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
[####################] 100% — 13/13 plans complete (live scope: Phases 1-5)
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

## Next Action
Run `/legion:plan 5` to plan Phase 5: Value of multistage — the first number.

**Carry into Phase 5** (in addition to the per-day-surrogate note above):
- Use `affine_lookback_regimes = 2`. The unrestricted rule is overfit and loses out of sample; the
  gate's `phase_5_handoff` carries the decision with its evidence.
- The R6 paired difference is on the **closed-loop** unit (`margin_closed_loop_28d`, revenue −
  cost − penalty, positive), not the open-loop one (`margin_open_loop_112d`, cost-and-penalty,
  negative). The artifact's `margin_unit_map` assigns them; mixing them is a real hazard.
- Phase 4 measured **no** closed-loop outcome effect: the plans differ while the realized margins
  do not (`+0.005484`, 0.49 SE, 0.12 % of margin, n=2). Phase 5 is measuring something Phase 4 has
  not shown to be non-zero.
- Two open record-level defects in the gate artifact, both in `04-REVIEW.md`: it claims
  reproducibility from a commit although its instance is gitignored and unhashed, and it contains
  18 bare `NaN` literals that make it invalid JSON for non-Python consumers.
