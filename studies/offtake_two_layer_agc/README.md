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

| | deterministic | stochastic | gain | paired `vos` | win rate |
|---|---|---|---|---|---|
| surrogate plant (n=60) | 26.254 | 26.799 | **+2.08 %** | +0.545 ± 0.133 (+4.1 σ) | 0.65 |
| full physics (n=24) | 25.782 | 26.846 | **+4.13 %** | +1.064 ± 0.709 (+1.5 σ) | 0.75 |

Both plants agree in sign, and `surrogate_bias` is 0.47 / 1.12 / −0.05 — planner and plant no
longer disagree materially. Read honestly: the surrogate result is resolved, **the physics result
is not** (+1.5 σ on 24 paths). What both support is that the advantage is of order a few per cent.

| plant | mode | margin | sd | worst | revenue | penalty | gas | electricity | P(miss) |
|---|---|---|---|---|---|---|---|---|---|
| surrogate | open_loop | 14.801 | 0.274 | 14.026 | 67.98 | 36.35 | 0.12 | 16.70 | 0.000 |
| | deterministic | 26.254 | 2.897 | 18.113 | 60.58 | 23.69 | 1.24 | 9.39 | 0.004 |
| | stochastic | 26.799 | 3.391 | 16.524 | 60.86 | 23.51 | 0.92 | 9.63 | 0.007 |
| physics | open_loop | 13.677 | 6.332 | −10.057 | 68.43 | 37.05 | 1.00 | 16.70 | 0.009 |
| | deterministic | 25.782 | 4.460 | 12.313 | 60.95 | 21.58 | 4.01 | 9.57 | 0.009 |
| | stochastic | 26.846 | 4.302 | 12.849 | 61.97 | 21.85 | 3.91 | 9.37 | 0.009 |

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

The same setup, an order of magnitude apart from the season alone — and re-planning goes from
dominant to worthless. The pair is **not factorial**: the horizons differ (120 against 112 days,
set by data coverage) and each contract is sized against its own season's ceiling, so the
obligations differ in kilograms. Everything else is held fixed.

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
