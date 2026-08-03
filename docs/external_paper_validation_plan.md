# Validating an external two-layer stochastic MPC paper on this platform

Source: `studies/Two_layer_stochastic_model_predictive_control_for_greenhouse_under_off_take_agreements_and_weather_uncertainty.zip` — a LaTeX manuscript (Elsevier `cas-dc`), not code.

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
