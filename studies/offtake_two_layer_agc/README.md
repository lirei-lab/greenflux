# Study: the same off-take comparison on a rising-light winter (AGC Bleiswijk)

`type: stochastic_mpc` · project `greenlight_led_bleiswijk` · config [`study.json`](study.json)

## The question

Identical to [`../offtake_two_layer/`](../offtake_two_layer/): under a nine-delivery off-take
agreement with an asymmetric penalty, **does planning against an ensemble beat planning against its
mean, and by how much?** Three modes — `stochastic_mpc`, `deterministic_mpc`, and an `open_loop`
baseline that commits once and never re-plans — run on the same weather from the same seeds and are
scored on the trajectory the plant actually followed.

**What differs from the companion study is the season.** This one runs the Autonomous Greenhouse
Challenge 2nd edition compartment at Bleiswijk, 120 days from 2019-12-16, where the daily light
integral **rises** from about 3.4 to 36.3 mol/m²/day; the companion runs a winter where it falls.
Production model, objective, replanning cadence and path budget are held fixed, so the pair
isolates the season.

## How it works

See [`../offtake_two_layer/`](../offtake_two_layer/) for the method in full. In brief: a two-stage
LP per replan, committed setpoints as first stage and recourse per scenario, minimising **resource
cost plus expected penalty** with no revenue term; production from a **measured concave response**
fitted at study time from six constant lamp levels into one concave curve per day, anchored on the
realised state at each replan; a PI heating actuator tracking the committed temperature on the
full-physics simulator; and two Monte Carlo sweeps — the planner's own model as plant, and the full
simulator — paired on common random numbers.

## Configuration, and why

**Season and schedule.** 120 days from 2019-12-16, with deliveries on days 60, 67 … 116. None of
those is a multiple of seven, which is why the planner commits **one setpoint per day** rather than
per week.

**Contract.** Nine deliveries of **0.0732 kg/m²** (0.659 total), a 5 % tolerance band, a shortfall
penalty equal to the nominal price and a surplus penalty at a fifth of it.

That is **87 % of what the planner believes reachable** — the day-116 curve binds the largest
sustainable equal-increment schedule at 0.08414 kg/m². Because the response is *measured on the
plant*, the planner's belief (0.7573 kg/m² by day 116) equals the plant's actual capability, so
sizing against belief and against capability give the same answer.

**Path budget.** 60 surrogate paths, 24 full-physics paths. The surrogate sweep runs the planner's
own model as the plant, so its precision saturates early; the physics sweep carries the plant–model
mismatch and is where compute is better spent.

## Results

Run `results/20260806T022809Z/`.

| | deterministic | stochastic | adaptive_mpc | gain | paired `vos` | paired `vom` | win rate |
|---|---|---|---|---|---|---|---|
| surrogate plant (n=60) | 26.254 | 26.799 | 30.954 | **+2.08 %** | +0.545 ± 0.133 (+4.1 σ) | +3.429 ± 0.484 (+7.1 σ) | 0.65 |
| full physics (n=24) | 25.782 | 26.846 | 15.750 | **+4.13 %** | +1.064 ± 0.709 (+1.5 σ) | −6.777 ± 3.764 (−1.8 σ) | 0.75 |

Both plants agree in sign, and `surrogate_bias` is 0.47 / 1.12 / −0.05 — planner and plant no
longer disagree materially. Read honestly: the surrogate result is resolved, **the physics result
is not** (+1.5 σ on 24 paths). What both support is that the advantage is of order a few per cent.

**`paired vom` — value of multistage** (`adaptive_mpc` minus `stochastic_mpc`, from
`outputs/planning/offtake_two_layer_agc_replication.json`, R10). `adaptive_mpc` carries an affine
decision rule (`L=1` lookback, Phase 4) inside the LP; `stochastic_mpc` is the same two-stage
program the rest of this table measures. **The two plants disagree here, and not just in
resolution.** Surrogate resolves cleanly positive: **+12.5 %** of this run's own `stochastic_mpc`
baseline (t=7.08, p≈2e-9, 95 % CI excludes zero), `adaptive_mpc` beating on 53 of 60 paths (88 %).
Physics does **not** resolve: the point estimate is **−30.1 %** of baseline, but its 95 % CI
[−14.56, +1.01] (absolute margin units) **includes zero** — reported as **not distinguishable from
zero at n=24, MDE=11.01** — win rate 13 of 24 (54 %), close to a coin flip. This is *not* the same
as "no effect": see the concentration finding below.

**The physics arm's negative point estimate is concentrated in a minority of paths, not spread
evenly — a primary finding, not noise to smooth over.** Sorted, the 24 paired differences are
`[-77.12, -36.10, -34.21, -17.91, -7.94, -7.32, -2.24, -0.58, -0.24, -0.02, -0.01, 0.04, 0.51,
0.75, 0.93, 0.95, 1.04, 1.08, 1.41, 1.46, 2.08, 2.22, 2.86, 5.73]`. **Six of 24 paths (25 %)** carry
large negative differences (worst: `adaptive_mpc=−89.08` against `stochastic_mpc=−11.96`, a
difference of −77.12) summing to −180.61; every one of these rows reports `solve_status=optimal`
on **both** arms — this is not a solver artifact. The **remaining 18 paths (75 %) sum to +17.97**
(mean +0.998) — mildly positive, the same direction as the surrogate result. n=24 cannot say
whether this is a stable ~25 % tail-loss rate on this instance or noise around a smaller true rate;
that question is open, not resolved by this run.

**Two things do not carry over cleanly from the rest of this table and must not be spliced in by
subtraction**, exactly as for the companion study. (1) `adaptive_mpc`/`paired vom` were measured by
a *different* pipeline (`multistage_value`, `use_weather_process=True`) than `deterministic`/
`stochastic`/`paired vos` (`run_stochastic_mpc_study`, `use_weather_process=False`). `paired vom`'s
own matched `stochastic_mpc` baseline is **27.526 ± 0.819 (surrogate, n=60) / 22.527 ± 2.040
(physics, n=24)** — a different figure from the 26.799 / 26.846 in the `stochastic` column above
(about 3 % higher on surrogate, 16 % lower on physics); `adaptive_mpc − stochastic` computed off
this table's own printed columns does not reproduce `paired vom`. (2) `paired vom`'s `± se` uses
the **sample** sd (`statistics.stdev`);
`paired vos`'s uses the **population** sd (`statistics.pstdev`) — about 0.8 % different at n=60,
2.1 % at n=24.

**Mode divergence.** Surrogate: `adaptive_mpc` and `stochastic_mpc` committed a different
season-long plan on all 60 of 60 paths (100 %). This is a coarse whole-season, any-week boolean,
not a magnitude — see the companion study's own Results section for why a value near 100 % is
close to mechanically expected here and does not by itself say the differences are large on every
path. Not computable on physics — same process-pool limitation as the companion study.

**What this implies for the manuscript this facility and cycle are drawn from** (see *Where this
came from*, below): the manuscript's reported result was produced by a two-stage program, exactly
`stochastic_mpc` here. On the surrogate plant, `vom` says the two-stage restriction cost the
manuscript's own instance a further **+12.5 %**, resolved to 7.1 σ — the same direction as the
companion study's finding. **On physics, this run cannot say what the restriction cost the
manuscript's own instance**: the CI includes zero, so neither "the affine rule helps here" nor
"the affine rule is worthless here" is supported by this measurement. That is a genuinely
incomplete answer on this plant, not a resolved one, and it is reported as such rather than forced
toward either conclusion.

| plant | mode | margin | sd | worst | revenue | penalty | gas | electricity | P(miss) |
|---|---|---|---|---|---|---|---|---|---|
| surrogate | open_loop | 14.801 | 0.274 | 14.026 | 67.98 | 36.35 | 0.12 | 16.70 | 0.000 |
| | deterministic | 26.254 | 2.897 | 18.113 | 60.58 | 23.69 | 1.24 | 9.39 | 0.004 |
| | stochastic | 26.799 | 3.391 | 16.524 | 60.86 | 23.51 | 0.92 | 9.63 | 0.007 |
| | adaptive_mpc | 30.954 | 8.228 | 17.079 | — | — | — | — | — |
| physics | open_loop | 13.677 | 6.332 | −10.057 | 68.43 | 37.05 | 1.00 | 16.70 | 0.009 |
| | deterministic | 25.782 | 4.460 | 12.313 | 60.95 | 21.58 | 4.01 | 9.57 | 0.009 |
| | stochastic | 26.846 | 4.302 | 12.849 | 61.97 | 21.85 | 3.91 | 9.37 | 0.009 |
| | adaptive_mpc | 15.750 | 26.991 | −89.082 | — | — | — | — | — |

`adaptive_mpc`'s margin/sd/worst come from R10's own measurement
(`outputs/planning/offtake_two_layer_agc_replication.json`); its `—` cells are not zero, they are
**not captured by that measurement's row schema** (`multistage_value.PairedRow` records margin
only, no revenue/penalty/gas/electricity/P(miss) decomposition). Note the physics `sd` (26.991) and
`worst` (−89.082): both are dominated by the same concentrated tail-loss paths described above, not
a broad shift of the whole distribution.

The contract binds as intended: realised biomass lands at 0.660 and 0.664 against an obligation of
0.659, and misses occur but are rare.

**Re-planning dominates the choice of planner here.** `value_of_feedback` is **+12.0** on the
surrogate and **+13.2** on the physics, against a `value_of_stochastic_in_loop` of +0.5 to +1.1.
The open-loop plan commits 13 920 W·day of light against the re-planners' ~7 400, produces 0.744
against an obligation of 0.659, and pays 36–37 in penalty — almost all of it surplus. Committing a
season up front on a saturating plant systematically over-buys light.

**The reliability comparison says nothing here.** P(miss) goes 0.004 → 0.007 on the surrogate and
0.009 → 0.009 on the physics: 2 against 4 events out of 540, and 2 against 2 out of 216. No claim
survives those counts in either direction.

### Against the companion study

| | this study (rising light) | companion (falling light) |
|---|---|---|
| stochastic gain | +2.1 % / +4.1 % | +18.9 % / +25.9 % |
| `value_of_feedback` | +12.0 / +13.2 | +0.08 / −1.12 |
| `vom` (multistage gain, % of own baseline) | +12.5 % / −30.1 %† | +8.0 % / +12.0 % |

The same setup, an order of magnitude apart from the season alone — and re-planning goes from
dominant to worthless. The pair is **not factorial**: the horizons differ (120 against 112 days,
set by data coverage) and each contract is sized against its own season's ceiling, so the
obligations differ in kilograms. Everything else is held fixed.

**`vom` does not repeat `value_of_feedback`'s clean sign flip.** On the surrogate plant, `vom`
agrees in sign and rough order of magnitude across both seasons (+12.5 % here, +8.0 % on the
companion) — both well-powered, both positive. On physics, the two studies **diverge**, but this
study's own physics `vom` (marked † above) is not a proven loss: the point estimate is negative
(−30.1 %) but the 95 % CI includes zero — **not distinguishable from zero at this study's own
n=24** (MDE=11.01 against a point estimate of −6.78). The companion study's physics `vom` is a
clean, well-resolved win (+12.0 %, +3.8 σ). So the companion answers R10 cleanly on both plants;
this study answers it cleanly on the surrogate plant and returns an honest null on physics, driven
by six of 24 paths (25 %) carrying large negative outliers against 18 that do not — see this
study's own Results section, above, for the concentration detail.

### Configuration history

Four earlier configurations are superseded. What they got wrong is more instructive than what they
measured:

| run | configuration | why it was void |
|---|---|---|
| `20260803T225410Z` | linear production model | wrong in form: 45 % level error, 48–58 % path dependence |
| `20260805T173609Z` | concave planner, **linear macro plant** | the two used different production models, so the surrogate sweep measured a mismatch instead of the value of information |
| `20260805T203303Z` | macro plant fixed, **state leaked across modes** | `monte_carlo_modes` reuses one `step_week` across the three modes; the plant's banked light was never reset, starving every mode after the first — surrogate margins read −289 |
| all of the above | contract sized against the **linear** belief | correcting the production model moved the planner's belief from 0.426 to 0.757 kg/m², leaving the target slack: both modes overshot, nobody missed a delivery, and the whole penalty became surplus |

**Changing the production model invalidates the contract sizing.** The −54 % the third run reported
was an artefact of not re-sizing.

## Limitations

Shares every limitation of [`../offtake_two_layer/`](../offtake_two_layer/) — daily planning layer
with no time-of-use tariff, inert CO2 lever, path dependence measured but not solved, two-stage
program per replan, PI lower layer, dry-biomass yield proxy — and adds:

- **24 physics paths** resolve the margin difference only to +1.5 σ, and carry two shortfall events
  in total, so the reliability comparison is uninformative.
- **The plant is calibrated on the GreenLight season**, not on AGC measurements, even though the
  weather driving it is AGC's.

## Reproduce

```bash
uv run --extra simulation --extra planning \
  greenflux study run studies/offtake_two_layer_agc/study.json
```

About 4–5 h: daily replanning over 120 days means roughly 14 000 LP solves in the surrogate sweep,
plus the yield-response measurement (six full-horizon simulator runs, in parallel) and 24
full-physics paths. Implementation as for the companion study; schema in
[`../../docs/studies.md`](../../docs/studies.md).

## Where this came from

The facility, cycle length and delivery schedule are those of an unpublished manuscript on
two-layer stochastic MPC under off-take agreements, which reports a +20.98 % profit gain on exactly
this facility and cycle. **This study is not a replication of that work** — see *Limitations* for
what is not modelled. The parameters read out of the manuscript, and a separate assessment of the
manuscript itself, are kept in `docs/internal/`.
