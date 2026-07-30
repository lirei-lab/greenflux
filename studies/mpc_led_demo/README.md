# Study: Stochastic MPC (LED demo)


> **STATUS 2026-07-30: this study's headline metric is a NEGATIVE result, measured six times.**
> `value_of_feedback` is now **+0.019 ± 0.149 — statistically zero**. The sequence across model
> fixes is +0.006 → +0.81 → −0.45 → −0.30 → +0.02 → +0.019, and the July 2026 physics corrections
> moved it 0.47 units against an effect size of ~±0.2. `value_of_stochastic_in_loop` fell from
> ~3σ to +0.087 ± 0.057 (~1.5σ); the claim that it is "the only control finding that survived
> every test" must not be repeated until re-established.
>
> Read this document as **evidence for the methodology conclusion**, not as a control finding.
> It is the strongest material in the repository for that argument, because the nine defects are
> named, the fixes are individually committed with tests, and the metric was re-measured after
> each. For a control result that survived, see `studies/humidity_chance_constraint/`.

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
open_loop                    +4.129    [26, 20, 50, 24, 18, 41]
deterministic_mpc            +3.755    [22, 30, 64, 22, 31, 24]
stochastic_mpc               +3.880    [26, 10, 38,  0,  0,  5]
value_of_feedback           (stochastic_mpc − open_loop)            = −0.249
value_of_stochastic_in_loop (stochastic_mpc − deterministic_mpc)    = +0.125
```

**How to read this — a single path decides almost nothing:**

- **All modes meet the contract** (no shortfall) on this realized season and land within ~0.4 of
  each other, with open-loop marginally ahead.
- **The lesson:** neither the value of feedback nor the value of stochastic control can be judged
  on one realized path — these single-path differences are within the spread the Monte Carlo
  reports. The expectation over many paths is the meaningful measurement; see below. (The
  direction here — open-loop ahead — does happen to match the 16-path physics sweep.)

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
open_loop           3.720   1.106  0.819
deterministic_mpc   3.841   1.246  0.715
stochastic_mpc      4.025   1.241  1.047
value_of_feedback        (E[stochastic_mpc − open_loop])          = +0.305
value_of_stochastic_loop (E[stochastic_mpc − deterministic_mpc])  = +0.185  (win-rate 0.85)
```

Paired across the same 40 paths (common random numbers), the standard error of these differences
is ≈ 0.06, so both effects are resolved on the surrogate plant.

**How to read it:**

- **Stochastic beats deterministic** (+0.185, win-rate 0.85) *and* has the better worst case
  (1.047 vs 0.715) — hedging helps both the mean and the tail here. Crucially, the physics sweep
  **agrees** on this one (+0.186): it is the most trustworthy finding on this page.
- **The surrogate says feedback pays** (+0.305) — but the full-physics sweep says the opposite
  (−0.447). When surrogate and plant disagree, **believe the plant**: see the physics section
  below.
- These macro numbers are themselves post-fix. Before the gas model was corrected they read
  3.591 / 4.178 / 4.067 with `value_of_stochastic = −0.111` (win-rate 0.35) — i.e. the *sign* of
  the stochastic effect flipped when the model was fixed.

## Full-physics Monte Carlo (`n_physics_paths > 0`)

The macro sweep above is cheap because its "plant" *is* the planner's own linear surrogate — so it
cannot see plant–model mismatch. With `n_physics_paths > 0` the study additionally runs the three
modes over realized paths with the **full simulator**, one path per process
(`ProcessPoolExecutor`, 16 workers ≈ 10 min). Each sampled path is materialised as real weather by
perturbing the measured season (per-day temperature offset + irradiance scale), and the paths are
**the first N of the same draw the macro sweep uses**, so the two are directly comparable.

### Worked example — 16 physics paths

```
mode                mean     std     worst      (macro mean, same paths)
open_loop          +2.980    4.001    -5.655      2.971
deterministic_mpc  +2.912    4.183    -6.527      3.228
stochastic_mpc     +2.999    4.266    -6.753      3.302
value_of_feedback        (E[stochastic_mpc − open_loop])          = +0.019  (se 0.149, ~0σ)
value_of_stochastic_loop (E[stochastic_mpc − deterministic_mpc])  = +0.087  (se 0.057, ~1.5σ)
surrogate_bias (macro − physics):  open_loop -0.01, determ +0.32, stochastic +0.30
```

**Sixth measurement, and it sharpens this study's own conclusion.** On the corrected plant
`value_of_feedback` is **+0.019 ± 0.149 — statistically zero**, where the previous run had it at
−0.447 at ~3σ. The sequence is now +0.006 → +0.81 → −0.45 → −0.30 → +0.02 → **+0.019**. Nine
physics fixes moved it 0.47 units, against an effect size of ~±0.2. That is exactly the thesis
recorded below: *model-specification error exceeds the effect under study.*

It also costs this repository its one durable control finding.
`value_of_stochastic_in_loop` drops from ~3σ to **+0.087 ± 0.057 (~1.5σ)** — still positive, no
longer clearly significant. The claim "the only control finding that survived every test" should
not be repeated without re-establishing it on more paths.

**What the physics sweep is for — and what it overturned:**

- **It measures how far the planner's model is from the plant.** `surrogate_bias` is now within
  ±0.55 margin units. It was **≈ +3.8** before the gas model was fixed (see below); that gap made
  the macro sweep's absolute numbers meaningless as profitability forecasts.
- **Feedback does *not* pay here.** `E[stochastic_mpc − open_loop] = −0.45 ± 0.14` (~3σ): on the
  real plant the **open-loop plan beats both re-planners**, and it also has the better worst case
  (+0.36 vs −1.5). The plausible mechanism: the MPC trims light once production is on track, but
  with the corrected model trimming light *forfeits lamp heating* and raises the gas bill — a
  trade-off the re-planner under-weights at the margin.
- **Stochastic now beats deterministic, consistently** (+0.186 ± 0.061, ~3σ) — and the macro sweep
  agrees closely (+0.185). This is the first result where surrogate and plant *concur*, which is
  itself evidence that the corrected model is more trustworthy.

> **Correction (2026-07-27, second).** An earlier version of this section reported
> `value_of_feedback = +0.81` and called receding-horizon feedback "the robust win". That was
> measured with the **broken gas model** (which ignored lamp heat and under-predicted heating by
> ~2×) and it **reverses** once the model is corrected. Together with the two earlier corrections
> on this page, the honest summary is that this case study's control conclusions are **sensitive
> to surrogate fidelity**, not robust: three headline findings have now changed sign as the model
> improved. Treat any single number here as provisional.

**Precision, stated honestly.** The physics paths are noisier than the macro paths (paired se
0.14 vs 0.056 for the feedback difference — plant–model mismatch adds variance), so 16 paths
resolve both effects at only ~3σ. An earlier prediction from the macro sd (se ≈ 0.088 at n = 16)
was **too optimistic**. The 40-path macro sweep remains the higher-precision estimate; the physics
sweep is the realism check — and, as shown above, realism is what changes the conclusions.

### The gas-model fix that made this comparable

The first physics sweep exposed a **+3.8 surrogate bias**. A week-by-week decomposition against
the plant localised it entirely in **heating**, not production (biomass totals agreed to 3 %):

| weeks | lamps | gas predicted | gas realized |
|---|---|---|---|
| 0–4 | 120 W | 1.7–3.7 | **0.000** — with lamps on, the boiler never fires |
| 5–11 | 0 W | 3.1–8.1 | 8.5–18.7 — the warm-window coefficient under-predicts ~2.4× |

Two structural defects, now fixed: the surrogate had **no term for lamp heat**, and its gas
coefficient was **calibrated on a single warm window**. The model now uses a per-day
`max(T − T_out − k·light, 0)` deficit with `k` *fitted* from simulator runs spanning lamp on/off
and warm/cold windows, and a double-counted boiler efficiency was removed. The fit recovers
`k = 0.106 °C per W/m²` (120 W of lamps ≈ **12.7 °C** of free lift — physically plausible for LED)
and a degree-day coefficient of `0.118` versus `0.058` from the warm window alone.

## What five model versions did to one number

`value_of_feedback` — the headline metric of this study — was measured five times as the model
improved. Each time a *model* defect was fixed, the number moved by more than the effect itself:

| model version | E[vof] (physics) | what changed |
|---|---|---|
| original | +0.006 (1 path) | — |
| after the LP degeneracy fix | **+0.81** | committed setpoints stopped depending on solver tie-breaks |
| after the gas-model fix | **−0.45** | lamp heat credited; heating no longer under-predicted 2× |
| with narrow-but-misplaced forecast | **−0.30** | near-term spread reduced, still centred on climatology |
| with the forecast centred on truth | **+0.02 ± 0.21** | the planner finally receives *information*, not just a narrow prior |

The final answer is **statistically zero**: with 16 physics paths we cannot resolve whether
receding-horizon feedback pays in this system. The macro surrogate still says +0.37, i.e. it
continues to flatter feedback relative to the plant.

**The finding is the sensitivity itself.** Model-specification error moved this metric by 0.3–1.2
units while the effect under study is ~±0.2. In this system, *the error in specifying the model is
larger than the effect the study set out to measure* — which is why every intermediate conclusion
in this repository's history had to be retracted. Any greenhouse control study reporting a benefit
of this magnitude without an equivalent model-fidelity audit should be read with caution.

## Honest limitations

- **The Monte Carlo plant is the macro surrogate, not the physics.** The expectation over paths
  is fast because it runs the linear plant, so it measures stochastic value *under the planner's
  own model* (no plant-model mismatch). The `single_physics_path` block remains the physics
  realism check. Combining many paths *with* the full simulator is future work (too expensive).
- **Self-consistent paths.** Realized paths are drawn from the same model the planner believes,
  so this is best-case model calibration; robustness to a *mis-calibrated* belief is untested.
- **Fixed coefficients.** The surrogate is calibrated once; the loop corrects *state*, not the
  *model* (no in-loop re-calibration).
- **The ε tie-break on light timing** is still declared (see
  [`../plan_led_demo/README.md`](../plan_led_demo/README.md)), but it is no longer load-bearing:
  now that lamps credit against heating, *when* light is applied changes the gas bill, so timing
  is economically identified rather than arbitrary.
- **`value_of_stochastic_in_loop` is not VSS.** This page's small numbers (~0.19) are the
  *closed-loop* value of keeping uncertainty inside the MPC re-plan. The *planning* VSS is a
  different, larger quantity (≈32 % with a fixed contract; see
  [`../plan_led_demo/README.md`](../plan_led_demo/README.md) and
  [`../plan_contract_sizing/README.md`](../plan_contract_sizing/README.md)). The two answer
  different questions and should not be quoted interchangeably.
- **Risk-neutral** objective. Note that the earlier argument for CVaR — "stochastic wins on the
  tail, and a risk-neutral objective cannot reward that" — **no longer holds as stated**: after
  the gas fix the stochastic plan wins on the *mean* as well (+0.19 on both plants), so its value
  is not confined to the tail. CVaR remains worth trying, but this study no longer supplies the
  motivating evidence.
- Inherits the planning study's surrogate/economics limitations (dry-biomass proxy, etc.).

## Reproduce

```bash
uv run --extra simulation --extra planning \
  greenflux study run studies/mpc_led_demo/study.json
```

Implementation: `greenflux.studies.runners.run_stochastic_mpc_study` +
`greenflux.analysis.receding_horizon` (the closed-loop driver) +
`greenflux.analysis.stochastic_planning` (the per-week LP with state offsets).
