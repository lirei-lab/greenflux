# Case-study parameters read out of the external manuscript

Source: an unpublished manuscript reviewed privately — *Two-layer stochastic model predictive
control for greenhouse under off-take agreements and weather uncertainty* (Elsevier `cas-dc`
format; the submission contained no code). The manuscript is the authors' work and is **not part
of this repository**. Nothing below reproduces its text, figures or bibliography: this is the set
of numeric parameters its case study states, cited by section, transcribed once so that
[`../studies/offtake_two_layer/`](../studies/offtake_two_layer/) reproduces without it.

Recorded explicitly because the replication in [`../studies/offtake_two_layer/`](../studies/offtake_two_layer/)
is a **margin** comparison, and a margin is sensitive to the price ratio — this repository already
had one headline collapse from 105 % to 2–4 % when an unrealistic contract-to-spot price ratio was
corrected (`studies/plan_contract_sizing/README.md`).

## Greenhouse and cycle (§5.1)

| quantity | value |
|---|---|
| dataset | Bleiswijk, NL — Autonomous Greenhouse Challenge, 2nd edition (WUR) |
| total area | 96 m² |
| cultivation area `A` | 62.5 m² |
| heating peak capacity | 210 W/m² |
| supplemental lighting | 143 W/m² |
| CO2 supply capacity | 0.02 kg/(m²·h) |
| roof ventilation opening | 0.3 m² per m² of greenhouse |
| ventilation signal `u_vent` | normalised 0 (closed) – 1 (open) |
| cultivar | SunnySD tomato |
| cycle | 120 days, 16 Dec 2019 – 14 Apr 2020 |
| long-term forecast | PVGIS TMY for Bleiswijk |
| forecast-error distribution | Open-Meteo historical, 2022–2025 |
| ambient CO2 prior | N(410, 8.2²) ppm |

## Off-take agreement (§3, §5.1)

| symbol | quantity | value |
|---|---|---|
| `d_begin` | harvest onset | day 60 after transplanting (`k = 1440`) |
| `d_end` | cycle end | day 120 (`k = 2880`) |
| `d_0` | first delivery | day 60 |
| `Δd` | delivery period | 7 days |
| `N_d` | number of deliveries | 9 |
| `M_d` | quantity per delivery | 31.25 kg → **0.5 kg/m²** |
| — | total obligation | 4.5 kg/m² |
| `α` | tolerance (dead band) | 5 % |
| `λ_0` | nominal price | 10 $/kg |
| `λ_inf` | shortfall penalty | 10 $/kg |
| `λ_sup` | surplus penalty (discount off λ_0) | 2 $/kg |

Penalty (§3), charged on the **cumulative** position at each delivery date:

```
f_penalty,α(Y_target, Y) = λ_inf · max(0, (1−α)·Y_target − Y)
                         + λ_sup · max(0, Y − (1+α)·Y_target)
```

Ordering constraint stated by the paper: `0 ≤ λ_sup < λ_0 ≤ λ_inf`.

## Prices and control settings (§5.1)

| quantity | value |
|---|---|
| electricity, peak (06:00–10:00, 16:00–20:00) | 0.55 $/kWh (Hydro-Québec ToU) |
| electricity, off-peak | 0.05 $/kWh |
| CO2 supply | 0.08 $/kg |
| lower-layer prediction horizon `N_p` | 6 steps of 1 h |
| lower-layer weights | `α1 = 0.75` (state tracking), `α2 = 0.25` (input tracking) |
| `Q`, `R` | Bryson's rule — inverse squared max allowable deviation |
| SAA scenarios `N_s` | 20 |
| out-of-sample realisations | 150 |
| solver | CVXPY + MOSEK |

## Climate bounds (Table 2)

| period | | `T_in` (°C) | `RH_in` (%) | `C_in` (ppm) |
|---|---|---|---|---|
| night (00:00–06:00) | min | 16 | 55 | 350 |
| | max | 24 | 90 | 600 |
| day (07:00–23:00) | min | 24 | 55 | 500 |
| | max | 26 | 90 | 750 |

## Reported results

Single winter case study (Table 4), in $/m²:

| metric | deterministic | stochastic | perfect foresight |
|---|---|---|---|
| total income | 45.18 | 44.98 | 45.20 |
| electricity cost | 31.52 | 25.47 | 22.02 |
| CO2 cost | 2.04 | 1.97 | 3.22 |
| penalty | 4.17 | 3.99 | 0.72 |
| **profit** | **7.45** | **13.53** | **19.22** |

Statistical validation over 150 out-of-sample realisations (Table 5), in $/m²:

| metric | deterministic mean [95 % CI] | stochastic mean [95 % CI] | stochastic gain |
|---|---|---|---|
| total income | 44.70 [44.66, 44.74] | 44.01 [43.98, 44.04] | −1.54 % |
| electricity cost | 24.40 [24.38, 24.42] | 21.00 [20.98, 21.02] | −13.93 % |
| CO2 cost | 1.74 [1.736, 1.744] | 1.35 [1.346, 1.354] | −22.41 % |
| penalty | 1.65 [1.614, 1.685] | 1.19 [1.155, 1.225] | −27.88 % |
| **profit** | **16.92 [16.85, 16.99]** | **20.47 [20.41, 20.52]** | **+20.98 %** |

Also reported (§5.3): mean absolute deviation from the delivery target, **0.0539 kg/m²**
(deterministic) versus **0.0376 kg/m²** (stochastic). This is the paper's own
constraint-satisfaction metric, and the one this repository's evidence suggests is the durable
one — see [`../studies/offtake_two_layer/README.md`](../studies/offtake_two_layer/README.md).

## Note on the greenhouse

A commented-out highlight in the source mentions validation "using a simulated tomato greenhouse
calibrated with experimental data from the Bleiswijk" facility — the same reference greenhouse
this repository is calibrated against. It is commented out, so the paper does not claim it, but it
is why a direct rather than approximate comparison is possible at all.
