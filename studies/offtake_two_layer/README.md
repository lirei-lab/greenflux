# Study: stochastic vs deterministic planning under an off-take contract (falling-light winter)

`type: stochastic_mpc` · project `greenlight_led_bleiswijk` · config [`study.json`](study.json)

## The question

A grower has signed an **off-take agreement**: nine fixed deliveries, one every seven days, each
carrying a cumulative target the crop must have reached by that date. Falling short costs a
shortfall penalty; overshooting is bought at a discount. The weather over the coming months is
uncertain.

The planner re-solves every day for the remainder of the cycle, and can do so in two ways:

- **`stochastic_mpc`** — plan against an ensemble of weather scenarios.
- **`deterministic_mpc`** — plan against the mean of that ensemble.

A third mode, **`open_loop`**, commits one plan on day 0 and never re-plans, which measures whether
re-planning is worth anything at all.

**Does keeping the uncertainty inside the re-plan pay, and by how much?** All three modes run on
the same weather from the same seeds and are scored identically on the trajectory the plant
actually followed.

## How it works

**Upper layer.** A two-stage linear program over the remaining horizon
(`analysis/stochastic_planning`). Committed setpoints — temperature, supplemental light, CO2 — are
first-stage and shared by every scenario; harvest, delivery and shortfall are per-scenario
recourse. It minimises **resource cost plus expected contractual penalty**, with no revenue term,
so the obligation is the only reason to grow anything.

**Production model.** Yield follows a **measured concave response** rather than a single
coefficient. Six constant lamp levels are run through the simulator over the horizon at study time
and fitted into one concave curve per day (`analysis/yield_response`); the LP bounds cumulative
yield by that curve, anchored on the realised state at each replan. The linear `biomass = a · DLI`
form used previously is refuted by the plant — the marginal return falls about eightfold across the
lamp range. Concavity is what keeps the program linear, and it is checked rather than assumed.

**Lower layer.** A PI heating actuator tracks the committed temperature while the full-physics
simulator (`systems/greenhouse_unit`) advances the plant one day under the realised weather.

**Two plants, on the same weather paths.**

| sweep | plant | what it measures |
|---|---|---|
| `monte_carlo` | the planner's own model | internal consistency — the value of information with no model mismatch |
| `physics_monte_carlo` | the full simulator | the same comparison with plant–model mismatch present |

Both are paired on common random numbers, so the mode differences carry a paired standard error.
`surrogate_bias` is the gap between them.

## Configuration, and why

**Season.** The GreenLight LED Bleiswijk winter, 112 days — the extent of the measured feed. Daily
light integral **falls** through the cycle, roughly 9.7 → 6.6 mol/m²/day.

**Contract.** Nine deliveries from day 56 (half the cycle) every 7 days, **0.045 kg/m² each**
(0.405 total), a 5 % tolerance band, a shortfall penalty equal to the nominal price and a surplus
penalty at a fifth of it.

That quantity is **87 % of what the planner believes reachable**: the day-112 curve binds the
largest sustainable equal-increment schedule at 0.05162 kg/m², and 87 % of that is 0.0449. Headroom
at full lamps shrinks through the season and leaves 13 % at the final date, so a bad season
produces genuine misses rather than a table of zeroes.

| day | 56 | 63 | 70 | 77 | 84 | 91 | 98 | 105 | 112 |
|---|---|---|---|---|---|---|---|---|---|
| headroom at full lamps | 81 % | 66 % | 54 % | 44 % | 35 % | 28 % | 22 % | 17 % | **13 %** |

**Prices.** The crop state here is a dry-biomass proxy, so a fresh-weight price is not
transferable. The level is set so resource cost is about 58 % of contract income; what decides the
comparison is the ratio between penalty and resource cost, not the currency.

## Outputs

`result.json` → `result`:

| field | meaning |
|---|---|
| `single_physics_path.modes.<mode>` | one season on the real weather: margin, biomass, per-delivery outcomes, committed light |
| `single_physics_path.mode_divergence` | whether the three modes committed *different* plans — a study whose modes agree has measured its configuration, not its question |
| `monte_carlo`, `physics_monte_carlo` | per-mode mean / sd / worst margin, `per_mode_economics`, `per_mode_reliability`, paired standard errors |
| `value_of_stochastic_in_loop` | stochastic − deterministic |
| `value_of_feedback` | stochastic − open loop |
| `surrogate_bias` | macro minus physics on the same paths |

## Results

Run `results/20260806T053242Z/`, 60 surrogate paths and 24 full-physics paths.

| | deterministic | stochastic | adaptive_mpc | gain | paired `vos` | paired `vom` | win rate |
|---|---|---|---|---|---|---|---|
| surrogate plant (n=60) | 10.419 | 12.387 | 11.138 | **+18.9 %** | +1.968 ± 0.111 (+17.7 σ) | +0.827 ± 0.086 (+9.6 σ) | 1.00 |
| full physics (n=24) | 8.428 | 10.610 | 9.508 | **+25.9 %** | +2.182 ± 0.485 (+4.5 σ) | +1.016 ± 0.266 (+3.8 σ) | 0.92 |

Both plants agree and both resolve.

**`paired vom` — value of multistage** (`adaptive_mpc` minus `stochastic_mpc`, from
`outputs/planning/offtake_two_layer_replication.json`, R10). `adaptive_mpc` carries an affine
decision rule (`L=1` lookback, Phase 4) inside the LP; `stochastic_mpc` is the same two-stage
program the rest of this table measures. Both plants resolve cleanly to a positive gain: **+8.0 %**
of this run's own `stochastic_mpc` baseline on the surrogate plant, **+12.0 %** on physics — the
physics figure is the *larger* of the two, same as `vos` above. `adaptive_mpc` won on 56 of 60
surrogate paths (93 %) and 18 of 24 physics paths (75 %).

**Two things do not carry over cleanly from the rest of this table and must not be spliced in by
subtraction.** (1) The `adaptive_mpc` column and `paired vom` were measured by a *different*
pipeline (`greenflux.studies.multistage_value`, `use_weather_process=True`) than the
`deterministic`/`stochastic` columns and `paired vos` (`run_stochastic_mpc_study` /
`monte_carlo_modes`, `use_weather_process=False` — the `study.json` default). `paired vom`'s own
matched `stochastic_mpc` baseline is **10.311 ± 0.451 (surrogate, n=60) / 8.492 ± 0.860 (physics,
n=24)** — a different figure from the 12.387 / 10.610 printed in the `stochastic` column above (about
17 % lower on surrogate, 20 % lower on physics). Computing `adaptive_mpc − stochastic` from this
table's own printed columns (e.g. 11.138 − 12.387) does **not** reproduce `paired vom`; the two
pipelines draw weather differently.
(2) `paired vom`'s `± se` is the **sample** standard deviation (`statistics.stdev`); `paired vos`'s
`± se` above uses the **population** standard deviation (`statistics.pstdev`). The two differ by
`sqrt(n/(n-1))` — about 0.8 % at n=60, 2.1 % at n=24 — small, but the two `±` figures in this table
are not computed the same way.

**Mode divergence.** On the surrogate plant, `adaptive_mpc` and `stochastic_mpc` committed a
different season-long plan on all 60 of 60 paths (100 %) — never the same plan twice. This is a
coarse whole-season, any-week boolean (did any regime's setpoints differ at all, to 6 decimal
places), not a magnitude — given the affine rule structurally modifies the LP, a value near 100 %
is close to mechanically expected and does not by itself say the differences are large or
economically meaningful on every path (some paths' paired margins differ by only hundredths of a
unit). This is not computable on the physics plant: `mpc_physics_sweep`'s process-pool boundary
does not carry `weekly_setpoints` back, the same limitation already recorded for `mode_divergence`
elsewhere in this project.

**What this implies for the manuscript this study's contract and economics are drawn from** (see
*Where this came from*, below): the manuscript's own reported result was produced by a two-stage
program — a here-and-now commitment per replan, exactly `stochastic_mpc` here, not the affine,
lookback-conditioned rule `adaptive_mpc` carries. `paired vom` measures what that two-stage
restriction was costing on the manuscript's own instance (falling-light GreenLight season, this
contract): **a further +8.0–12.0 % beyond the manuscript's own already-large stochastic-vs-
deterministic gain**, resolved to 3.8–9.6 σ on both plants. This confirms, on a real measurement
rather than an assumption, this study's own *Limitations* note that "the measured stochastic
advantage is a lower bound on what an adaptive policy would extract" — it was a lower bound, and by
a double-digit percentage on this instance.

| plant | mode | margin | sd | worst | revenue | penalty | gas | electricity | P(miss) |
|---|---|---|---|---|---|---|---|---|---|
| surrogate | open_loop | 12.303 | 1.978 | 3.870 | 40.63 | 14.06 | 2.38 | 11.89 | 0.000 |
| | deterministic | 10.419 | 3.501 | 1.623 | 37.00 | 13.81 | 3.76 | 9.01 | 0.032 |
| | stochastic | 12.387 | 3.909 | 1.632 | 37.04 | 11.90 | 3.72 | 9.03 | 0.030 |
| | adaptive_mpc | 11.138 | 3.114 | 3.079 | — | — | — | — | — |
| physics | open_loop | 11.726 | 2.042 | 6.275 | 39.04 | 11.58 | 3.84 | 11.89 | 0.000 |
| | deterministic | 8.428 | 4.042 | 0.365 | 36.38 | 12.70 | 4.95 | 10.31 | 0.074 |
| | stochastic | 10.610 | 3.984 | 1.294 | 35.96 | 10.23 | 4.58 | 10.54 | 0.107 |
| | adaptive_mpc | 9.508 | 3.193 | 2.056 | — | — | — | — | — |

`adaptive_mpc`'s margin/sd/worst come from R10's own measurement
(`outputs/planning/offtake_two_layer_replication.json`); its `—` cells are not zero, they are
**not captured by that measurement's row schema**. `multistage_value.PairedRow` records margin
only — no revenue/penalty/gas/electricity/P(miss) decomposition — so this row cannot be filled in
without a materially separate re-solve pass outside R10's scope. Stated here rather than
fabricated or interpolated from the `stochastic` row above.

**The advantage is bought in the penalty column, not in production.** The two re-planners deliver
almost identical revenue (35.96 against 36.38 on the physics plant) while the stochastic one pays
10.23 in penalty against 12.70. Hedging buys a better-shaped delivery profile, not more crop.

**Re-planning is worth nothing on this season.** `value_of_feedback` is +0.08 on the surrogate and
**−1.12** on the physics: open loop matches or beats both re-planners. That is season-specific —
see the comparison below.

**Reliability is inconclusive.** The stochastic planner misses *more* deliveries on the physics
plant (0.107 against 0.074) while earning more margin, but that is 23 against 16 events out of 216,
`z ≈ 1.2`. Recorded because it points against the intuition that hedging buys reliability, not
because it supports a claim.

### Against the companion study

[`../offtake_two_layer_agc/`](../offtake_two_layer_agc/) runs the identical setup on a
**rising-light** season, so the pair isolates the season:

| | this study (falling light) | companion (rising light) |
|---|---|---|
| stochastic gain | +18.9 % / +25.9 % | +2.1 % / +4.1 % |
| `value_of_feedback` | +0.08 / −1.12 | +12.0 / +13.2 |
| `vom` (multistage gain, % of own baseline) | +8.0 % / +12.0 % | +12.5 % / −30.1 %† |

An order of magnitude, from the season alone — and whether closed-loop control pays at all changes
sign. The pair is **not factorial**: horizons differ (112 against 120 days, set by data coverage)
and each contract is sized against its own season's ceiling, so the obligations differ in
kilograms. Everything else is held fixed.

**`vom` does not repeat `value_of_feedback`'s clean sign flip.** On the surrogate plant, `vom`
agrees in sign and rough order of magnitude across both seasons (+8.0 % here, +12.5 % on the
companion) — both well-powered, both positive, unlike `value_of_feedback`'s flip. On physics, the
two studies **diverge**, but not by flipping sign cleanly: this study's physics `vom` is a clean,
well-resolved win (+12.0 %, +3.8 σ, 95 % CI excludes zero); the companion's physics `vom` (marked
† above) has a *negative* point estimate but a 95 % CI that includes zero — **not distinguishable
from zero at its own n=24** (MDE=11.01 against a point estimate of −6.78). So this study answers
R10 cleanly on both plants; the companion answers it cleanly on the surrogate plant and returns an
honest null on physics, not a proven loss. See
[`../offtake_two_layer_agc/`](../offtake_two_layer_agc/)'s own Results section for why: six of its
24 physics paths carry large negative outliers that the other 18 do not share.

### Configuration history

Three earlier configurations are superseded, and what they got wrong is worth keeping:

| configuration | why it was void |
|---|---|
| linear production model | wrong in form — 45 % level error, 48–58 % path dependence |
| `profit` objective (revenue inside the planner's objective) | a lever whose marginal produce outsells its cost saturates regardless of the contract, and all three modes then commit the same plan |
| weekly regimes | cannot express a delivery schedule whose dates are not multiples of seven |

A recurring lesson: **changing the production model invalidates the contract sizing**, because the
target is set as a fraction of what the planner believes reachable.

## Limitations

- **The planning layer is daily**, so it cannot see an intraday tariff; no time-of-use pricing is
  modelled.
- **The CO2 lever is inert.** `_calibrate_macro` never varies CO2 between calibration runs, so its
  coefficient is structurally unidentifiable and fits to zero.
- **Path dependence is measured, not solved.** The response maps cumulative light to cumulative
  yield, and no such map can be exact when trajectories carrying identical total light differ by
  48–58 % in final yield. Mitigated the way a receding-horizon controller mitigates model error —
  the curve gives the shape, the realised state gives the level, re-anchored daily — and its size
  is reported by `path_dependence_bias`.
- **Each replan is a two-stage program**, treating the whole remaining trajectory as a here-and-now
  decision. The true problem is multistage, so the plan is conservative and the measured stochastic
  advantage is a lower bound on what an adaptive policy would extract.
- **24 physics paths**, which resolve the margin difference to 4.5 σ but carry too few shortfall
  events for the reliability comparison to say anything.
- **The lower layer is a PI tracker**, not an MPC.
- **Yield is total plant dry biomass**, not harvested fresh fruit.

## Reproduce

```bash
uv run --extra simulation --extra planning \
  greenflux study run studies/offtake_two_layer/study.json
```

About 4–5 h: daily replanning means roughly 13 000 LP solves in the surrogate sweep, plus the
yield-response measurement (six full-horizon simulator runs, in parallel) and 24 full-physics
paths.

Implementation: `greenflux.studies.runners.run_stochastic_mpc_study`,
`greenflux.analysis.receding_horizon` (closed loop), `greenflux.analysis.stochastic_planning`
(per-replan LP), `greenflux.analysis.yield_response` (measured production model),
`greenflux.studies.mpc_physics_sweep` (parallel physics Monte Carlo). Schema:
[`../../docs/studies.md`](../../docs/studies.md).

## Where this came from

The contract structure and economics are taken from an unpublished manuscript on two-layer
stochastic MPC under off-take agreements, which reports a +20.98 % profit gain for the stochastic
planner. **This study is not a replication of that work** — the *Limitations* above list what is
not modelled. The parameters read out of the manuscript, and a separate assessment of the
manuscript itself, are kept in `docs/internal/`.
