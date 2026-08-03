# Validating an external two-layer stochastic MPC paper on this platform

> **EXECUTED 2026-08-03 → [`../studies/offtake_two_layer/`](../studies/offtake_two_layer/).**
> It is **not a reproduction** — too much differs, and two deviations (no ToU tariff, inert CO2
> lever) delete the mechanisms the paper credits, so its electricity and CO2 claims are untested
> here. What the study establishes, in order of strength:
>
> 1. **The paper is internally inconsistent** (needs none of this framework): its own case study
>    falls **57 σ** outside its own 150-realisation ensemble on electricity cost. The ensemble's
>    spread is far too small to represent weather uncertainty, which is why every t-test lands at
>    p < 0.001.
> 2. **The same comparison flips sign on nothing but a change of plant** — −0.43 % (−3.1 σ) on the
>    surrogate, +3.29 % (+5.6 σ) on the full physics. Controlled, inside one framework.
> 3. Point 3's hopeful hypothesis (shortfall probability is the robust metric) **is supported**,
>    once a second study on the paper's own season is in: across four plant x season cells the
>    stochastic planner's shortfall probability is never worse (−10.9 %, tie, −24.4 %, −100 %)
>    while profit flips sign in both directions. It was recorded as *not confirmed* on the first
>    study alone — see `studies/offtake_two_layer_agc/`.
>
> Two things in the plan below turned out not to be executable as written; see *Corrections* at
> the end. Parameters read out of the manuscript are recorded in
> [`external_paper_case_study_parameters.md`](external_paper_case_study_parameters.md).

Source: an unpublished manuscript reviewed privately — *Two-layer stochastic model predictive
control for greenhouse under off-take agreements and weather uncertainty* — a LaTeX submission
(Elsevier `cas-dc`), not code. It is the authors' work and is not part of this repository.

## What it proposes

A two-layer hierarchical controller for a tomato greenhouse under off-take contracts:

- **Upper layer** — stochastic *shrinking-horizon* MPC choosing climate setpoint trajectories,
  minimising electricity, CO2 injection and expected penalties for missing contractual delivery
  targets.
- **Lower layer** — receding-horizon MPC tracking those setpoints. Identical in both variants.
- **Comparison** — stochastic SHMPC against a deterministic SHMPC baseline, Monte Carlo over
  out-of-sample weather, with Welch t-tests and 95 % confidence intervals.

Claimed against the deterministic baseline: electricity **−13.93 %**, CO2 **−22.41 %**, penalties
**−27.88 %**, total profit **+20.98 %**.

## Can we validate it? Yes — the structures map almost one to one

| paper | this repository |
| --- | --- |
| upper-layer shrinking-horizon stochastic MPC with contracts | `studies/plan_led_demo`, `analysis/stochastic_planning` (contracts, asymmetric penalty, shrinking horizon) |
| lower-layer receding-horizon climate MPC | `analysis/receding_horizon`, `studies/mpc_led_demo` |
| stochastic vs deterministic upper layer | `value_of_stochastic_in_loop` |
| Monte Carlo over out-of-sample weather realisations | `monte_carlo_modes`, `studies/mpc_physics_sweep` |
| cumulative yield target per delivery date, normalised by area | `contracts[].due_period` / `cdd_required` |

Its plant is a lumped three-state balance — temperature, absolute humidity, CO2 — with heating,
solar, lamps, envelope, transpiration, ventilation and cover condensation. **Every one of those
terms exists in `systems/greenhouse_unit.py`**, which is a validated superset: 2.17 °C (LED) and
2.34 °C (HPS) out-of-sample RMSE against measured Bleiswijk data.

Worth noting: a commented-out highlight in the manuscript (line 175) mentions validation "using a
simulated tomato greenhouse calibrated with experimental data from the Bleiswijk" facility — the
same reference greenhouse this repository is calibrated against. It is commented out, so the paper
does not claim it, but it suggests a direct rather than approximate comparison is possible.

## Is the formulation coherent? Yes

Nothing objectionable. The energy and vapour balances are standard and correctly stated, relative
humidity is derived from absolute humidity and saturation, the contract set and cumulative yield
target are cleanly defined, and mapping delivery days onto hourly indices is the right way to join
the two timescales. This is competent work.

## The contribution this platform can make, and it is uncomfortable

**Every headline number is an expected margin.** Electricity, CO2, penalty and profit are all cost
means over Monte Carlo realisations.

That is exactly the class of metric that collapsed here. `value_of_feedback` was measured six times
while nine physics defects were fixed, and it moved 0.47 units against an effect size of ~0.2 until
it reached statistical zero. Meanwhile the one result that *survived* — and grew — measures
**constraint satisfaction** rather than margin. The full record is in
`docs/physics_audit_2026_07.md` and `studies/mpc_led_demo/README.md`.

The Welch t-tests and 95 % intervals in the paper are correctly computed and **do not address
this**. They measure dispersion across weather realisations with the plant held fixed. They say
nothing about sensitivity to plant misspecification, which is the axis that destroyed the
equivalent numbers here. A +20.98 % with a tight interval can still evaporate when the plant
changes.

This is not a criticism of the student's method. It is a test their method has not yet faced, and
one this platform is unusually well placed to run.

## The experiment to run

Replicate the paper's stochastic-vs-deterministic comparison on the validated plant, and report:

1. **Does the +20.98 % profit gain survive?** Same comparison, our plant, paired with common random
   numbers across realisations.
2. **How much does it move under plant perturbation?** Re-run with the nine corrected defects
   toggled — we know each one's individual effect, so this is a measurable sensitivity rather than
   a guess.
3. **Is there a constraint-satisfaction version of their result?** Their penalty term is already
   an asymmetric cost on a delivery target, which is a soft constraint. Reporting *shortfall
   probability* alongside expected penalty would give them a metric that, on this repository's
   evidence, is far more robust to the plant.

Point 3 is the constructive one. If the margin gain shrinks but the shortfall-probability gain
holds, the paper's conclusion survives in a stronger form than it currently claims.

## Practical notes before starting

- The zip contains no code, only the manuscript, its figures and BibTeX. Anything run here is a
  reimplementation from the equations, and the write-up must say so.
- Their parameters (contract quantities, delivery period, prices, penalty asymmetry) must be read
  out of the case-study section and recorded explicitly, because a margin comparison is sensitive
  to the price ratio — this repository already had one headline collapse from 105 % to 2-4 % when
  an unrealistic contract-to-spot price ratio was corrected.
- Freeze the tree before running any batch, and verify each actuator moves its cost before reading
  any violation or penalty number. Both rules were bought with real mistakes here.

## Corrections, from executing it

Recorded so the plan is not read as if it were followed literally.

1. **Point 2 was not executable as written.** "Re-run with the nine corrected defects toggled"
   assumes a toggle that does not exist — those defects were fixed and committed, and
   re-introducing them would mean deliberately corrupting a validated plant. The same question was
   answered through the axis that *is* available and is stronger: run the identical comparison on
   two plants (the planner's own linear surrogate, which is the paper's own setup with plant and
   model identical, versus the full-physics simulator with mismatch present), paired on common
   random numbers. That is what produced the sign flip.

2. **Point 3's premise did not hold.** The plan expected shortfall probability to be the robust
   metric and framed the result as constructive advice to the authors on that basis. The
   measurement does not support it. The advice that *is* supported is different and narrower:
   report the comparison on more than one plant.

3. **The verification rule in the practical notes paid off immediately, on CO2.** The macro
   surrogate's `biomass_kg_per_co2_ppm` fits to exactly 0.0 because `_calibrate_macro` never varies
   CO2 between calibration runs — the coefficient is structurally unidentifiable. The paper's
   −22.41 % CO2 claim is therefore out of scope here rather than refuted, and any CO2 number this
   platform reported without that check would have been meaningless.

4. **The contract had to be sized twice.** A first sizing at 0.03 kg/m² per delivery left
   `P(shortfall) = 0` almost everywhere, so the point-3 comparison would have been a table of
   zeroes and the only live penalty was the surplus side — the opposite of the paper's regime. It
   was raised to 0.045 (87 % of the measured plant ceiling) on that evidence. Both sizings are
   documented in the study.

5. **One limitation the plan did not anticipate.** This repository's GreenLight season runs autumn
   into winter with *falling* daily light (9.72 → 6.56 mol/m²/day); the paper's Dec–Apr cycle has
   *rising* light. The paper's equal-increment contract is anti-matched to a decelerating season,
   which drives the early-surplus / late-shortfall pattern the results show.
