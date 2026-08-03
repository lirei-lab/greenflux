# Study: two-layer stochastic SHMPC under off-take agreements — external replication

`type: stochastic_mpc` · project `greenlight_led_bleiswijk` · config [`study.json`](study.json)

This study **replicates an external manuscript's central comparison on this repository's
validated plant** and reports whether its headline number survives.

The source is an unpublished manuscript — *Two-layer stochastic model predictive control for
greenhouse under off-take agreements and weather uncertainty* — reviewed privately. It is the
authors' work, is **not part of this repository**, and nothing here reproduces its text, figures
or bibliography. Everything this study needs was read out of it once and recorded as numbers in
[`../../docs/internal/external_paper_case_study_parameters.md`](../../docs/internal/external_paper_case_study_parameters.md),
so the study stands and reproduces on its own. The implementation is written from the paper's
stated equations; nothing was ported from the authors' code, because the submission contained
none. See [`../../docs/internal/external_paper_validation_plan.md`](../../docs/internal/external_paper_validation_plan.md)
for the plan this executes, and [`../../docs/studies.md`](../../docs/studies.md) for the schema.

## What the paper claims

A two-layer hierarchical controller for a tomato greenhouse under an off-take contract: an upper
**shrinking-horizon** stochastic MPC choosing climate setpoints to minimise electricity, CO2 and
expected contractual penalties, and a lower receding-horizon MPC tracking them. Against a
**deterministic** SHMPC baseline over 150 out-of-sample weather realisations it reports
electricity **−13.93 %**, CO2 **−22.41 %**, penalties **−27.88 %** and total profit **+20.98 %**,
all with p < 0.001 and narrow, non-overlapping 95 % confidence intervals.

The formulation is sound. The energy and vapour balances are standard, the contract set and
cumulative yield target are cleanly defined, and mapping delivery days onto hourly indices is the
right way to join the two timescales. **The question this study asks is not whether the paper's
arithmetic is right — it is whether a metric of that kind survives a change of plant.**

## Why this repository is the place to ask

Every headline number in the paper is an **expected margin**: a cost mean over weather
realisations. That is precisely the class of metric that collapsed here.
[`../mpc_led_demo/README.md`](../mpc_led_demo/README.md) records `value_of_feedback` measured six
times while nine physics defects were fixed; it moved 0.47 units against an effect size of ~±0.2
until it reached statistical zero. The paper's Welch t-tests and confidence intervals do not
address this: they measure dispersion **across weather realisations with the plant held fixed**,
and say nothing about sensitivity to plant misspecification. A +20.98 % with a tight interval can
still evaporate when the plant changes.

## What was reimplemented

| paper | here |
|---|---|
| upper-layer shrinking-horizon stochastic MPC | `analysis/stochastic_planning` re-solved each regime over the remaining horizon |
| deterministic SHMPC baseline | the same planner handed the mean scenario (`deterministic_mpc`) |
| off-take schedule with cumulative targets `Y_d^target` | `economics.offtake_schedule` — contracts carry the **cumulative** target so a shrinking horizon cannot forget a missed obligation |
| asymmetric penalty `f_penalty,α` with dead band | `economics.offtake_settlement`, `settlement="cumulative_offtake"` in both the LP and the scorer |
| Monte Carlo over out-of-sample realisations | `monte_carlo_modes` (surrogate plant) and `mpc_physics_sweep` (full physics), paired on common random numbers |
| lower-layer RHMPC setpoint tracker | a PI heating actuator driving the full-physics simulator (see *Deviations*) |

The paper's plant is a lumped three-state balance — temperature, absolute humidity, CO2 — with
heating, solar, lamps, envelope, transpiration, ventilation and cover condensation. Every one of
those terms exists in `systems/greenhouse_unit.py`, which is a validated superset: 2.17 °C (LED)
and 2.34 °C (HPS) out-of-sample RMSE against measured Bleiswijk data.

## Deviations, and why

These are declared rather than buried: a replication that quietly changes the question answers a
different one.

| paper | here | why |
|---|---|---|
| 120-day cycle, 16 Dec 2019 – 14 Apr 2020 | 112 days of the GreenLight LED Bleiswijk winter season | the measured feed covers 112 days = 16 whole regimes |
| 9 deliveries from day 60 of 120 | 9 deliveries from day 56 of 112 | the same fraction of the cycle, aligned to the regime grid |
| `M_d` = 31.25 kg over 62.5 m² = 0.5 kg/m² per delivery | 0.045 kg/m² per delivery | this repository's crop state is a **dry-biomass proxy**, not fresh fruit weight. Sized from a measured ceiling — see *Sizing* |
| λ0 = 10 $/kg, λ_inf = 10, λ_sup = 2 | 95 / 95 / 19 | identical **ratios** (1.0 and 0.2); the level is set so resource cost is ~58 % of contract income, matching the paper's own balance |
| Time-of-Use electricity (0.55 peak / 0.05 off-peak) | flat 0.05 | the planning layer here runs at **daily** resolution and cannot see an intraday tariff. This removes the paper's load-shifting mechanism |
| planner re-solved every 24 h, hourly setpoints | re-solved every 7 days, piecewise-constant weekly regimes | the repository's planning layer commits weekly tactical setpoints (the tomato truss rhythm) |
| lower layer is an RHMPC tracking `x_ref` and `u_ref` | a PI heating actuator tracking the committed temperature | the paper's lower layer is **identical in both variants**, so it is a common tracking layer; the comparison is unaffected in kind, though not in magnitude |
| CO2 is an active lever | **inert** | the macro surrogate's `biomass_kg_per_co2_ppm` fits to exactly 0.0, because `_calibrate_macro` never varies CO2 between calibration runs. The paper's −22.41 % CO2 result is therefore **out of scope here** — see *Limitations* |
| 150 out-of-sample realisations | 150 on the surrogate plant, 16 on the full-physics plant | a full-physics path costs ~4 orders more; 16 is what is affordable, and its paired standard error is reported |

## Sizing the contract, on evidence

The plan that commissioned this work warns that a margin comparison is sensitive to the price
ratio — this repository already had one headline collapse from 105 % to 2–4 % when an unrealistic
contract-to-spot ratio was corrected. So the obligation was measured, not transplanted.

Cumulative production over this season, from the calibrated macro surrogate:

| lamps | season total (kg/m², dry proxy) | largest sustainable equal-increment schedule |
|---|---|---|
| none | 0.091 | 0.010 /delivery |
| 60 W | 0.313 | 0.035 /delivery |
| 120 W (capacity) | 0.463 | 0.051 /delivery |

The chosen **0.045 kg/m² per delivery (0.405 kg/m² total)** is **87 % of the measured ceiling**. It
needs ≈ 101 W of average supplemental light (84 % of installed capacity) and leaves only 13 %
headroom at the final delivery date, so a bad season produces genuine misses. That is the regime
the paper's own case study sits in: its perfect-foresight benchmark just meets the target and the
two MPC variants fall a few percent short.

**A first sizing was measured and rejected.** At 0.03 kg/m² per delivery (58 % of the ceiling) a
pilot run returned `delivery_shortfall_probability = 0` in nearly every cell — the obligation was
never missed, so the constraint-satisfaction comparison had no resolution at all, and the only
penalty still active was the *surplus* side. That is the opposite of the paper's regime, where
shortfall dominates. The target was raised on that evidence rather than left to produce a
comparison of zeroes.

| headroom at each delivery date, at full lamps | | | | | | | | |
|---|---|---|---|---|---|---|---|---|
| day 56 | 63 | 70 | 77 | 84 | 91 | 98 | 105 | 112 |
| 81 % | 66 % | 54 % | 44 % | 35 % | 28 % | 22 % | 17 % | **13 %** |

## Results

Run `results/20260803T173503Z/`, 150 surrogate-plant paths and 16 full-physics paths drawn from
the same seed (the physics paths are the first 16 of the same draw, so the two plants are compared
on **identical weather**). Margins in currency/m².

### This is not a reproduction, and must not be read as one

Before any number below: too much differs from the paper for these results to *reproduce* it.
Plant, crop model, season, contract scale, replanning cadence and lower-layer controller are all
different (see *Deviations*), and **two of those deviations delete the very mechanisms the paper
credits for its gain**:

- there is **no Time-of-Use tariff** here, and the paper's electricity saving comes largely from
  shifting load across an 11× peak/off-peak ratio;
- the **CO2 lever is inert**.

So the paper's −13.93 % electricity and −22.41 % CO2 claims are **not tested here at all**, and
the penalty claim is only partly comparable. What *is* tested is narrower: does "a stochastic
upper layer beats a deterministic one in expected margin" transfer to this plant?

### The gain does not transfer, and the two plants disagree on its sign

| | deterministic | stochastic | profit gain | paired `vos` |
|---|---|---|---|---|
| **surrogate plant** (n=150) | 13.517 | 13.459 | **−0.43 %** | −0.058 ± 0.019 (**−3.1 σ**) |
| **full-physics plant** (n=16) | 11.869 | 12.260 | **+3.29 %** | +0.390 ± 0.069 (**+5.6 σ**) |

**The controlled result is the second row against the first — not either row against the paper.**
Between the two rows nothing changes but the plant: same planner, same weather paths, same seeds,
same contract. The effect **flips sign with high confidence on both sides**, and the
`surrogate_bias` between them is 1.2–4.3 margin units, i.e. **the disagreement between plants is
3–10× the effect being measured**. That is a statement about this *class* of metric, established
inside one framework; it does not lean on the cross-framework comparison at all.

The cross-framework row (ours vs +20.98 %) is the weaker claim, and it is confounded by every
deviation listed above. It says the result does not transfer here. It does not say the paper is
wrong about its own greenhouse.

### The mechanism, for what the comparison is worth

| metric, stochastic vs deterministic | paper | surrogate | physics | comparable? |
|---|---|---|---|---|
| total profit | **+20.98 %** | −0.43 % | +3.29 % | partly |
| electricity cost | **−13.93 %** | +1.34 % | +1.72 % | **no — no ToU tariff here** |
| contractual penalty | **−27.88 %** | +4.56 % | +1.16 % | partly |
| total income | −1.54 % | +1.02 % | +1.46 % | partly |
| CO2 cost | −22.41 % | *(inert)* | *(inert)* | **no — lever unidentifiable** |

The paper attributes its gain to the stochastic planner issuing "more cautious setpoints", so it
spends less on electricity and CO2 and incurs smaller penalties. Here the stochastic plan spends
**more** electricity and pays **more** penalty; where it wins at all (physics plant) it wins by
producing and selling **more**, not by economising. On the two rows marked *no* this says nothing
about the paper — the mechanism was removed by our own deviations. On the others it says the
causal story does not carry over to this setting.

### The constraint-satisfaction version: the hopeful hypothesis is not confirmed

The plan that commissioned this work expected shortfall probability to be the durable metric — if
the margin gain shrank but the reliability gain held, the paper's conclusion would survive in a
stronger form. **It does not hold.**

| | P(shortfall per delivery) det → stoch | relative | P(any miss in a season) det → stoch | mean abs deviation (kg/m²) det / stoch |
|---|---|---|---|---|
| surrogate | 0.0815 → 0.0726 | **−10.9 %** | 0.593 → 0.533 | 0.0500 / 0.0526 |
| physics | 0.1111 → 0.1111 | **0.0 %** | 1.000 → 1.000 | 0.0516 / 0.0538 |

On the surrogate the reliability gain is real but modest; on the physics plant it is exactly zero.
Note also that the paper's own accuracy metric — mean absolute deviation from target — is
*marginally worse* for the stochastic plan on both plants (0.0526 vs 0.0500; 0.0538 vs 0.0516),
where the paper reports it clearly better (0.0376 vs 0.0539).

**Why the physics reliability figures are identical, and what it means.** On the full-physics
plant the *only* missed date is the final one, day 112, and both MPC variants miss it in **every
single season** — hence P = 1/9 exactly and a season-level probability of 1.0. The per-delivery
trace shows why:

```
day        56     63     70     77     84     91     98    105    112
target  0.045  0.090  0.135  0.180  0.225  0.270  0.315  0.360  0.405
stoch   0.163  0.186  0.220  0.247  0.271  0.297  0.314  0.353  0.380  <- MISS
        excess excess excess excess excess excess   ok     ok
lamps (W/week)  67  35  84  59  35  31   0   7  119 120 120 120 120 120 120 120
```

The planner idles the lamps in weeks 7–8 because its surrogate says it is comfortably ahead; the
physics plant then under-produces relative to that surrogate, and by the time the error is visible
the lamps are **saturated at 120 W for the final eight weeks** and cannot recover. Deterministic
and stochastic make the identical mistake, because **the error is in the model, not in the
representation of the uncertainty** — and a stochastic MPC hedges against weather, not against
model bias. This is the single most useful result on this page.

### Open-loop is the odd one out

| plant | open-loop margin | penalty | P(miss) |
|---|---|---|---|
| surrogate | 12.211 | 9.95 | 0.064 |
| physics | 7.950 | **17.69** | **0.000** |

On the physics plant the open-loop plan is the *only* one that never misses a delivery — it
commits high light up front and runs it — but it pays the worst margin by far, because the whole
of its 17.69 penalty is **surplus**, not shortfall: it overshoots the cumulative schedule at every
date and is discounted for it. Reliability and margin genuinely trade against each other here, and
which one a grower should buy is a decision the expected-margin framing cannot express.

## Limitations

- **The season's solar trend is the mirror image of the paper's.** This GreenLight season runs
  autumn into winter, with daily light integral **falling** from 9.72 to 6.56 mol/m²/day; the
  paper's 16 Dec – 14 Apr has light **rising** through the cycle. An equal-increment contract
  (constant `M_d`, as the paper specifies) fits a decelerating season badly, which is exactly the
  early-surplus / late-shortfall pattern seen above. A schedule shaped to the season would be
  kinder to every strategy, but it would no longer be the paper's contract.
- **The CO2 lever is inert.** `_calibrate_macro` never varies CO2 between calibration runs, so
  `biomass_kg_per_co2_ppm` is structurally unidentifiable and fits to exactly 0.0. Every mode
  reports `co2_cost = 0`. The paper's −22.41 % CO2 result is out of scope here, not refuted.
- **16 physics paths, not 150.** A full-physics path costs ~4 orders of magnitude more than a
  surrogate path. The paired standard error is reported so the precision is explicit, but the
  physics estimate is the coarser of the two.
- **No perfect-foresight benchmark.** The paper's third arm is not reproduced; `open_loop` is a
  commit-once baseline, not a perfect-information one.
- **No Time-of-Use tariff**, so the paper's load-shifting mechanism — which is where a good part
  of its electricity saving comes from — cannot appear here at all. This is the deviation most
  likely to explain the electricity-cost sign disagreement.
- **Dry-biomass proxy.** Yield is total plant dry biomass, not harvested fresh fruit; the paper's
  harvest index is folded into the price.
- Inherits the planning study's surrogate limitations (fixed coefficients, no in-loop
  re-calibration).

## An internal inconsistency in the paper, which needs none of this

The strongest objection to the manuscript does not come from this framework at all. It is
arithmetic on its own two tables.

Table 4 reports the detailed case study (the real winter, Dec 2019 – Apr 2020); Table 5 reports
the 150-realisation ensemble. Both are the **deterministic** strategy. Recovering the ensemble's
standard deviation from the published 95 % confidence intervals (`sd = (CI half-width / 1.96) ×
√150`) and asking where the case study falls inside it:

| metric ($/m²) | case study (Table 4) | ensemble mean (Table 5) | implied sd | **z** |
|---|---|---|---|---|
| electricity cost | 31.52 | 24.40 | 0.125 | **+57 σ** |
| CO2 cost | 2.04 | 1.74 | 0.025 | +12 σ |
| penalty | 4.17 | 1.65 | 0.222 | +11 σ |
| profit | 7.45 | 16.92 | 0.437 | **−22 σ** |

**The one season the paper simulates in detail lies 57 standard deviations outside the ensemble
its statistical validation is built on.** A centring bias (the ensemble sits on TMY, 2019/20 was a
hard winter) would explain an offset; it cannot explain 57 σ. What fails is the **variance**.

Stated as a spread: across 150 supposedly distinct weather realisations, the paper's electricity
cost varies by **0.51 %** and its profit by **2.6 %**. The same quantity over 150 paths here
varies by **18 %**. A heated, lit greenhouse over a 120-day winter whose electricity bill moves
half a percent between weather realisations is not credible.

Everything downstream inherits it. With `sd = 0.125` on a mean of 24.40, *any* difference is
p < 0.001. The Welch tests are not miscalculated — they are applied to a nearly deterministic
ensemble, so the narrow, non-overlapping confidence intervals the paper offers as evidence of
robustness are better read as evidence that the ensemble carries very little weather uncertainty.

A second, smaller point: §5.3 states the stochastic strategy "increased farmer profits by more
than **81.61 %**". That figure comes from the single case study — the −22 σ outlier. The
defensible number is the ensemble's +20.98 %.

## What this says about the paper

Nothing here impugns the manuscript's mathematics, and the effort should not be read as an attack.
The formulation is coherent, the contract model is cleanly stated, the two-layer decomposition is
well motivated, and the authors are candid where distributions overlap. Two findings stand:

1. **Internal** (above, and independent of this repository): the statistical validation rests on
   an ensemble whose spread is far too small to represent weather uncertainty, and which excludes
   the paper's own case study by a wide margin.
2. **External** (this study, and weaker because it is confounded): the claim does not transfer to
   this plant and this season — and, more usefully, **the same comparison flips sign on nothing
   but a change of plant**, so effect sizes of this magnitude are smaller than the sensitivity to
   how the plant is specified. Measuring dispersion across weather with the plant held fixed
   cannot detect that.

> **Superseded on this point (see [`../offtake_two_layer_agc/`](../offtake_two_layer_agc/)).**
> This page concluded from *one* study that the constraint-satisfaction hypothesis was not
> supported. A second study, on the paper's own season, makes the pattern directional: across all
> four plant × season cells the stochastic planner's shortfall probability is **never worse** than
> the deterministic one (−10.9 %, tie, −24.4 %, −100 %), while profit flips sign in both
> directions. The margin is the fragile metric; the miss rate is the durable one. The support
> rests on the two surrogate sweeps (1350 delivery events each) — the two physics cells carry too
> few shortfall events to weigh.

The constructive suggestion the plan hoped to make — *report shortfall probability alongside
expected penalty, because it is more robust* — is **supported once both studies are in**, though
not by this study alone. What the evidence supports overall: rebuild the ensemble from real
interannual variability (already held — Open-Meteo 2022–2025), check that the observed season
falls inside it, report the comparison on more than one plant, and report the miss rate next to
the expected penalty.

## Reproduce

```bash
uv run --extra simulation --extra planning \
  greenflux study run studies/offtake_two_layer/study.json
```

Implementation: `greenflux.studies.runners.run_stochastic_mpc_study` +
`greenflux.analysis.receding_horizon` (closed loop, `settlement="cumulative_offtake"`) +
`greenflux.analysis.stochastic_planning` (the per-regime LP) +
`greenflux.studies.mpc_physics_sweep` (the full-physics Monte Carlo).
