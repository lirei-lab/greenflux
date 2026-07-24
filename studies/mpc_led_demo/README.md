# Study: Stochastic MPC (LED demo)

`type: stochastic_mpc` · project `greenlight_led_bleiswijk` · config [`study.json`](study.json)

This study answers a **control** question: *does re-planning every week from the realized state
(closed loop) beat committing the whole plan up front (open loop) — and does keeping the
uncertainty inside the loop beat re-planning on the mean forecast?* It is the receding-horizon,
closed-loop counterpart of [`plan_led_demo`](../plan_led_demo/README.md)'s open-loop two-stage
plan — the principled next step flagged by the two-time-scale / MPC literature
([van Henten & Bontsema](https://www.sciencedirect.com/science/article/pii/S1474667017486502);
[Svensen et al. 2024, CC-MPC](https://edepot.wur.nl/646861)).

For the schema and how to run any study, see [../../docs/studies.md](../../docs/studies.md).

## What it does

The **planner** is the linear macro surrogate (same calibration as the planning study); the
**plant** is the full-physics GreenFlux simulator advancing under the *real* GreenLight LED
weather path. The surrogate is imperfect (see the planning study's validation gap) — closing the
loop is what corrects that mismatch.

**Receding-horizon loop** (per week `k`, MPC modes):

1. Sample scenarios for the *remaining* weeks `[k..N]` (stochastic) or take their mean
   (deterministic).
2. Solve the two-stage LP for the remaining horizon, seeded with the **realized state so far**
   (`initial_biomass_kg_m2`, `initial_degree_days`) and the remaining contract.
3. Commit the **first** week's setpoints; run the full simulator one week under the real weather
   from the carried crop state; measure actual biomass gained + gas.
4. Advance, re-measure, repeat.

**Three modes** are executed against the same real weather path and scored identically on the
**realized** (plant) trajectory:

- `open_loop` — solve once at week 0, apply the whole 12-week schedule without re-planning.
- `stochastic_mpc` — re-plan each week over the scenario ensemble.
- `deterministic_mpc` — re-plan each week on the mean scenario.

## Outputs

`result.json` → `result` block:

| Field | Meaning |
|---|---|
| `modes.<mode>.realized_margin` | Realized margin (currency/m²) scored on the plant trajectory. |
| `modes.<mode>.realized_biomass_kg_m2`, `shortfall_kg_m2`, `weekly_light_w_m2` | Realized production, contract shortfall, and the committed weekly light. |
| `value_of_feedback` | `stochastic_mpc − open_loop` — the gain from receding-horizon feedback. |
| `value_of_stochastic_in_loop` | `stochastic_mpc − deterministic_mpc` — the gain from keeping uncertainty in the loop. |

### Worked example (this study's actual output)

```
mode                realized_margin   biomass   note
open_loop                    +1.50     0.199    front-loads the committed 120 W light schedule
deterministic_mpc            +2.48     0.155    feedback trims light once production is on track
stochastic_mpc               +1.50     0.152    re-hedges each week against cloudy scenarios
value_of_feedback           (stochastic_mpc − open_loop)            = +0.01
value_of_stochastic_in_loop (stochastic_mpc − deterministic_mpc)    = −0.98
```

**How to read this — an honest, instructive result:**

- **All modes meet the contract** (no shortfall) on this realized season.
- **Feedback is valuable.** The `deterministic_mpc` beats the open-loop plan by ~1.0 (~66 %):
  once it *sees* production coming in on track, it trims the supplemental light the open-loop
  plan had front-loaded. Closing the loop pays.
- **On this single, benign (sunny) realized path, the stochastic hedge is wasted.** The
  `stochastic_mpc` keeps committing extra light against cloudy scenarios that never materialize on
  the one real season, so it spends more than the `deterministic_mpc` and *underperforms* it
  (`value_of_stochastic_in_loop < 0`). It is paying insurance the realized weather didn't need.
- **The lesson:** the value of *stochastic* control cannot be judged on one path. On a lucky
  path, not hedging wins; over *many* realized paths, the picture changes — see the Monte Carlo
  below. The positive `deterministic_mpc − open_loop` gap is the robust single-path takeaway:
  receding-horizon feedback is the clear win.

## Monte Carlo over realized paths (`n_realized_paths > 1`)

One path cannot fairly judge stochastic value. With `n_realized_paths > 1` the study also runs a
fast **Monte Carlo sweep**: the macro surrogate as a cheap deterministic plant, executed over M
realized weather paths sampled from the planner's own model (a distinct "truth" seed), each
scored on its realized margin. This is the expectation-over-futures lens.

### Worked example — 40 realized paths (this study's actual `monte_carlo` block)

```
mode                mean    std    worst
open_loop           3.59    1.10   0.46
deterministic_mpc   4.29    1.40   0.97
stochastic_mpc      4.14    1.16   1.27
value_of_feedback        (E[stochastic_mpc − open_loop])          = +0.55   (~15 %)
value_of_stochastic_loop (E[stochastic_mpc − deterministic_mpc])  = −0.15   (win-rate 0.40)
```

**How to read it — the honest, nuanced result:**

- **Feedback clearly pays in expectation.** `E[stochastic_mpc − open_loop] = +0.55` (~15 %):
  re-planning from the realized state beats committing once, averaged over paths. This is the
  robust win.
- **Under a risk-neutral objective, stochastic ≈ deterministic in the *mean*.**
  `E[stochastic − deterministic] = −0.15` with a 0.40 win-rate — a statistical wash, even
  slightly negative. Averaged over many futures, *hedging does not raise the expected margin
  here* — the shortfall penalty does not bite hard enough in enough paths.
- **But the stochastic hedge buys *risk reduction*.** Its **worst-case margin is better**
  (1.27 vs the deterministic 0.97) and its **variance is lower** (std 1.16 vs 1.40). The hedge
  trades a sliver of mean for a materially safer tail.
- **The real lesson:** in this instance the value of stochastic control is **downside
  protection, not expected-margin gain** — and a *risk-neutral* objective (expected margin)
  structurally cannot reward it. That is precisely the motivation for a **risk-averse CVaR
  objective** (the deferred next step): CVaR optimizes the bad tail, where the stochastic plan
  already wins. The Monte Carlo also corrects the single-path story: the one-season
  `value_of_stochastic_in_loop = −0.98` was an unlucky draw; the expectation is −0.15, and the
  tail metrics show where the value actually lives.

## Honest limitations

- **The Monte Carlo plant is the macro surrogate, not the physics.** The expectation over paths
  is fast because it runs the linear plant, so it measures stochastic value *under the planner's
  own model* (no plant-model mismatch). The `single_physics_path` block remains the physics
  realism check. Combining many paths *with* the full simulator is future work (too expensive).
- **Self-consistent paths.** Realized paths are drawn from the same model the planner believes,
  so this is best-case model calibration; robustness to a *mis-calibrated* belief is untested.
- **Fixed coefficients.** The surrogate is calibrated once; the loop corrects *state*, not the
  *model* (no in-loop re-calibration).
- **Risk-neutral** objective — which, as the Monte Carlo shows, cannot reward the stochastic
  plan's downside protection; **CVaR** is the motivated next step.
- Inherits the planning study's surrogate/economics limitations (dry-biomass proxy, etc.).

## Reproduce

```bash
uv run --extra simulation --extra planning \
  greenflux study run studies/mpc_led_demo/study.json
```

Implementation: `greenflux.studies.runners.run_stochastic_mpc_study` +
`greenflux.analysis.receding_horizon` (the closed-loop driver) +
`greenflux.analysis.stochastic_planning` (the per-week LP with state offsets).
