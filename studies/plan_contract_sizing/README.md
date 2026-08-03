# Study: Contract sizing as a first-stage decision (newsvendor)


> **Re-measured 2026-07-29 on the corrected plant.** The figures below come from a re-run after
> nine physics defects were fixed (see `docs/internal/physics_audit_2026_07.md` and the commits it
> cites): a silently dropped condensation sink, a calibration profile that never reached the
> unit, air-node capacitances describing three different greenhouse heights, a balance
> decomposition that did not close, 8.6 %% of fixed carbon deleted at the leaf bound, a
> roof-vent area applied twice, a missing maintenance-respiration factor, an unshaded
> condensation cover and an orphaned dehumidifier latent heat. **The conclusions below are
> unchanged; the numbers moved.**

`type: stochastic_planning` · project `greenlight_led_bleiswijk` · config [`study.json`](study.json)

Same greenhouse and horizon as [`../plan_led_demo`](../plan_led_demo/README.md), with one
difference that changes the character of the problem: **how much to sell forward is a decision**,
not an input. This is the decision a grower actually makes — commit volume to a buyer at a firm
price, or hold it for the spot market — and it is the textbook case where stochastic optimization
beats the mean forecast **with no risk aversion anywhere**.

> ⚠️ **Price caveat.** This study uses `contract 80 / spot 10` — an 8× ratio that was *tuned*, not
> derived. Realistic Dutch figures are ~€22/kg dry matter with forwards trading *close to* spot.
> The inflated ratio makes the margins here optimistic and was found to be carrying a headline
> conclusion (see [`../plan_risk_contract/README.md`](../plan_risk_contract/README.md)). The
> mechanisms demonstrated remain valid; the absolute economics do not.

## The mechanism

Commit `Q` before the season; deliver up to `Q` at contract price `p`; sell surplus at spot
`s < p`; pay `c` per unit short. For a yield distribution `F`:

```
margin(Q) = p·min(Q,h) + s·max(h−Q,0) − c·max(Q−h,0)
dE/dQ = (p−s)·P(h>Q) − c·P(h<Q) = 0
⇒  F(Q*) = (p − s) / (c + p − s)          ← the critical fractile
```

With this study's prices (`p=80`, `s=10`, `c=120`): `F(Q*) = 70/190 = 0.368`. **The optimum
commits the ~37th percentile of yield, not the mean.** A mean-forecast planner commits ≈ the
median and therefore over-commits systematically, paying penalties in every below-median season.
That gap is the value of stochastic optimization here, and it exists under a purely risk-neutral
objective.

In the config, `quantity_kg_m2` is reinterpreted as the **cap the buyer will take** (0.40) and the
grower chooses how much of it to commit.

## Validated against theory, not against another implementation

`test_committed_quantity_matches_the_newsvendor_fractile` pins the climate levers so that yield
varies only through the weather, then checks that the **empirical CDF at the committed quantity**
equals the closed-form fractile within one order statistic. It holds: across uncertainty widths
the optimizer commits at **p38** every time, while the mean-forecast plan commits at p45–p58.
This is the strongest validation in the study suite — it tests the *economics* of the formulation,
not just its arithmetic.

## Result (84-day horizon, 24 Monte Carlo scenarios)

```
status                       : optimal
committed contract quantity  : 0.2855 kg/m²   (cap 0.40 — the grower commits 71 % of what the buyer would take)
expected margin              : 9.100
RP 9.100   EEV 8.888   WS 10.391
VSS  0.212  (2.3 % of RP)          EVPI 1.291  (14 % of RP)
```

**How to read this — with an important correction to an earlier claim.**

- **The commitment is the story.** The plan sells forward 0.269 kg/m² of a possible 0.40, and the
  expected margin is 8.1 versus 3.7 in the fixed-contract study. Most of that difference is *not*
  stochastic value: it is simply that a grower allowed to size the contract sells a better volume
  than one handed a fixed 0.15 obligation.
- **VSS here is 2.5 %, and that is lower than the fixed-contract study's 32 % — which is not a
  contradiction.** When the contract is a hard obligation, getting the plan wrong is expensive, so
  the mean-forecast plan suffers badly and VSS is large. When the grower can *size* the
  commitment, the decision itself absorbs much of the risk, so the mean-forecast plan is less
  badly wrong. Sizing raises the *margin*; it does not maximise the *VSS statistic*.
- **EVPI (1.21, 15 %) is six times the VSS.** Knowing the season in advance is worth far more than
  optimizing better under the current uncertainty. For a grower that is the actionable ranking:
  **invest in forecasting before investing in solver sophistication.**

> **Correction.** Earlier notes in this repository suggested the case was "weakly stochastic
> because the contract is exogenous", citing a value of +0.19. That figure was
> `value_of_stochastic_in_loop` — the *closed-loop MPC* metric — not VSS. The planning VSS with a
> fixed contract was already substantial (1.195, ≈32 %). The two metrics answer different
> questions and were conflated; the contract-sizing decision is worth adding because it is
> realistic and lifts the margin, not because VSS was previously negligible.

## Honest limitations

- Risk-neutral throughout: this is expected-margin maximisation. No CVaR, by design.
- The contract **price is exogenous** — no negotiation, no volume-price elasticity, no option
  contracts. A real grower faces a menu, not a single cap.
- Yield comes from the linear macro surrogate, so `F` is the *surrogate's* distribution. The
  full-physics sweep in [`../mpc_led_demo`](../mpc_led_demo/README.md) remains the reality check,
  and the surrogate still carries ±0.55 of residual bias.
- The scenario ensemble's `temperature_season_sigma_c = 2.0` is, on the measured evidence in
  [`../cross_season_led_agc`](../cross_season_led_agc/README.md), too narrow — a wider spread
  would raise both VSS and EVPI.

## Reproduce

```bash
uv run --extra simulation --extra planning \
  greenflux study run studies/plan_contract_sizing/study.json
```

Set `optimize_contract_quantity: false` to recover the fixed-obligation behaviour of
[`../plan_led_demo`](../plan_led_demo/README.md).
