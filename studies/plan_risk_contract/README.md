# Study: Forward contracting under price risk (CVaR)


> **Re-measured 2026-07-29 on the corrected plant.** The figures below come from a re-run after
> nine physics defects were fixed (see `docs/internal/physics_audit_2026_07.md` and the commits it
> cites): a silently dropped condensation sink, a calibration profile that never reached the
> unit, air-node capacitances describing three different greenhouse heights, a balance
> decomposition that did not close, 8.6 %% of fixed carbon deleted at the leaf bound, a
> roof-vent area applied twice, a missing maintenance-respiration factor, an unshaded
> condensation cover and an orphaned dehumidifier latent heat. **The conclusions below are
> unchanged; the numbers moved.**

`type: stochastic_planning` · project `greenlight_led_bleiswijk` · config [`study.json`](study.json)

This study exists because a reviewer questioned a number, and the number turned out to be wrong.

## Why it exists: a price assumption that was carrying a conclusion

The other planning studies use `contract 80 / spot 10` — an **8× ratio that was tuned, not
derived**. Reality:

- Dutch vine tomato ≈ **€1.00–1.50/kg fresh** ([HortiDaily, Apr 2025](https://www.hortidaily.com/article/9513732/dutch-tomato-towers-above-with-peak-price-in-february/)),
  at ~5.5 % dry matter ⇒ **≈ €22 per kg dry matter**.
- Forward contracts trade **close to expected spot**. They buy *certainty*, not a premium — buyers
  contract for the same reason ("secure supply and reduce exposure to spot-market swings", as in
  Campbell's 2025 stake in La Regina; [Mordor](https://www.mordorintelligence.com/industry-reports/tomato-market)).
  Seasonal price swings reach 60 %.

Measured sensitivity of the headline that ratio was supporting:

| contract / spot | fractile | EVPI / RP |
|---|---|---|
| 80 / 10 (tuned) | p37 | **105 %** |
| 12 / 10 (+20 %) | p10 | 3.9 % |
| 11 / 10 (+10 %) | p6 | 2.1 % |
| 10 / 10 (no premium) | p0 | **0 %** |

So the earlier claim that *"better forecasting is worth ~15 %, more than better optimization"* was
an artifact of the inflated ratio, and is **withdrawn**.

## What the correction exposed

With a realistic (near-zero) premium, a risk-neutral grower **should not contract at all** — yet
growers contract extensively. The model could not reproduce that, for a structural reason: the
**sale price was deterministic**. With a known spot price, committing forward has no upside, only
shortfall risk. No objective — risk-neutral or otherwise — can explain forward contracting until
the price itself is uncertain.

This study therefore adds two things:

1. **A stochastic sale price** — `PlanningScenario.spot_price_per_kg`, drawn lognormally
   (`spot_price_sigma_log`), like the gas price.
2. **A CVaR objective** — `maximize (1−w)·E[margin] + w·CVaR_α(margin)`, in the
   Rockafellar–Uryasev LP form (`cvar_weight`, `cvar_alpha`; `w = 0` reproduces the risk-neutral
   behaviour exactly).

## The mechanism, isolated and pinned by a test

With the sale price the *only* uncertainty and the contract priced **~8 % below expected spot**
(the grower pays for certainty):

| objective | commits | mean margin | CVaR₂₀ |
|---|---|---|---|
| risk-neutral (`w=0`) | **0 %** | −0.368 | −0.572 |
| risk-averse (`w=0.2`) | **100 %** | −0.407 | −0.407 |

The risk-neutral grower **refuses the discount**; the risk-averse one **accepts it**, trading
expected margin for certainty. That is exactly what forward contracting is, and only the risk term
reproduces it. Pinned by `test_risk_aversion_explains_why_growers_contract_at_a_discount`.

## The full-study result — and it is not flattering

Running the whole 84-day winter horizon with these defensible prices:

```
status optimal | expected margin −6.316 | committed 0.0000 kg/m² | VSS 0.0100 | EVPI 1.259
```

- **The operation is loss-making.** At ~€22/kg dry matter this LED-lit, heated winter
  configuration does not cover its energy bill. That is a plausible real-world outcome for
  winter production without CHP or an energy contract — but it means these demo studies were
  previously profitable only because of the inflated produce price.
- **The grower commits nothing, even risk-averse.** In the full study the tail is dominated by
  *yield* risk (weather) and a punitive shortfall penalty (30 vs a contract price of 20), so CVaR
  pushes the commitment **down**, to zero. The price-certainty motive only dominates when yield is
  relatively certain — as in the isolated experiment above.

## Honest limitations

- **Dry matter is not saleable fruit.** The surrogate's "production" is *total plant dry biomass*
  (leaves + stem + fruit + buffer). Only roughly half is harvestable fruit, so pricing all of it at
  fruit prices still overstates revenue — the effective price per kg of total dry biomass would be
  nearer €11. This mismatch was previously hidden inside the tuned €80.
- Prices remain illustrative constants: no tariff feed, no volume–price elasticity, no option
  contracts, and the contract price/penalty pair is chosen, not observed.
- CVaR is applied to the planning objective only, not inside the MPC re-plan loop.
- One correction made while building this: an earlier reading suggested CVaR behaved *backwards*
  (worsening the tail). That was a measurement error — the hand-computed worst case omitted the
  stochastic gas cost. With full margins, CVaR trades mean for tail exactly as specified.

## Reproduce

```bash
uv run --extra simulation --extra planning \
  greenflux study run studies/plan_risk_contract/study.json
```

Set `cvar_weight: 0.0` to recover the risk-neutral objective, and see
[`../plan_contract_sizing/README.md`](../plan_contract_sizing/README.md) for the risk-neutral
newsvendor framing that this study supersedes on price realism.
