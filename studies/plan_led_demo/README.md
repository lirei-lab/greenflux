# Study: Stochastic Optimal Planning (LED demo)


> **Re-measured 2026-07-29 on the corrected plant.** The figures below come from a re-run after
> nine physics defects were fixed (see `docs/internal/physics_audit_2026_07.md` and the commits it
> cites): a silently dropped condensation sink, a calibration profile that never reached the
> unit, air-node capacitances describing three different greenhouse heights, a balance
> decomposition that did not close, 8.6 %% of fixed carbon deleted at the leaf bound, a
> roof-vent area applied twice, a missing maintenance-respiration factor, an unshaded
> condensation cover and an orphaned dehumidifier latent heat. **The conclusions below are
> unchanged; the numbers moved.**

`type: stochastic_planning` · project `greenlight_led_bleiswijk` · config
[`study.json`](study.json)

This study answers a **tactical management question**: *given uncertain weather and gas
prices, what weekly climate plan fulfils my delivery contracts at the lowest expected cost?*
The decision is deliberately **high-level** — weekly management targets — and the greenhouse's
low-level control just tracks them. It is the greenhouse equivalent of a production/operations
plan under uncertainty.

For the schema and how to run any study, see [../../docs/studies.md](../../docs/studies.md).

---

> ⚠️ **Price caveat.** This study uses `contract 80 / spot 10` — an 8× ratio that was *tuned*, not
> derived. Realistic Dutch figures are ~€22/kg dry matter with forwards trading *close to* spot.
> The inflated ratio makes the margins here optimistic and was found to be carrying a headline
> conclusion (see [`../plan_risk_contract/README.md`](../plan_risk_contract/README.md)). The
> mechanisms demonstrated remain valid; the absolute economics do not.

## 1. Concepts and models

### The macro crop model (the decision model)

The optimizer does **not** reason about hourly thermodynamics. It uses a *macro* crop model
built on two agronomic aggregates, both of which are naturally **daily** quantities:

- **Degree-days (thermal time).** Development speed of a tomato crop is driven by accumulated
  temperature above a base (here `base_temperature_c = 10 °C`). More degree-days ⇒ faster
  maturation ⇒ a delivery can be met earlier. Degree-days govern **timing**.
- **Daily Light Integral (DLI) + CO₂.** Assimilation (biomass production) is driven by the
  daily light sum reaching the crop (solar + supplemental lamps) and CO₂ enrichment. These
  govern the **quantity** produced. The classic greenhouse rule of thumb is *1 % more light →
  ~0.7–1 % more yield* ([Marcelis et al., 2006](https://research.wur.nl/en/publications/improving-radiation-use-efficiency-in-greenhouse-production-syste/)),
  a relationship on the **daily** light integral.

Both relationships are calibrated to be *linear*, which is what makes the plan a small, exactly
solvable optimization instead of a search over a nonlinear simulator.

### Delivery contracts (the management objective)

We model a **marketing / forward contract**, the common instrument in fresh-produce supply:
a price, quantity and delivery schedule fixed *before* harvest, which removes the grower's
price and market-access uncertainty
([USDA ERS](https://www.ers.usda.gov/amber-waves/2019/july/marketing-and-production-contracts-are-widely-used-in-u-s-agriculture),
[NC State Extension](https://smallgrains.ces.ncsu.edu/news/grain-marketing-forward-price-contracts/)).
Two properties of real contracts drive the model:

- **The grower must fill the contract even on a production shortfall** — otherwise the buyer
  seeks damages ([Choices — Risk and Contracts by Vegetable Growers](https://www.choicesmagazine.org/choices-magazine/theme-articles/current-issues-in-agricultural-contracts/risk-and-the-use-of-contracts-by-vegetable-growers)).
  → unmet quantity is penalized (`shortfall_penalty_per_kg`, a linear proxy for damages).
- **The spot market buffers surplus/irregular volume** ([MDPI — options + spot](https://www.mdpi.com/2079-8954/12/5/150)).
  → harvest beyond contract is sold at a lower `spot_price`.

So each contract is `{quantity_kg_m2, due_day, price_per_kg, shortfall_penalty_per_kg}`
([economics.py](../../src/greenflux/analysis/economics.py) `contract_settlement`):
`revenue = price · min(delivered, quantity)`, `penalty = shortfall_penalty · max(quantity −
delivered, 0)`, plus `spot · surplus`. The plan trades **energy cost** against **contract
fulfilment**. *Simplifications:* the contract is a given input (not negotiated); no quality
premiums, transport, or perishability/storage limits (harvest can be held until its due day).

### Uncertainty — a Monte Carlo ensemble (what makes it *stochastic*)

The future is represented by **`n_scenarios` Monte Carlo draws** of the exogenous drivers, each
carrying uniform weight `1/N`. Because the draws *are* the distribution, the expectation is just
their average — no per-scenario probability is computed (this is the Monte Carlo /
sample-average-approximation estimator). Each scenario samples:

- **Temperature** — a per-scenario seasonal offset `N(0, σ_season)` plus a stationary **AR(1)**
  daily deviation (persistence `ρ`, marginal `σ_day`), giving realistic multi-day cold/warm
  spells rather than a flat season-wide shift.
- **Solar** — a per-scenario **seasonal scale** (lognormal, log-std `σ_solar_season`,
  correlated across the whole horizon → *cloudy vs sunny seasons*) times a per-day lognormal
  multiplier (relative std `σ_solar`, mean 1). The seasonal scale is what makes *cumulative*
  production differ between scenarios; per-day noise alone averages out over 84 days.
- **Gas price** — a per-scenario lognormal draw (mean `gas_price_mean`, log-std `σ_log`).

The day-to-day variability (`σ_day`, `σ_solar`) is **estimated from the project's own weather
dataset** (first-difference innovation scale); the seasonal-shift and price parameters
(`σ_season`, `σ_solar_season`, `gas_price_*`) are set in `study.json`. The RNG is seeded, so the
ensemble is reproducible.

---

## 2. Management / decision methodology

### Temporal resolution (why daily dynamics, weekly commitment)

The decision follows the standard **two-time-scale decomposition** of greenhouse optimal
control ([van Henten & Bontsema](https://www.sciencedirect.com/science/article/pii/S1474667017486502)):
a *slow* crop/decision layer and a *fast* sub-daily climate layer. This study is the slow
layer; the fast climate dynamics are left to the forward simulator.

- **Dynamics and drivers run at DAILY resolution.** Degree-days, DLI, energy cost and weather
  are daily aggregates — this integrates the real day-to-day weather (cold snaps, cloudy days)
  that a weekly average would smear away, and it matches the standard practice of sampling the
  crop layer every 24 h so the setpoint is a *daily* target
  ([daily-setpoint optimization, MDPI Agriculture 2025](https://www.mdpi.com/2077-0472/15/9/939)).
- **Committed targets are piecewise-constant over weekly regimes.** The plan commits one
  temperature / light / CO₂ value per `regime_length_days` (= 7) block, not a fresh value each
  day. This matches how growers commit tactical setpoints and the ~7-day tomato truss rhythm,
  and avoids a plan that thrashes day-to-day.
- **Contracts are due on specific days**, layered on the daily cumulative state — matching the
  weekly cadence of harvest-forecast/supply-planning systems
  ([itk PRESTO](https://www.itk.fr/en/featured/presto-tomato-harvest-forecast-is-key-to-plan-supply-chain-and-market-price-of-tomatoes/)).

### Two-stage stochastic program

- **First stage — here-and-now (the plan we commit to).** Per-**regime** (weekly) management
  targets, chosen *before* knowing which scenario occurs, identical across scenarios:
  - `temperature_c[regime]` → sets daily degree-days and heating cost,
  - `light_w_m2[regime]` → supplemental lighting (adds to DLI, costs electricity),
  - `co2_ppm[regime]` → enrichment (adds to production, costs CO₂).
  Each committed value applies to every day in its 7-day regime.
- **Second stage — recourse (how each scenario plays out).** Given the committed plan, each
  scenario realizes its own **daily** harvest, deliveries and shortfalls. These adapt to the
  scenario; the first-stage plan does not.

The objective maximizes the **expected net margin** across scenarios (risk-neutral —
expected-value optimization):

```
maximize  Σ_scenarios  (1/N) × [ contract revenue + spot surplus
                                 − shortfall penalty
                                 − gas cost − electricity cost − CO₂ cost ]
```

### How decisions are made, and non-anticipativity

The **non-anticipativity principle** says the here-and-now decision may not depend on which
scenario will occur — you commit *before* observing the weather/price. In this LP it is
enforced **by construction**, not by explicit constraints:

- There is exactly **one set of first-stage variables** (`temperature`, `light`, `co2`), and
  that same variable object appears in **every** scenario's terms in the objective. Being one
  shared object, the committed plan is necessarily identical across scenarios — *that shared
  variable is the non-anticipativity constraint.*
- The **recourse variables** (`harvest`, `deliver`, `shortfall`) are created **per scenario**,
  so each scenario adapts freely (it is decided after the scenario is known).

cvxpy then solves the LP: it chooses the shared first-stage values that maximize the
`1/N`-weighted sum of scenario margins. **The decision is that argmax** — the committed plan;
the recourse is the optimal per-scenario response evaluated at that plan. This is the canonical
horticultural two-stage structure ("a planting plan common to all scenarios + a harvesting
schedule per scenario"; [SpringerPlus 2016](https://link.springer.com/article/10.1186/s40064-016-2556-z),
[JORS](https://link.springer.com/article/10.1057/palgrave.jors.2600858)).

Key modelling choices that keep it a convex **linear program** (solved with cvxpy):

- Degree-days enter as **linear delivery-timing constraints** — to deliver a contract due in
  week `w`, cumulative degree-days by week `w` must reach a maturity threshold
  (`cdd_required`). Warmer plans mature faster and can meet earlier due dates. (We deliberately
  avoid multiplying a maturity fraction by yield — that product is non-convex.)
- Production is linear in DLI and CO₂; harvest is bounded by cumulative potential yield.
- Expectation over scenarios is a **sample-average approximation** (finite, weighted sum).

### The three-step pipeline

The nonlinear GreenFlux simulator is used only to ground and check the linear plan — it is not
inside the optimizer:

1. **Calibrate.** Run a handful of week-long forward simulations at spread setpoints/lamp
   levels; least-squares fit the macro coefficients (gas per degree-day, biomass per light-mol,
   biomass per CO₂-ppm).
2. **Plan.** Build and solve the two-stage LP over the scenario ensemble.
3. **Validate.** Run the planned week-0 target through the full nonlinear simulator and compare
   realized gas/degree-days to the macro prediction — quantifying the surrogate error honestly.

"The low-level control follows": the plan is a *setpoint schedule*; the forward-mode PI
controllers realize it.

---

## 3. Outputs of the decision process

Running the study writes a **run-record** to
`results/<run_id>/result.json` as `{"provenance": {...}, "result": {...}}`. The `result` block
is the decision output:

| Output | Field | Meaning |
|---|---|---|
| **The plan (the decision)** | `plan_temperature_c[]`, `plan_light_w_m2[]`, `plan_co2_ppm[]` | The committed targets — **one value per weekly regime** (`regime_length_days`), applied to every day in the block. |
| **Objective value** | `expected_margin` | Expected net margin (currency/m²) of the plan across scenarios. |
| **Learned model** | `coefficients` | The macro coefficients fitted from the plant (gas/°·day, biomass/light-mol, biomass/CO₂-ppm). |
| **Trust check** | `validation` | Macro-vs-simulator comparison: the gas-per-degree-day coefficient at realized degree-days vs. the simulator, and the planning-basis vs. realized degree-day gap. |
| **Does stochastic help?** | `stochastic_value` | `rp` (stochastic margin), `eev` (mean-forecast plan margin), `ws` (wait-and-see), `vss = rp − eev`, `evpi = ws − rp`. See below. |
| **Provenance** | `provenance` | Shared run-record envelope (kind=study, run_id, project_id, greenflux_version, timestamp, headline metrics `status`/`expected_margin`). |

The recourse quantities (per-scenario deliveries and shortfalls) are computed inside the solve;
the shipped result surfaces the committed plan + economics. To also emit per-scenario
deliveries, read them from `PlanningResult.per_scenario_delivered_kg_m2` /
`per_scenario_shortfall_kg_m2` in `greenflux.analysis.stochastic_planning`.

### Worked example (this study's actual output)

```
status                 : optimal   (84 daily steps, 12 weekly regimes)
expected_margin        : +3.69     (currency/m²; mean over 24 Monte Carlo scenarios)
plan_temperature_c     : [16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16]   (one value per week)
plan_light_w_m2        : [26, 20, 51, 24, 17, 41, 49, 61, 120, 105, 120, 120]  (rises into the cold weeks)
coefficients           : gas/°·day 0.118, lamp credit 0.106 °C per W/m², biomass/light-mol 0.00011
validation             : gas 6.41 vs 2.29 kWh/m² on the WARM window (see note below)
stochastic_value       : VSS 1.37,  EVPI 0.31   (RP 3.368, EEV 1.996, WS 3.683)
```

### Does stochastic optimization actually help here? (VSS / EVPI)

The `stochastic_value` block answers *"what does planning under uncertainty buy over just using
the mean forecast?"* — the standard **Value of the Stochastic Solution**:

- **RP** — expected margin of the stochastic plan (optimized over all scenarios).
- **EEV** — margin of the plan you get by optimizing on the *mean* weather/price, then facing the
  real ensemble.
- **WS** — wait-and-see: the (unattainable) average of per-scenario perfect-information optima.
- **VSS = RP − EEV** (≥ 0): gain from stochastic planning. **EVPI = WS − RP** (≥ 0): value of a
  perfect forecast.

**Here VSS ≈ 1.20** — a large gain over the mean-forecast plan — matching the order of magnitude
reported in the literature (typically ~10–13 % profit gains; [Li & Hu 2020](https://journals.plos.org/plosone/article?id=10.1371%2Fjournal.pone.0233723)).
The mechanism: the contract binds near the production frontier, and the **seasonal solar
uncertainty** means *cloudy* scenarios risk a shortfall. The mean-forecast plan sizes light for
the *average* season and is then punished by the penalty in cloudy scenarios; the stochastic plan
**commits more total supplemental light to hedge**, protecting the contract across the ensemble.
EVPI ≈ 0.89 says a perfect seasonal forecast would add a little more still.

**This is deliberate — the instance is tuned to be *hedging-relevant*.** Stochastic value only
appears when uncertainty makes *different first-stage decisions optimal in different scenarios*.
With a **slack** contract (well inside the frontier), or with production made uncertainty-free,
the optimum is a corner solution invariant across scenarios and **VSS collapses to 0** — that
regime is exercised by `test_no_uncertainty_gives_zero_value`, while the positive-VSS mechanism
is pinned by `test_vss_positive_when_uncertainty_bites` in `tests/test_stochastic_planning.py`.

**How to read this decision.** The plan runs the dynamics over **84 daily steps** but commits
**one target per week** (12 regimes): temperature at the **floor (16 °C)** (timing is met there,
so heating beyond it only adds cost) and enough **total** supplemental light to build the
contracted biomass with a hedge against cloudy seasons. The expected margin is positive because
the (dry-biomass) produce price covers the light + heating needed to fulfil the contract.

### The contract here is an *obligation*, not a decision

`quantity_kg_m2` is a fixed commitment the grower must meet. That is one legitimate framing, and
it makes the timing/production levers work hard — the VSS above (1.20, ≈32 % of the margin) is
largely the cost of getting a *hard* obligation wrong under uncertainty.

The complementary framing — the grower chooses **how much to sell forward**, a newsvendor
decision — is shipped as [`../plan_contract_sizing`](../plan_contract_sizing/README.md). There the
optimum commits the critical fractile of the yield distribution rather than the mean, the expected
margin more than doubles (3.7 → 8.1), and the VSS *statistic* falls to 2.5 % precisely because the
sizing decision itself absorbs risk. Set `optimize_contract_quantity: true` to switch framings.

### The degree-day (timing) constraint is *slack* here — temperature is not really a decision

Worth knowing before reading the plan: in the shipped 84-day instance the development-timing
constraint **never binds**. At the 16 °C floor the crop accumulates **504 degree-days** against the
**300** required, a slack of 204 — so temperature sits at its lower bound for purely economic
reasons (heating costs money and buys nothing), and the "degree-days govern delivery timing"
mechanism does no work. In practice the decision reduces to *how much light to buy*.

The mechanism itself is sound and is exercised by
`test_timing_constraint_binds_when_delivery_is_early`: pull the due date to day 42 and the same
crop requirement must be met in half the time, which pushes the committed temperature above the
floor (16.6 °C). If you want an instance where temperature is a genuine decision, shorten the
contract's `due_day` rather than inflating `cdd_required`.

### Light *timing*: once a declared tie-break, now economics

The LP used to be **degenerate in the timing of light/CO₂**: production accumulated linearly and
the contract was due at the end, so only the **total** light changed the objective. Two solvers
returned the same objective (4.7321) and the same total (603 W·week) but opposite schedules, which
made the committed first week — the one an MPC executes — an arbitrary solver artifact. An ε
tie-break preferring earlier light (`tie_break_weight`, default 1e-6) plus a pinned HiGHS solver
made the plan unique, and `test_plan_is_solver_independent` guards it.

**That tie-break is no longer load-bearing.** Since the gas model now credits lamp heat
(`max(T − T_out − k·light, 0)`), light has a *second*, weather-dependent effect: it offsets
heating. Timing is therefore economically identified — and the plan above shows it, concentrating
light in the **later, colder** weeks where each lamp-watt both grows the crop and displaces gas.
That pattern is a result, not a convention.

## 4. Appropriateness vs. the literature, and honest limitations

A deep literature review (two-stage/multistage stochastic programming for crop/greenhouse
planning) confirms this case study's **methodological backbone is canonical**: the two-stage
here-and-now + per-scenario-recourse structure is the standard formulation
([Darby-Dowman et al. 2000](https://link.springer.com/article/10.1057/palgrave.jors.2600858);
[Ahumada & Villalobos 2012](https://www.sciencedirect.com/science/article/abs/pii/S0308521X1200087X)),
the daily-crop / sub-daily-climate split is van Henten's two-time-scale decomposition
([Xu et al. 2023](https://www.mdpi.com/2073-4395/13/1/102)), the climate→yield surrogate mirrors
validated coupled models ([Biosystems Eng. 2026](https://www.sciencedirect.com/science/article/abs/pii/S1537511026000577)),
the contract layer matches perishable-supply-chain SP
([Pathy & Rahimian 2024](https://link.springer.com/article/10.1007/s10589-024-00593-5)), the
24-scenario budget sits in the usual small-discrete range, and VSS/EVPI are the rigorous
value-of-uncertainty metrics ([Escudero et al. 2007](https://link.springer.com/article/10.1007/s11750-007-0005-4)).
The instance above is tuned to a **representative positive-VSS regime** (VSS 1.37 on an
expected margin of 3.37, i.e. ~41 % — above the ~10-13 % typical of the literature).

Remaining honest limitations:

- **Uncertainty from one season.** Day-to-day variability is estimated from a single GreenLight
  LED season; there is **no inter-annual variability** and **no climate–price correlation**
  (e.g. cold snap ↔ high gas price). Seasonal shifts are parameterized, not data-fit.
- **Linear surrogate error.** The plan is optimal for the *linear* macro model, not the true
  plant (yield responses to temperature/DLI are nonlinear); the `validation` block quantifies the
  gap (degree-days 25 setpoint-basis vs 54 realized).
- **CO₂ lever inert.** With CO₂ at ambient during calibration, `biomass_kg_per_co2_ppm ≈ 0`.
- **Dry-biomass proxy.** "Production" is short-cycle dry-biomass, not graded harvestable fruit;
  the produce price is scaled accordingly; no perishability/storage dynamics.
- **Risk-neutral only.** The objective is expected margin; a **CVaR** risk-averse objective is
  the standard next upgrade. And it is **two-stage, open-loop** — not a receding-horizon /
  multistage stochastic MPC.

---

## 5. Reproduce

```bash
uv run --extra simulation --extra planning \
  greenflux study run studies/plan_led_demo/study.json
```

Tune the decision by editing [`study.json`](study.json): tighten `contracts`, raise
`n_scenarios` or the uncertainty spread (`temperature_season_sigma_c`, `solar_season_sigma`,
`gas_price_sigma_log`), or widen the `temperature`/`light`/`co2` bounds, then re-run to see how
the committed plan, expected margin, and VSS respond. (Loosen the contract well inside the
production frontier and VSS collapses toward 0 — the corner-solution regime.)

Implementation: `greenflux.studies.runners.run_planning_study` +
`greenflux.analysis.{economics,scenarios,planning_surrogate,stochastic_planning}`.
