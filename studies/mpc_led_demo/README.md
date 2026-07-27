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
mode                realized_margin   committed light (first weeks)
open_loop                    +1.244    [120, 120, 120, 120, 120, 34]
deterministic_mpc            +1.272    [120, 120, 120, 120,  90,  0]
stochastic_mpc               +1.073    [120, 120, 120, 120, 120,  0]
value_of_feedback           (stochastic_mpc − open_loop)            = −0.171
value_of_stochastic_in_loop (stochastic_mpc − deterministic_mpc)    = −0.199
```

**How to read this — a single path decides almost nothing:**

- **All modes meet the contract** (no shortfall) on this realized season, and all three land
  within ±0.2 of each other — on one benign (sunny) season the three strategies are nearly
  indistinguishable.
- **The stochastic hedge is wasted on this particular path.** It keeps committing light against
  cloudy scenarios that never materialize, so it spends a little more than the deterministic
  re-planner and ends marginally lower. It is paying insurance this season didn't need.
- **The lesson:** neither the value of feedback nor the value of stochastic control can be judged
  on one realized path — these single-path differences are noise-level. The expectation over many
  paths is the meaningful measurement; see the Monte Carlo below.

> **Correction (2026-07-27).** An earlier version of this README reported `deterministic_mpc
> +2.48` vs `open_loop +1.50` and concluded that feedback pays "~66 %" on this single path. That
> gap was an **artifact of LP degeneracy**: the light *timing* was unidentified, so the open-loop
> plan and the MPC re-plans were handed different (equally optimal) schedules by the solver, and
> the comparison measured the solver's arbitrary tie-break rather than feedback. With the
> tie-break now declared and the solver pinned (see
> [`../plan_led_demo/README.md`](../plan_led_demo/README.md)), all modes are compared on the same
> footing and the single-path gap essentially vanishes. The Monte Carlo results below were
> re-measured after the fix and **do** hold.

## Monte Carlo over realized paths (`n_realized_paths > 1`)

One path cannot fairly judge stochastic value. With `n_realized_paths > 1` the study also runs a
fast **Monte Carlo sweep**: the macro surrogate as a cheap deterministic plant, executed over M
realized weather paths sampled from the planner's own model (a distinct "truth" seed), each
scored on its realized margin. This is the expectation-over-futures lens.

### Worked example — 40 realized paths (this study's actual `monte_carlo` block)

```
mode                mean    std    worst
open_loop           3.591   1.10   0.464
deterministic_mpc   4.178   1.40   0.966
stochastic_mpc      4.067   1.16   1.207
value_of_feedback        (E[stochastic_mpc − open_loop])          = +0.476  (~13 %)
value_of_stochastic_loop (E[stochastic_mpc − deterministic_mpc])  = −0.111  (win-rate 0.35)
```

Paired across the same 40 paths (common random numbers), the standard error of these differences
is ≈ 0.056 — so the feedback effect is ~8σ (solid) while the stochastic-vs-deterministic
difference is ~2σ (small but consistently negative).

**How to read it — the honest, nuanced result:**

- **Feedback clearly pays in expectation.** `E[stochastic_mpc − open_loop] = +0.48` (~13 %):
  re-planning from the realized state beats committing once, averaged over paths. This is the
  robust win — and, unlike the single-path number, it survived the degeneracy fix.
- **Under a risk-neutral objective, stochastic ≈ deterministic in the *mean*.**
  `E[stochastic − deterministic] = −0.11` with a 0.35 win-rate — a statistical wash, even
  slightly negative. Averaged over many futures, *hedging does not raise the expected margin
  here* — the shortfall penalty does not bite hard enough in enough paths.
- **But the stochastic hedge buys *risk reduction*.** Its **worst-case margin is better**
  (1.21 vs the deterministic 0.97) and its **variance is lower** (std 1.16 vs 1.40). The hedge
  trades a sliver of mean for a materially safer tail.
- **The tentative lesson:** on the surrogate plant, the value of stochastic control looks like
  **downside protection rather than expected-margin gain** — and a *risk-neutral* objective
  structurally cannot reward that, which is the usual motivation for a **risk-averse CVaR
  objective**.
  > ⚠️ **This tail advantage does not replicate on the full-physics plant** (see the physics
  > Monte Carlo below, where the stochastic worst case is *worse*: −3.29 vs −3.02). Treat the
  > CVaR motivation as suggested by the surrogate and **not yet confirmed** on the plant.

## Full-physics Monte Carlo (`n_physics_paths > 0`)

The macro sweep above is cheap because its "plant" *is* the planner's own linear surrogate — so it
cannot see plant–model mismatch. With `n_physics_paths > 0` the study additionally runs the three
modes over realized paths with the **full simulator**, one path per process
(`ProcessPoolExecutor`, 16 workers ≈ 10 min). Each sampled path is materialised as real weather by
perturbing the measured season (per-day temperature offset + irradiance scale), and the paths are
**the first N of the same draw the macro sweep uses**, so the two are directly comparable.

### Worked example — 16 physics paths

```
mode                mean     std     worst
open_loop          -0.417   1.856   -4.016
deterministic_mpc  +0.382   1.306   -3.018
stochastic_mpc     +0.395   1.337   -3.288
value_of_feedback        (E[stochastic_mpc − open_loop])          = +0.812  (se 0.403, ~2σ)
value_of_stochastic_loop (E[stochastic_mpc − deterministic_mpc])  = +0.013  (se 0.047, ~0σ)
surrogate_bias (macro − physics):  open_loop +4.01, determ +3.80, stochastic +3.67
```

**What the physics adds — and what it overturns:**

- **The surrogate is optimistic by ≈ +3.8 margin units.** Under the real plant the open-loop
  strategy is *loss-making* (−0.42), where the macro sweep reported +3.59. Absolute macro margins
  should not be read as profitability forecasts. The bias is nearly **uniform across modes**
  (+3.67…+4.01), which is why mode *comparisons* survive even though levels do not.
- **Feedback pays, and by more than the surrogate suggested** (+0.81 vs +0.48): the surrogate
  flattered the open-loop plan most, hiding part of the benefit of re-planning. Feedback also cuts
  the spread (std 1.86 → 1.31/1.34).
- **Stochastic vs deterministic remains a wash** (+0.013 ± 0.047) — consistent with the macro
  sweep's −0.11 ± 0.056: both are indistinguishable from zero under a risk-neutral objective.
- **The macro sweep's "stochastic protects the tail" claim does *not* replicate here.** Under the
  physics plant the worst case is **−3.29 for stochastic vs −3.02 for deterministic** — the tail
  advantage reverses. The CVaR motivation therefore rests on the surrogate result, not on the
  physics one, and should be treated as *unproven* until a risk-averse objective is actually
  measured on the plant.
- **Precision, stated honestly.** The physics paths are far noisier than the macro paths (paired
  se 0.40 vs 0.056 for the feedback difference — the plant–model mismatch adds variance), so 16
  paths resolve the feedback effect only at ~2σ and cannot resolve the stochastic-vs-deterministic
  difference at all. A prediction made from the macro sd (se ≈ 0.088 at n = 16) was **too
  optimistic by ~4.5×**. The 40-path macro sweep remains the high-precision estimate; the physics
  sweep is the realism check.

## Honest limitations

- **The Monte Carlo plant is the macro surrogate, not the physics.** The expectation over paths
  is fast because it runs the linear plant, so it measures stochastic value *under the planner's
  own model* (no plant-model mismatch). The `single_physics_path` block remains the physics
  realism check. Combining many paths *with* the full simulator is future work (too expensive).
- **Self-consistent paths.** Realized paths are drawn from the same model the planner believes,
  so this is best-case model calibration; robustness to a *mis-calibrated* belief is untested.
- **Fixed coefficients.** The surrogate is calibrated once; the loop corrects *state*, not the
  *model* (no in-loop re-calibration).
- **The committed schedule's *shape* follows a declared ε tie-break**, because the LP itself is
  indifferent to light timing (see [`../plan_led_demo/README.md`](../plan_led_demo/README.md)).
  Totals and margins are genuine optimisation results; the week-by-week placement is a modelling
  convention.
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
