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

The greenhouse commits to delivering quantities `Q_k` of produce by given weeks `w_k`, at a
contract price. Under-delivery is penalized; surplus is sold at a lower spot price. This is the
economic driver: the plan trades **energy cost** against **contract fulfilment**.

### Uncertainty (what makes it *stochastic*)

The future is represented as a small ensemble of **scenarios** = (weather realization) ×
(gas-price realization). Here: 3 temperature offsets × 1 solar scale × 2 gas prices = **6
scenarios**, each equally likely. The plan is optimized against the *expectation* over this
ensemble — not a single forecast.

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

The objective maximizes the **expected net margin** across scenarios:

```
maximize  Σ_scenarios  probability × [ contract revenue + spot surplus
                                       − shortfall penalty
                                       − gas cost − electricity cost − CO₂ cost ]
```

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
| **Provenance** | `provenance` | Shared run-record envelope (kind=study, run_id, project_id, greenflux_version, timestamp, headline metrics `status`/`expected_margin`). |

The recourse quantities (per-scenario deliveries and shortfalls) are computed inside the solve;
the shipped result surfaces the committed plan + economics. To also emit per-scenario
deliveries, read them from `PlanningResult.per_scenario_delivered_kg_m2` /
`per_scenario_shortfall_kg_m2` in `greenflux.analysis.stochastic_planning`.

### Worked example (this study's actual output)

```
status                 : optimal   (84 daily steps, 12 weekly regimes)
expected_margin        : -11.388   (currency/m²)
plan_temperature_c     : [16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16]   (one value per week)
plan_light_w_m2        : [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
coefficients           : gas/°·day 0.0568, biomass/light-mol 0.00015, biomass/CO₂-ppm 0.0
validation             : gas 3.14 vs 2.29 kWh/m²;  degree-days 25.1 (plan basis) vs 54.4 (realized)
```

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

Tune the decision by editing [`study.json`](study.json): tighten `contracts`, change
`gas_prices_per_kwh` / scenario offsets, or widen the `temperature`/`light`/`co2` bounds, then
re-run to see how the committed plan and expected margin respond.

Implementation: `greenflux.studies.runners.run_planning_study` +
`greenflux.analysis.{economics,scenarios,planning_surrogate,stochastic_planning}`.
