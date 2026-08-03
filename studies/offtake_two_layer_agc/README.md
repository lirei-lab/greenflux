# Study: the same off-take comparison, on the paper's own facility and season

`type: stochastic_mpc` · project `greenlight_led_bleiswijk` · config [`study.json`](study.json)

Companion to [`../offtake_two_layer/`](../offtake_two_layer/), which ran the external
manuscript's stochastic-vs-deterministic comparison on a GreenLight winter with **falling** light.
That was the largest declared deviation. This study closes it: it runs the **Autonomous Greenhouse
Challenge 2nd edition, Bleiswijk, Reference compartment, starting 2019-12-16 for 120 days** — the
manuscript's exact facility, exact transplant date, exact cycle length — with **daily** replanning
and its **literal** delivery dates (60, 67, … 116).

Together the two studies form a 2×2: **two seasons × two plants**, same planner, same contract
structure, common random numbers.

## What had to change to make the comparison meaningful

Three things, all documented in [`study.json`](study.json) metadata and none of them about the
paper:

1. **The planner's objective.** The off-take formulation minimises `resource cost + expected
   penalty` with **no revenue term**. This repository only had `maximise revenue − cost −
   penalty`. Under the profit objective, with surplus priced near the nominal rate, supplemental
   light outsells its own cost and is driven to saturation *regardless of the contract* — all
   three modes then commit identical plans and the comparison measures nothing. Added
   `objective: cost_and_penalty`.
2. **The calibration window.** `_calibrate_macro` runs from a fresh seedling; on a season whose
   daily light integral spans 2–60 mol/m²/day it measures a juvenile canopy that cannot exploit
   April light and extrapolates that slope over 120 days. At 7 days it fits
   `biomass_kg_per_light_mol = 5.59e-05` against the plant's measured **1.63e-04** (2.9×
   under-prediction); at 30 days, 9.52e-05 (1.71×). This study uses 30. **The underlying
   seedling-start defect is not fixed.**
3. **Contract sizing against the planner's belief**, not the plant's ceiling. The planner decides,
   so an obligation it believes infeasible makes it saturate exactly as a trivial one does.

Verified on the run below: the committed plans differ between modes, and the stochastic plan sits
at maximum light in **0 of 120** regimes (deterministic 5, open-loop 57). The modes are genuinely
discriminating. (`mode_divergence`, the diagnostic that reports this automatically, was added
after this run and is absent from its `result.json`; the check above was done by hand on the
committed light schedules.)

## Results

Run `results/20260803T225410Z/`, 150 surrogate-plant paths and 16 full-physics paths from the same
draw. Margins in currency/m².

### The gain flips sign again — and this time in the opposite direction

| study | season | surrogate plant | full-physics plant |
|---|---|---|---|
| [`offtake_two_layer`](../offtake_two_layer/) | GreenLight, **falling** light | −0.43 % (−3.1 σ) | **+3.29 % (+5.6 σ)** |
| **this study** | AGC, the paper's, **rising** light | **+3.36 % (+8.7 σ)** | −1.20 % (−2.4 σ) |
| the paper | AGC | — | +20.98 % (p < 0.001) |

**Four measurements, all statistically significant, and they contradict each other pairwise.**
Neither the plant nor the season fixes the sign; the two interact. Moving to the paper's own
season did not recover its result — it inverted the sign of the previous study's answer on *both*
plants. No cell approaches +20.98 %.

Detail, this study:

| mode | margin | sd | revenue | penalty | gas | electricity | P(miss) |
|---|---|---|---|---|---|---|---|
| **surrogate, n=150** | | | | | | | |
| open_loop | 14.290 | 5.998 | 37.382 | 8.429 | 0.152 | 14.511 | 0.116 |
| deterministic_mpc | 15.329 | 7.138 | 34.776 | 6.147 | 0.518 | 12.782 | 0.213 |
| stochastic_mpc | 15.845 | 6.747 | 34.958 | 5.835 | 0.376 | 12.902 | 0.161 |
| **full physics, n=16** | | | | | | | |
| open_loop | −9.540 | 4.289 | 68.190 | **61.496** | 1.722 | 14.511 | 0.000 |
| deterministic_mpc | 15.172 | 3.663 | 33.849 | 7.922 | 7.654 | 3.102 | 0.0069 |
| stochastic_mpc | 14.990 | 3.857 | 34.284 | 8.683 | 7.766 | 2.845 | 0.000 |

### The constraint-satisfaction metric behaves better than the margin

This is the finding that changes with the second study. Across all four cells:

| cell | P(miss) det → stoch | change | delivery events |
|---|---|---|---|
| study 1, surrogate | 0.0815 → 0.0726 | −10.9 % | 1350 |
| study 1, physics | 0.1111 → 0.1111 | tie | 144 |
| **this study, surrogate** | 0.2126 → 0.1607 | **−24.4 %** | 1350 |
| this study, physics | 0.0069 → 0.0000 | −100 % (1 event) | 144 |

**Shortfall probability never favours the deterministic plan in any of the four cells**, while
profit flips sign in both directions. On the two cells where the metric has real resolution — the
surrogate sweeps, 1350 delivery events each — the stochastic planner cuts the miss rate by 11 %
and 24 %. The 24 % is materially closer to the paper's −27.88 % penalty claim than any profit
number here is to its +20.98 %.

**This corrects what [`../offtake_two_layer/README.md`](../offtake_two_layer/README.md) concluded
from one study.** On study 1 alone the reliability gain read as −10.9 % / 0.0 % and the
constraint-satisfaction hypothesis was recorded as *not confirmed*. With the second study the
pattern is directional: the margin is the fragile metric and the miss rate is the durable one.
Stated with its limits — the two physics cells carry too few shortfall events (a tie and a single
event) to weigh much, so the support rests on the two surrogate sweeps.

### Open-loop is destroyed by the asymmetric contract

On the physics plant the committed-once plan produces **0.76 kg/m² against an obligation of
0.371**, and the surplus side of the contract charges it **61.5** — turning a positive margin into
−9.54. It never misses a delivery; it drowns in over-delivery. Its `surrogate_bias` is **23.8**
against 0.16–0.86 for the two re-planners: the surrogate never predicted the over-production
because it under-estimates the plant by 1.7×, and only feedback catches that.

### Feedback cuts lighting by three quarters

Electricity on the physics plant is **3.10 / 2.85** against **12.78 / 12.90** on the surrogate
plant, for the same modes. The planner commits light believing the surrogate's pessimistic yield;
on the real plant it then sees the banked biomass running ahead and stops lighting. That is the
receding horizon doing exactly what it is for, and it is worth more here than the choice between
stochastic and deterministic. Note this is also the one place where the electricity direction
matches the paper's: **−8.29 %** for the stochastic plan (paper: −13.93 %), on the physics plant
only.

## Limitations

Inherits every limitation of [`../offtake_two_layer/`](../offtake_two_layer/) except the season,
and adds:

- **Still not a reproduction.** No Time-of-Use tariff (the paper's electricity saving comes largely
  from an 11× peak/off-peak shift), the CO2 lever remains inert, the lower layer is a PI tracker
  rather than an RHMPC, and the plant is calibrated on GreenLight rather than on AGC measurements.
  The paper's electricity and CO2 claims are still not testable here.
- **The surrogate is 1.71× off on this season** even at a 30-day calibration window. Its structural
  cause — calibration from a seedling, applied to a mature canopy — is recorded but not fixed.
- **16 physics paths**, and the physics reliability cells carry almost no shortfall events, so they
  cannot carry weight.
- **The 2×2 is not a factorial experiment.** The two seasons also differ in contract quantity
  (re-sized against each season's measured ceiling) and calibration window, so season and those
  choices are confounded. What is clean within each study is the plant swap, which holds everything
  else fixed.

## Reproduce

```bash
uv run --extra simulation --extra planning \
  greenflux study run studies/offtake_two_layer_agc/study.json
```

Roughly 4 h: daily replanning means ~36 000 LP solves in the macro sweep alone.
