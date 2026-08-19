# Multistage Stochastic Planner — Roadmap

## Phases

- [x] Phase 1: Convexity gate and stage formulation
- [x] Phase 2: Stage transition reformulation
- [x] Phase 3: Stagewise weather process
- [x] Phase 4: Affine decision rules
- [x] Phase 5: Value of multistage — the first number
- ~~Phase 6: SDDP~~ — **CUT** (Phases 1 and 2 closed both routes to a convex stage problem)
- ~~Phase 7: Exact validation reference~~ — **CUT** (its second arm was SDDP)
- [x] Phase 8: Re-run the off-take studies — **REINSTATED 2026-08-13, EXECUTED 2026-08-15**

## Phase Details

### Phase 1: Convexity gate and stage formulation
**Goal**: Settle whether the cost-to-go is convex in the biomass state, and express the measured
yield response as a per-stage transition rather than a cumulative map.
**Requirements**: R1
**Recommended Agents**: AI Engineer, QA Verification Specialist, Senior Developer
**Success Criteria**:
- A numerical convexity check on a reduced instance, with the verdict recorded either way.
- `gain_t = f_{t+1}(L_t + l_t) − f_t(L_t)` implemented and shown concave in the stage control.
- If convexity fails: the project is re-scoped to affine-only before any SDDP work begins.
**Plans**: 4 (was estimated 3; plan critique added 01-04 for the joint state/control curvature of
the stage transition — `gain_t` is a difference of concave functions, so concavity in the control
alone cannot fail and does not settle R1)

### Phase 2: Stage transition reformulation
**Goal**: Settle whether a stage transition that does not carry cumulative light as a state restores
joint concavity, and measure what that costs in surrogate fidelity — before Phases 6-8 are either
re-scoped to affine-only or reinstated.
**Requirements**: R11
**Recommended Agents**: Data Analytics Engineer, Senior Developer, QA Verification Specialist
**Success Criteria**:
- The plant's constant-lamp trajectories persisted as a tracked artifact — the empirical base
  Phase 1's gate had to substitute a synthetic family for.
- A per-day stage response `g_d(l_d)` fitted from those trajectories, with its concavity reported
  rather than assumed.
- What the biomass-only form costs, as numbers on the same measured trajectories: saturation across
  days, prediction error, and path dependence. Convexity alone does not settle it — with the state
  entering affinely, joint concavity is structural, and reporting it as a discovery would repeat
  Phase 1's confirmation-probe error.
- An explicit verdict: SDDP reinstated on the reformulated transition, or affine-only confirmed and
  Phases 6-8 re-scoped.
**Plans**: 3

### Phase 3: Stagewise weather process
> **R3 re-scoped 2026-08-06, after Phases 6-8 were cut.** R3 originally asked which representation
> the season factor should take *in a state vector* — belief state or Markov regimes — a question
> that existed to serve SDDP. Affine decision rules are `u_t = a_t + Σ_j B_tj ŵ_j`: affine in
> *observed disturbances*, with no state augmentation and no belief, so nothing in the live scope
> consumes that answer. The representation choice is **cut with SDDP**.
>
> What survives, and is what affine rules actually need: the **separation** of the
> stagewise-independent component from the season-level factor, and a measurement of how much of
> the spread each contributes. The season component is the learnable part — it is what an early
> observation can inform — and Phase 4 needs that number to interpret its own result.
>
> **Corrected 2026-08-06 by the plan critique**: an earlier draft of this banner called the season
> share "the ceiling on what an affine rule can gain from feedback". That is wrong. The planning
> LP's `temperature`, `light` and `co2` levers are all **first-stage** today
> (`stochastic_planning.py:175-177`) — only the settlement slacks are scenario-indexed — so an
> affine rule adds control adaptivity that does not currently exist, and that has value even against
> a perfectly unpredictable disturbance, because the optimal control depends on the realized state
> and the penalty is asymmetric (95 vs 19 per kg). The share is reported as *"share of forecast
> spread attributable to the season factor"* and nothing more.

**Goal**: A forward-samplable weather process whose conditional spread widens with lead time, with
the stagewise-independent component separated from the season-level latent factor and each one's
contribution to the spread measured.
**Requirements**: R2, R3 (re-scoped)
**Recommended Agents**: AI Engineer, Data Analytics Engineer, QA Verification Specialist
**Success Criteria**:
- **Forward-samplable**: a stage drawn conditional on the realized history, with the AR(1) state and
  the season factor *carried across replans* rather than re-drawn. Today `sample_scenarios` restarts
  the AR(1) deviation from `N(0, day1_sigma)` and re-draws the season offset at every replan, so the
  planner never accumulates information — that is the gap.
- Reproduces today's calibrated-forecast behaviour as a special case, verified distributionally
  against `sample_scenarios`. `scenarios.py` is **not modified**: it is the baseline Phase 5 measures
  against.
- The two components are separated and the season factor's share of the heating-degree-day spread is
  measured **across the season** (day 0, 14, 28, 56), not once at the prior — half the season sd
  resolves within seven days. Reported as "share of forecast spread attributable to the season
  factor", **not** as a ceiling on what feedback can buy: the planning LP's temperature, light and
  CO2 levers are all first-stage today (`stochastic_planning.py:175-177`), so an affine rule adds
  adaptivity whose value is not bounded by how predictable the weather is.
- The **season component** reproduces a declared target of ~4.7 % CV on heating degree-days.
  Calibrating the *total* ensemble spread against it is a category error and is infeasible: the
  stagewise-only floor is **0.0495**, already above the target. That floor is reported as a finding —
  this model's within-season noise alone exceeds a decade of claimed interannual dispersion.
- The target is an **external assumption**: this repository holds 113 days of weather — one partial
  season — and the figure has no source inside it. The tracked artifact records it as
  unverified-from-repository-data, alongside both readings of what it could mean.
- Phase 5 receives a **sensitivity range** over the season sigma rather than one calibrated point,
  plus the three named integration hazards (`_forecast_center` double-counting, `path=None` call
  sites, and the sampler fork that would confound R6).
**Plans**: 2 (was 3; the plan critique showed the separate attribution module produced numbers
recoverable analytically from the CV table, and that its headline "ceiling" interpretation was wrong)

### Phase 4: Affine decision rules
**Goal**: `u_t = a_t + Σ_j B_{tj} ŵ_j` in the planning LP, behind an option that defaults off.
**Requirements**: R4, R5
**Recommended Agents**: AI Engineer, Senior Developer, QA Verification Specialist
**Success Criteria**:
- Stays LP/conic and solves deterministically.
- A new closed-loop mode is scored by the existing harness on the same paths and seeds.
- The existing two-stage path is bit-for-bit unchanged when the option is off.
**Plans**: 4 (all complete — 04-01 affine LP, 04-02 conditioned ensemble, 04-03 adaptive_mpc
mode, 04-04 parity gate PASSED)
**Review**: passed 2026-08-11 after 3 cycles; 11 blockers, 27 warnings resolved
(`04-REVIEW.md`). One scope change the review forced: the rule is **restricted by
`affine_lookback_regimes` (gate value 2)**. Unrestricted, it was unidentifiable against the
20-scenario tree, captured 99.74 % of the wait-and-see bound in sample, and **lost** to the
two-stage plan out of sample. Restricted, it wins by `+1.388` (95 % CI `[+1.200, +1.577]`,
t = 16.18, n = 12). Also settled: the `differ` hard gate is a structural-existence claim on a
substituted 28-day instance against a linear surrogate plant — Phase 4 measured no closed-loop
outcome effect.

### Phase 5: Value of multistage — the first number
**Goal**: Measure what going multistage is worth, before investing in SDDP.
**Requirements**: R6
**Recommended Agents**: Data Analytics Engineer, Test Results Analyzer, QA Verification Specialist
**Success Criteria**:
- Paired difference against `stochastic_mpc` with a standard error, on both plants.
- `mode_divergence` confirms the modes commit different plans.
- An explicit go/no-go on Phase 5: if affine rules already capture most of the gap, SDDP is not
  justified and the project ends here with a defensible answer.
  > **Split at planning, 2026-08-11.** The *decision* is satisfied in advance — Phases 1 and 2
  > refuted convexity and the user cut Phases 6-8 on that evidence; SDDP is out on convexity, not
  > on the size of the affine gap. The *gap fraction* is not, and no first-draft plan produced it,
  > which would have left a null uninterpretable. Phase 5 reports the EVPI/VSS headroom per sigma
  > as the denominator "most of the gap" requires.
**Plans**: 4 (was 3; the plan critique moved physics support into Wave 1 — it was unreachable
through the shipped API — and split the synthesis from the physics run so the physics arm can run
concurrently with the surrogate sweep)
**Design** *(measured, not extrapolated)*: physics n≈65 at the calibrated sigma; surrogate n=24
across all four sensitivity sigmas at `L=2` with a shared baseline; an `L=2` vs `L=1` lookback cell;
EVPI/VSS headroom throughout. ≈16-19 h. The first draft's basis was wrong by ~30×: the closed loop
runs `112 // 1 = 112` replans per path per mode, and the affine LP is strongly superlinear in
`n_regimes` — measured 91 s / 339 s / 3319 s per path for two-stage / `L=2` / `L=None`.
**Review**: **PASSED, 1 cycle (2026-08-15).** Three-reviewer dynamic panel (evidence/QA,
statistical validity, code architecture) — zero blockers; every headline claim independently
recomputed from raw data, not just re-read from summaries. 3 low-severity fixes applied (a
verification-command JSON-key bug, a test-count documentation error, missing type hints on
`make_macro_step_week`); 3 further warnings on frozen artifacts/scripts consciously accepted, not
fixed, and recorded as open items. See `.planning/phases/05-value-of-multistage/05-REVIEW.md`.

### Phase 6: SDDP — **CUT**
> **CUT 2026-08-06 by user decision, on the evidence of Phases 1 and 2.** Retained rather than
> deleted, per this repository's convention of recording superseded work.
>
> **Phase 1** refuted joint concavity of the incumbent stage transition
> `gain_t = f_{t+1}(L_t + l_t) − f_t(L_t)`: it is a difference of concave functions, Hessian
> determinant `−f''(L)·f''(L+l) < 0` for any strictly concave yield response. Measured joint
> violation 8.94e-03 against gains of 1.9e-02. Evidence: `outputs/planning/convexity_gate.json`.
>
> **Phase 2** tested the one reformulation that could have rescued it — dropping cumulative light
> from the state, so the transition becomes `B_{t+1} = B_t + g_t(l_t)` and joint concavity is
> structural. On the measured plant the per-day response `g_t` is itself **non-concave on 19 of 112
> days**, worst relative slope increase 35.27 against a tolerance of 9.20e-06, while the cumulative
> control on the identical runs is clean at 0 of 112. Structural convexity buys nothing when the
> control-side response is not concave. Evidence: `outputs/planning/reformulation_gate.json`.
>
> SDDP requires the stage problem convex in (state, control); without it the backward pass produces
> cuts that are not valid lower bounds. **Both routes are closed.** The project ends after Phase 5
> with a measured value of affine decision rules and this account of why SDDP was not pursued.

**Goal** *(not pursued)*: A genuinely multistage policy, with the season factor in the state.
**Requirements**: R7, R8
**Recommended Agents**: AI Engineer, Performance Benchmarker, QA Verification Specialist
**Success Criteria**:
- Converges at the study horizon within an acceptable budget, or the stage aggregation that makes
  it converge is documented.
- Determinism preserved under seeding, or the weakening stated explicitly in the study README.
- Upper/lower bound gap reported, not just a policy.
**Plans**: 6

### Phase 7: Exact validation reference — **CUT**
> **CUT 2026-08-06 with Phase 6.** Its stated purpose was to score "affine and SDDP policies both"
> against an exact short-horizon optimum. With SDDP cut, only the affine arm remains, and Phase 5
> already measures that arm against the two-stage baseline on shared paths and seeds.
>
> If the affine policy's absolute optimality gap is ever wanted (Phase 5 measures a *difference*,
> not a gap to the optimum), a 10–15 stage exact tree scoring the affine policy alone is a
> self-contained follow-up. Recorded here rather than deleted so the option stays visible.

**Goal** *(not pursued)*: A short-horizon scenario tree where the exact multistage optimum is
computable, to check both approximations against.
**Requirements**: R9 — closed as not-pursued

### Phase 8: Re-run the off-take studies — **REINSTATED 2026-08-13, EXECUTED 2026-08-15**
> **CUT 2026-08-06 with Phase 6** (history kept, not deleted, per this repository's convention).
> `.planning/PROJECT.md` named this phase's outcome the project's **Core Value**: the two off-take
> studies and the external manuscript share the two-stage approximation, and rebuilding the
> replication on a formulation that does not was "the one axis on which this repository can say
> something the manuscript cannot". Ending after Phase 5 delivered the *measurement* of what going
> multistage is worth (R6) but not the *replication rebuild* (R10) — recorded then so reinstating
> it would stay a one-line decision rather than an archaeology exercise.
>
> **Reinstated 2026-08-13, on Phase 5's evidence.** `AFFINE_VALUE_MEASURED` on both plants
> (surrogate t=10.32 p=3.2e-11 n=30; physics t=15.41 p=3.19e-23 n=65) is the precondition the cut
> note was waiting on. One correction Phase 8 must not inherit unexamined: Phase 5 found `L=1`
> significantly beats the gate's `L=2` selection in closed loop (p=2.1e-8) — `L=2` was selected in
> Phase 4 in-sample on the open-loop objective and that selection did not transfer. Phase 8 rebuilds
> on `L=1`, not `L=2`, unless its own evidence says otherwise.

**Goal**: Rebuild `studies/offtake_two_layer` and `studies/offtake_two_layer_agc` on the affine
planner (`adaptive_mpc`) instead of the two-stage `stochastic_mpc`, and report what the two-stage
approximation was costing — on the studies themselves, not on Phase 5's separate controlled
instance.
**Requirements**: R10 (reinstated, answered)
**Status**: **Complete, 2026-08-15.** 4/4 plans executed across 3 waves. `offtake_two_layer` beats
on both plants (surrogate +8.0% p=1.06e-13 n=60; physics +12.0% p=8.90e-4 n=24);
`offtake_two_layer_agc` beats on the surrogate plant (+12.5% p≈2e-9 n=60) and returns an honest,
unresolved null on physics (95% CI includes zero, MDE=11.01) driven by a concentrated 6-of-24-path
tail, not a proven loss. See `.planning/phases/08-offtake-replication-rebuild/08-0{1,2,3,4}-SUMMARY.md`,
`outputs/planning/offtake_two_layer{,_agc}_replication.json`, and both studies' own `README.md`.
**Review**: **PASSED, 1 cycle (2026-08-15).** Same three-reviewer dynamic panel as Phase 5 —
zero blockers; every headline R10 claim independently re-derived from raw data. 5 low-severity
fixes applied (a cache-validation gap reported by two reviewers, an under-disclosed mode-divergence
caveat, a latent status-flag bug, a schema-drift bug, dead imports); 6 further items on frozen
artifacts/scripts consciously accepted, not fixed. See
`.planning/phases/08-offtake-replication-rebuild/08-REVIEW.md`.

## Progress

| Phase | Plans | Completed | Status |
|-------|-------|-----------|--------|
| 1 | 4 | 4 | Complete — verdict `NON_CONVEX` |
| 2 | 3 | 3 | Complete — verdict `AFFINE_ONLY` |
| 3 | 2 | 2 | Complete |
| 4 | 4 | 4 | Complete — review passed (3 cycles); affine restricted to a 2-regime lookback |
| 5 | 4 | 4 | Complete — verdict `AFFINE_VALUE_MEASURED` on both plants; Milestone 1 closed |
| ~~6~~ | ~~6~~ | 0 | **CUT** — no convex stage problem exists |
| ~~7~~ | ~~2~~ | 0 | **CUT** — second arm was SDDP |
| 8 | 4 | 4 | Complete, 2026-08-15 — R10 answered on both studies; review passed same day |

**Live scope: 21 plans across Phases 1-5 and 8.** 21 complete (100 %). Milestone 1 closed
2026-08-13. Phase 8 (Milestone 3, R10) reinstated 2026-08-13 and executed 2026-08-15.

## Milestones

### Milestone 1: Is multistage worth it? — **now the whole project**
**Phases**: 1-5
**Goal**: Settle the convexity gate, resolve the stage-transition reformulation it forced, build the
stagewise weather process and affine decision rules, and produce the first measured value of going
multistage — with an explicit go/no-go on SDDP.
**Status**: **Closed, 2026-08-13; Phase 5's own review passed 2026-08-15.** All five phases
complete. The go/no-go on SDDP was answered in advance (no-go, on convexity). R6 is answered:
`AFFINE_VALUE_MEASURED` on both plants
— surrogate mean +0.6050 (t=10.32, p=3.2e-11, n=30), physics mean +1.0492 (t=15.41, p=3.19e-23,
n=65). See `outputs/planning/affine_rule_closed_loop_value.json` and
`docs/affine_decision_rule_value.md`. R10 (the off-take replication rebuild, `PROJECT.md`'s Core
Value) was **not delivered within this milestone** — it went with Phase 8 into the 2026-08-06 cut —
but was **reinstated the same day this milestone closed, and answered 2026-08-15**; see
Milestone 3, below.

### Milestone 2: A genuinely multistage planner — **CUT 2026-08-06, Phases 6-7 only**
**Phases**: ~~6-7~~ *(narrowed 2026-08-13 — this milestone originally scoped Phases 6-8; Phase 8
was carved out and reinstated as Milestone 3 below. Phases 6-7, the SDDP machinery and its exact
validation reference, stay cut — that verdict is unaffected by the Phase 8 reinstatement.)*
> Phase 1 refuted joint concavity of the incumbent stage transition; Phase 2 refuted the one
> reformulation that could have restored it. SDDP needs the stage problem convex in
> (state, control) and on this plant no such formulation was found. The milestone is cut by user
> decision on that evidence.
>
> **What the project delivers instead**: affine decision rules — themselves a restricted multistage
> formulation — measured against the two-stage baseline on shared paths and seeds, plus a recorded,
> reproducible account of why the harder method was not justified. Two gate artifacts carry the
> argument: `outputs/planning/convexity_gate.json` and `outputs/planning/reformulation_gate.json`.
**Status**: Cut (Phases 6-7 only; Phase 8 reinstated separately)

### Milestone 3: R10 — the off-take replication rebuild — **reinstated 2026-08-13, closed 2026-08-15**
**Phases**: 8
**Goal**: Rebuild `studies/offtake_two_layer` and `studies/offtake_two_layer_agc` on the affine
planner (`adaptive_mpc`), at `L=1` per Phase 5's own closed-loop finding, and report what the
two-stage approximation was costing on the studies themselves — the "one axis on which this
repository can say something the manuscript cannot" that `PROJECT.md` names as the Core Value.
**Status**: **Closed, 2026-08-15.** R10 answered: the two-stage approximation costs a real, positive
amount everywhere the measurement resolves (3 of 4 study/plant cells), and the one cell that does
not resolve (`offtake_two_layer_agc` physics) is reported as a genuine, honestly-stated open
question rather than forced toward a conclusion. See `PROJECT.md`'s Answered section.
