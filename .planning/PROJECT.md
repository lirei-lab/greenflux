# Multistage Stochastic Planner

## What This Is
A greenhouse crop planner that decides **one day at a time as a policy**, knowing its decisions
will be renewed tomorrow with information not yet available. It replaces the current
two-stage-per-replan formulation, which commits the entire remaining control trajectory as a
here-and-now decision and then discards all but its first day — *open-loop feedback control*, not
multistage stochastic programming.

Weather uncertainty must **evolve over the horizon** — sharp near-term, widening to climatology —
rather than being a static ensemble re-drawn at each replan.

Structurally this is hydro reservoir scheduling: a stock (crop biomass) accumulating under
uncertain inflows (weather) against fixed delivery obligations with asymmetric penalties.

## Core Value
The two existing off-take studies **and the external manuscript they were built to test** share
the two-stage approximation, and neither declares it. Removing it is the one axis on which this
repository can say something the manuscript cannot — and it is the precondition for the external
replication resting on a formulation that is not itself approximate in the same way.

## Who It's For
This repository's own studies, and any future control work planning a crop against a delivery
obligation under weather uncertainty.

## Requirements

### Validated
(None yet — ship to validate)

### Active
(None — R10 answered, Phase 8, 2026-08-15. See Answered, below.)
### Answered

- **R10 — answered, Phase 8 (2026-08-15). The Core Value.** Re-ran both off-take studies on
  `adaptive_mpc(L=1)` vs `stochastic_mpc`, at each study's own real configuration (own horizon,
  own weather forcing, own contract), at native n (60 surrogate, 24 physics). The two-stage
  approximation costs a real, positive amount everywhere the measurement resolves:
  `offtake_two_layer` +8.0% (t, p=1.06e-13, n=60) surrogate / +12.0% (p=8.90e-4, n=24) physics —
  both plants beat; `offtake_two_layer_agc` +12.5% (p≈2e-9, n=60) surrogate — beats — but physics
  is a genuine, honestly-reported null (95% CI [−14.56, +1.01] includes zero, MDE=11.01 against a
  point estimate of −6.78, not distinguishable from zero at n=24 — not a proven loss). The AGC
  physics null is not spread evenly: 6 of 24 paths (25%) carry large negative outliers (worst
  −77.12), all `solve_status=optimal` on both arms, not a solver artifact; the other 18 paths sum
  mildly positive, agreeing with the surrogate's direction — a live, unresolved tail-risk question
  this measurement could not settle at this n. Two escalation gates ran ahead of the native
  measurement and both cleared: the AGC-instance banked-state regression check (bit-identical
  trajectories, ruling out a recurrence of the study's own documented −289-margin 2026-08-05
  incident) and a bounded `L=1`-vs-`L=2` sigma-transfer check on both studies at their own shipped
  `temperature_season_sigma_c=2.0` (both agreed in direction with Phase 5's finding). Both
  disclosures the plan critique required are recorded in both studies' own `README.md` beside the
  new numbers: `multistage_value.py`'s sample-sd SE convention differs from the existing `paired
  vos` figures' population-sd convention, and each measurement's own paired `stochastic_mpc`
  baseline is not the same figure as the existing `stochastic` column (different pipeline/sampler)
  — neither pair should be reconciled by subtraction. Evidence:
  `outputs/planning/offtake_two_layer_replication.json`,
  `outputs/planning/offtake_two_layer_agc_replication.json`, and both studies' own `README.md`
  `## Results` sections.
- **R2/R3 — answered, Phase 3 (2026-08-06 through 2026-08-07).** A stagewise, forward-samplable
  weather process built with the season-level factor separated from the stagewise-independent
  component; each one's share of the spread measured. See `outputs/planning/weather_process.json`.
- **R4/R5 — answered, Phase 4 (2026-08-11).** Affine decision rules in the planning LP behind
  `affine_rule` (defaults off); `adaptive_mpc` a new closed-loop mode scored by the existing
  harness on the same paths and seeds. Restricted to `affine_lookback_regimes` after the
  unrestricted rule proved unidentifiable against the scenario tree (99.74% of the wait-and-see
  bound in sample, loses out of sample). Evidence: `outputs/planning/affine_parity_gate.json`.
- **R6 — answered, Phase 5 (2026-08-13).** `AFFINE_VALUE_MEASURED` on both plants: surrogate mean
  +0.6050 (t=10.32, p=3.2e-11, n=30), physics mean +1.0492 (t=15.41, p=3.19e-23, n=65). Also found,
  not assumed: `L=1` significantly beats the gate's `L=2` selection in closed loop (p=2.1e-8) — the
  selection in Phase 4 was made in-sample on the open-loop objective and did not transfer. Evidence:
  `outputs/planning/affine_rule_closed_loop_value.json`, `docs/affine_decision_rule_value.md`.

- **R1 — answered, refuted.** The cost-to-go is **not** convex in the state under the incumbent
  stage transition. `gain_t = f_{t+1}(L_t + l_t) − f_t(L_t)` is a difference of concave functions;
  Hessian determinant `−f''(L)·f''(L+l) < 0` for any strictly concave response. Joint violation
  8.94e-03 against gains of 1.9e-02. Evidence: `outputs/planning/convexity_gate.json`.
- **R11 — answered, refuted.** Dropping cumulative light from the state makes joint concavity
  structural, but the per-day response `g_t` is itself non-concave on **19 of 112 measured days**
  (worst relative slope increase 35.27 against a 9.20e-06 tolerance; cumulative control 0 of 112).
  Structural convexity buys nothing when the control-side response is not concave. Evidence:
  `outputs/planning/reformulation_gate.json`.

  *Secondary finding, unexpected and still live*: on three matched-total-light profiles the per-day
  form is the **better predictor by 16×** (mean relative error 0.018 vs 0.298). It is refused on
  LP-representability, not accuracy. Adopting it as a production surrogate independent of SDDP
  remains an open option — see the note under R4/R6 below.

### Cut (2026-08-06, on the R1 and R11 verdicts)

- ~~R7: SDDP with the season factor in the state; cuts, convergence, stopping criteria.~~
- ~~R8: A determinism story for SDDP's randomised forward passes.~~
- ~~R9: A short-horizon exact scenario tree as validation reference for both methods.~~ Its second
  arm was SDDP; scoring the affine policy alone against an exact tree is a self-contained follow-up
  if an absolute optimality gap is ever wanted.
- ~~R10~~ **Reinstated 2026-08-13, answered 2026-08-15 — see Answered, above.** Was cut 2026-08-06
  with the note "R10 stays deliverable on the affine planner with no SDDP — recorded so
  reinstating it is a decision, not an excavation." Phase 5 (2026-08-13) supplied the precondition
  that note was waiting on: `AFFINE_VALUE_MEASURED` on both plants, and the finding that `L=1`, not
  the gate's `L=2`, is the lookback to carry into the rebuild. Phase 8 (2026-08-15) executed it.

> **Note carried into R4/R6, and now into R10 unchanged**: if the per-day surrogate is ever adopted
> in any arm, the R10 rebuild must score a third arm (`stochastic_mpc` on the per-day form), or the
> paired difference confounds *multistage-vs-two-stage* with *daily-vs-cumulative surrogate* and
> the result becomes uninterpretable. Phases 4-5 both ran on the cumulative-light form, so the
> per-day surrogate was never adopted and this condition has not triggered — it carries forward as
> a standing precondition on the R10 rebuild, not a resolved question.

### Out of Scope
- Replacing the existing two-stage planner. It stays: it is the baseline the new one is measured
  against, and if it moves the value of multistage becomes unmeasurable.
- Changes to the physics, the contract model, or the measured yield response.
- A general-purpose SDDP library — only what this problem needs.
- Time-of-use tariffs, CO2 identifiability, and the RHMPC lower layer. Separate open work.

## Constraints
- Must stay convex / LP-representable. `analysis/yield_response` already is.
- Must reuse, not fork: `yield_response` (production), `economics` (settlement),
  `receding_horizon` (closed loop and Monte Carlo), `mpc_physics_sweep` (physics). A new planner is
  a new `plan_remaining`, not a new pipeline.
- Both existing off-take studies must remain runnable throughout.
- This repository's studies reproduce bit for bit; SDDP is randomised. Determinism must be
  preserved or the weakening stated explicitly.
- Python 3.10+, `uv`; cvxpy behind the `planning` extra, SciPy behind `simulation`. Both stay
  lazy-imported and feature-gated.
- Frozen dataclasses, keyword-only flux functions, no silent `max(0.0, …)` guards.

## Key Decisions

| Decision | Rationale | Outcome |
|----------|-----------|---------|
| Convexity is a gate, not an assumption | If the cost-to-go is not convex in biomass, SDDP is out and the project becomes affine-only. Better known in week one | **Fired, 2026-08-06.** Verdict `NON_CONVEX`: `gain_t = f_{t+1}(L_t+l_t) − f_t(L_t)` is a difference of concave functions, Hessian determinant `−f''(L)·f''(L+l) < 0` for any strictly concave response. Joint violation 8.94e-03 vs gains of 1.9e-02. Evidence: `outputs/planning/convexity_gate.json` |
| Reformulation before re-scoping | The non-convexity enters only through `f_t(L)`; biomass-only was convex on every probe. Worth one short phase to learn whether SDDP dies on the transition or on this particular transition | **Answered, 2026-08-06.** It dies on the transition, not on that particular one: the per-day response is non-concave on 19/112 measured days (control 0/112). Both routes to a convex stage problem are closed. Evidence: `outputs/planning/reformulation_gate.json` |
| Affine decision rules before SDDP | Gives a lower bound on the value of going multistage in days rather than weeks; if affine captures most of the gap, SDDP stops being justified and the project ends early with a defensible answer | **Vindicated by a route it did not anticipate, 2026-08-06.** SDDP was ruled out by convexity before affine rules could measure the gap. Ordering affine-first cost nothing and saved the SDDP investment entirely — Phases 6-8 cut |
| End after Phase 5, affine-only | User decision on the R1 and R11 verdicts. The project delivers a measured value of affine decision rules plus a reproducible account of why the harder method was not justified | **Applied 2026-08-06.** Phases 6-8 cut, recorded not deleted. R10 (the Core Value) goes with Phase 8 but stays deliverable on the affine planner |
| Reinstate R10 after Phase 5 | Phase 5 (2026-08-13) supplied the precondition the 2026-08-06 cut named: `AFFINE_VALUE_MEASURED` on both plants, plus the finding that `L=1` beats the gate's `L=2` in closed loop, so the rebuild is not carried forward on an unexamined lookback. Milestone 1's SDDP-based scope (Phases 6-7) stays cut — this reinstates only Phase 8, on the affine planner | **Applied 2026-08-13, executed 2026-08-15.** R10 answered — see Answered, above. `offtake_two_layer` beats on both plants; `offtake_two_layer_agc` beats on surrogate, physics returns an honest null (95% CI includes zero) |
| Keep the two-stage planner as baseline | It is the measuring stick for R6 | **Held throughout R10's own measurement** — both studies' `stochastic_mpc` two-stage arm is unchanged and remains the baseline `paired vom` is measured against |
| Scenario tree as validation reference only | Exact but exponential in stages; infeasible at 112–120 daily stages | **Moot 2026-08-06** — Phase 7 cut with SDDP; the tree's second arm no longer exists |
| Season factor representation decided by measurement | Belief-state is more faithful, Markov regimes are simpler and standard; the choice is empirical | Pending |
| Design source | `.planning/explorations/2026-08-06-multistage-stochastic-planner-design.md` | Used |
| Codebase map | Skipped — integration points already named in the design | Skipped |
| Execution: Collaborative · Depth: Deep Analysis · Cost: Premium | The convexity gate can kill half the scope; results will be cited; delicate mathematics in the SDDP phases | Recorded |

## Architecture Influences

> **Superseded 2026-08-06 for the SDDP half.** The two bullets below were written on the assumption
> that a convex stage problem existed. Phases 1 and 2 refuted it. They are kept because they record
> what was believed and why, which is what makes the refutation legible.

- **State** *(SDDP-only, cut)*: realized biomass, degree-days, cumulative light, plus the weather
  Markov state and the season-factor belief. Four to six scalars — small, which is what makes SDDP
  viable.
- **Stage transition** *(refuted)*: `biomass_{t+1} = biomass_t + [f_{t+1}(L_t + l_t) − f_t(L_t)]`,
  concave in the stage control and LP-representable through the existing affine pieces of
  `yield_response`. **Concave in the stage control it is — that half cannot fail, since the gain is
  the next day's curve translated. But it is a difference of concave functions, so it carries a
  convex `−f_t(L_t)` term in the state and is not jointly concave in (state, control), which is what
  SDDP actually requires.** The distinction is the whole finding of Phase 1.
- **The obstacle that shapes the design**: `sample_scenarios` draws a seasonal offset once per
  scenario, constant over the horizon. That is a static latent factor — **not stagewise
  independent**, which basic SDDP requires. It is also the realistic part: a grower does not know
  in December whether the winter will be mild, and learns it as the season proceeds. Neither the
  current formulation nor the manuscript's represents that.

---
*Last updated: 2026-08-06 after initialization*
