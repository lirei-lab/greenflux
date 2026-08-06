# Project State

## Current Position
- **Phase**: 2 of 5 complete (Phases 6-8 cut)
- **Status**: Phase 2 complete — review passed (2 cycles). Milestone 2 **cut**: SDDP is out;
  Phases 3-5 remain and are unaffected.
- **Last Activity**: Phase 2 review passed (2026-08-06)

## Progress
```
[#####.....] 50% — 7/14 plans complete (live scope: Phases 1-5)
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

## Next Action
Run `/legion:plan 3` to plan Phase 3: Stagewise weather process.
