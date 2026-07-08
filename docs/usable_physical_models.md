# Usable Models for Simulation Studies — `measured_replay_physical`

For simulation studies that depend on **realistic consumptions, fluxes, and heat
balances** (not just climate curve-fit accuracy), the shipped `measured_replay`
calibration has a limitation: it achieves its climate RMSE using non-physical
fudge factors (`pipe_heat_transfer_multiplier` ≈ 1.5, `vent_area_multiplier` ≈ 2.2)
that absorb lumped-model structural error. The energy balance then rests on those
fudges — recalibrating for climate alone shifts them and changes the modeled
heating consumption by ~2×.

`measured_replay_physical` is a **balanced calibration**: climate RMSE plus a
penalty on each parameter's deviation from its physical (no-fudge) anchor
(`pipe`≈1, `vent_area`≈1, `ventilation_opening_scale`≈1, physical U / discharge /
wind coefficients), train/test validated, with heat-balance closure reported.

## Parameters — fudge → physical

| param | anchor | HPS: `measured_replay` → `_physical` | LED: `measured_replay` → `_physical` |
|---|---|---|---|
| pipe_heat_transfer_multiplier | 1.0 | 1.51 → **1.12** | 0.89 → **1.05** |
| vent_area_multiplier | 1.0 | 2.22 → **0.85** | 2.39 → **1.00** |
| ventilation_opening_scale | 1.0 | 1.33 → **0.99** | 0.25 → **1.26** |
| vent_discharge_coefficient | ~0.75 | 1.18 → **0.89** | 0.51 → **0.91** |
| effective_envelope_u_w_m2_k | physical | 4.50 → 4.77 | 4.43 → 4.85 |
| physical-deviation score | — | 5.73 → **2.16** | 8.66 → **2.27** |

The parameters are now physically interpretable (multipliers near 1, coefficients
in Boulard-Baille ranges), so the fluxes and consumptions the model reports are
grounded rather than fit artifacts.

## Accuracy trade-off (honest)

| | metric | `measured_replay` | `_physical` |
|---|---|---|---|
| **HPS** | held-out strided T RMSE | 2.36 | **2.27** (better) |
| | held-out RH | 9.3 | **7.4** (better) |
| | heat-balance residual (held-out) | 9.9 W | **7.6 W** (better closure) |
| | contiguous 7-day window T | **1.97** | 2.68 (worse) |
| **LED** | held-out T RMSE | 2.25 | 2.25 (same) |
| | vent_area fudge | 2.39 | **1.00** (physical, free) |

- Over the **12 representative strided windows** (the canonical GreenLight
  OOS set), the physical model is **as good or better** on climate AND closes the
  heat balance better.
- On the **first contiguous 7-day window** (what the timeseries/parity figures
  use), HPS is worse (2.68 vs 1.97). This one window is well-fit by the baseline's
  fudges; every recalibration degrades it. Weight the strided set — it samples the
  whole season — over this single window.

## Validation — energy / balance study (HPS, 12 representative days)

| metric | `measured_replay` | `_physical` | reference |
|---|---|---|---|
| pipe_heat_transfer_multiplier | 1.51 (fudge) | **1.12** | physical ≈ 1 |
| vent_area_multiplier | 2.22 (fudge) | **0.85** | physical ≈ 1 |
| **heating, ~200-day season** | 162.8 kWh/m² | **128.0 kWh/m²** | **100–180 (typical NL glasshouse) ✅** |
| **heat-balance residual (closure)** | 9.71 W/m² | **7.74 W/m²** | lower = better |
| air-temp RMSE | 2.35 C | **2.30 C** | |
| RH RMSE | 9.73 % | **8.42 %** | |
| vapour RMSE | 296.9 Pa | 298.5 Pa | ~equal |

Both profiles land inside the realistic seasonal-heating band, but the physical
model reaches it with a **near-physical pipe transfer (1.12 vs the 1.51 fudge)** and
**closes the heat balance better** (residual 9.7 → 7.7 W/m²), so its consumption is
grounded rather than fit-inflated — trustworthy for extrapolation to closed-loop
or different-weather scenarios where fudge factors would mislead.

## Recommendation

- **Energy / flux / balance simulation studies:** use `measured_replay_physical`
  — physical parameters, better balance closure, grounded consumptions.
- **Pure climate reproduction on the training window:** `measured_replay` still
  has the tightest curve-fit there.
- **CO2 is a diagnostic, not a prediction** in either profile — the dataset's
  injection signal is uninformative (off 97% of the time while CO2 is dosed to
  ~780 ppm); see the CO2 notes in `docs/uncertainty_and_residual_diagnostics.md`.
- `measured_replay` is retained byte-stable (dataset generation unaffected).

Figures: `outputs/calibration/validation_figures/{hps,led}_physical/`.
Params: `outputs/calibration/balanced_params_{hps,led}.json`.
