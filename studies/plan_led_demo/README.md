# Study: Stochastic Optimal Planning (LED demo)

`type: stochastic_planning` · project `greenlight_led_bleiswijk` · config
[`study.json`](study.json)

This study answers a **tactical management question**: *given uncertain weather and gas
prices, what weekly climate plan fulfils my delivery contracts at the lowest expected cost?*
The decision is deliberately **high-level** — weekly management targets — and the greenhouse's
low-level control just tracks them. It is the greenhouse equivalent of a production/operations
plan under uncertainty.

For the schema and how to run any study, see [../../docs/studies.md](../../docs/studies.md).

---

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
- **Solar** — a per-day lognormal multiplier (mean 1, relative std `σ_solar`) for cloudy/clear
  days.
- **Gas price** — a per-scenario lognormal draw (mean `gas_price_mean`, log-std `σ_log`).

The day-to-day variability (`σ_day`, `σ_solar`) is **estimated from the project's own weather
dataset** (first-difference innovation scale); the seasonal-shift and price parameters are set
in `study.json`. The RNG is seeded, so the ensemble is reproducible.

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
expected_margin        : -11.06    (currency/m²; mean over 24 Monte Carlo scenarios)
plan_temperature_c     : [16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16]   (one value per week)
plan_light_w_m2        : [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
coefficients           : gas/°·day 0.0568, biomass/light-mol 0.00015, biomass/CO₂-ppm 0.0
validation             : gas 3.14 vs 2.29 kWh/m²;  degree-days 25.1 (plan basis) vs 54.4 (realized)
stochastic_value       : RP -11.06 = EEV -11.06 = WS -11.06  →  VSS 0.0,  EVPI 0.0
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

**In this instance both are exactly 0.** That is an honest, informative result, not a bug: the
optimum is a *corner* solution (temperature floor, no light) dictated by the contract-timing
constraint, and it stays optimal in every scenario — the modeled weather/price uncertainty never
flips the here-and-now decision, so neither stochastic planning nor perfect information changes
it.

**When does stochastic value appear?** Only when uncertainty makes *different first-stage
decisions optimal in different scenarios*, so the plan must **hedge**. A worked instance that
creates that tension (a tight contract, solar uncertainty, a steep shortfall penalty, and costly
light — see `test_vss_positive_when_uncertainty_bites` in
`tests/test_stochastic_planning.py`): the mean-forecast plan commits **0 W** of light (the mean
season meets the contract without it), and is then punished by shortfalls in low-solar scenarios;
the stochastic plan **hedges with 150 W** to protect the contract, giving **VSS ≈ 3.3** and
**EVPI ≈ 0.15**. That is the regime where planning under uncertainty is worth its complexity —
the LED demo above simply is not in it.

**How to read this decision.** The plan runs the dynamics over **84 daily steps** but commits
**one target per week** (12 regimes). The optimum sits at the **temperature floor (16 °C)**
with **no supplemental light** every week — an economically defensible conclusion, not a
degenerate one: in this cold-but-well-lit LED season the crop accumulates enough thermal time
for the contract near the minimum setpoint, and at these prices extra heating or lighting costs
more than the produce is worth — hence a negative expected margin. The management takeaway is
"run lean; the contract is not profitable to over-invest in under these prices."

---

## 4. Honest limitations

- The plan is optimal **for the linear macro model**, not the true plant; the `validation`
  block quantifies the gap. The macro degree-day estimate uses the temperature *setpoint*,
  while solar gain pushes realized indoor degree-days higher (25 vs 54 above).
- With CO₂ held at ambient during calibration, `biomass_kg_per_co2_ppm ≈ 0`, so the CO₂ lever
  carries no fitted benefit here; activating it needs calibration runs that vary interior CO₂.
- "Production" is short-cycle dry-biomass gain, not harvested fruit; prices/contracts are
  illustrative constants, not a real tariff/order feed.

---

## 5. Reproduce

```bash
uv run --extra simulation --extra planning \
  greenflux study run studies/plan_led_demo/study.json
```

Tune the decision by editing [`study.json`](study.json): tighten `contracts`, raise
`n_scenarios` or the uncertainty spread (`temperature_season_sigma_c`, `gas_price_sigma_log`),
or widen the `temperature`/`light`/`co2` bounds, then re-run to see how the committed plan and
expected margin respond.

Implementation: `greenflux.studies.runners.run_planning_study` +
`greenflux.analysis.{economics,scenarios,planning_surrogate,stochastic_planning}`.
