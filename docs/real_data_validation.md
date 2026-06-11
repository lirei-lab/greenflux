# Real-Data Greenhouse Validation

Audit date: 2026-06-05

The package can now build a greenhouse project from the real GreenLight
LED/HPS Bleiswijk tomato dataset and compare an open-loop Python simulation
against measured indoor climate.

## Data Source

Dataset: GreenLight LED/HPS evaluation data, Bleiswijk, 2009-2010.

The project builder uses the methodology metadata:

- crop: tomato `Sunstream`
- compartment floor area: 144 m2
- eave height: 5.7 m
- ridge height: 6.7 m
- roof slope: 23 deg
- HPS top-lighting: 110 W/m2, 1.8 umol PAR/J
- LED top-lighting: 116 W/m2, 1.6 umol PAR/J
- CO2 injection capacity: 720 mg/s per compartment, or 5 mg/m2/s
- measured actuators: lighting, vents, energy screen, blackout screen, pipe
  temperatures and CO2 dosing state

## Reproducible Command

```bash
uv run python examples/validate_greenlight_real_data.py --installation HPS --hours 24 --calibration-hours 6
uv run python examples/validate_greenlight_real_data.py --installation LED --hours 24 --calibration-hours 6
uv run python examples/calibrate_greenlight_replay.py --installation HPS --limit 289 --scipy-max-evaluations 300
uv run python examples/calibrate_greenlight_replay.py --installation LED --limit 289 --scipy-max-evaluations 300
uv run python examples/export_greenlight_calibrated_projects.py
uv run python examples/calibrate_agc_crop.py --team Reference --days 100
```

Outputs:

- `outputs/validation/greenlight_hps_24h/report.md`
- `outputs/validation/greenlight_hps_24h/timeseries.csv`
- `outputs/validation/greenlight_led_24h/report.md`
- `outputs/validation/greenlight_led_24h/timeseries.csv`
- `outputs/calibration/greenlight_hps_24h_24h/calibration_report.md`
- `outputs/calibration/greenlight_led_24h_24h/calibration_report.md`
- `outputs/calibration/greenlight_hps_replay/parameters.json`
- `outputs/calibration/greenlight_hps_replay/calibration_report.md`
- `outputs/calibration/greenlight_led_replay/parameters.json`
- `outputs/calibration/greenlight_led_replay/calibration_report.md`
- `projects/greenlight_hps_bleiswijk/project.json`
- `projects/greenlight_led_bleiswijk/project.json`
- `outputs/calibration/agc_reference_crop/crop_parameters.json`
- `outputs/calibration/agc_reference_crop/crop_calibration_report.md`

## 24 h Result

| Installation | Pipe heat multiplier | Effective U | Vent scale | CO2 duty factor | Condensation multiplier | Temperature RMSE | RH RMSE | CO2 RMSE | Assessment |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| HPS | 1.0 | 2.5 W m-2 K-1 | 2.0 | 0.75 | 1.0 | 3.04 C | 9.18 percentage points | 92 ppm | usable but needs calibration |
| LED | 1.0 | 2.5 W m-2 K-1 | 1.0 | 1.0 | 1.0 | 3.98 C | 9.56 percentage points | 192 ppm | usable but needs calibration |

## Measured-Replay Calibration

The replay runner filters records missing required outdoor/indoor climate
fields, uses measured GreenLight weather and actuator states, fits the same
climate parameter set, and writes reusable parameter artifacts. The runner uses
a two-stage calibration workflow: a deterministic bounded grid for a stable
seed, followed by `scipy.optimize.minimize` with Powell search for continuous
bounded refinement. Heat, vapour and CO2 losses share the same project-defined
`RoofVent` exchange rate instead of using separate ventilation proxies. CO2
dosing also includes a short-term pulse/memory term so measured on/off commands
can represent recent local enrichment instead of only instantaneous mass flow.
The replay schema now distinguishes two vapour-removal mechanisms:
`condensation_multiplier`, an empirical measured-replay sink inherited from the
early GreenLight comparison workflow, and optional dynamic cover condensation
configured with `dynamic_condensation_enabled` plus the physical
`cover_condensation_*` parameters. The dynamic cover path is serialized in
calibration JSON, exported projects and validation reports, but the current
period validation has not selected it as the accepted baseline.
Validation outputs also include `humidity_control_inference.csv`, a diagnostic
translation of vapour residuals into bounded equivalent dehumidifier and
fogging/misting controls. This schedule is not fed back into the open-loop
simulation; it is meant to reveal whether unexplained vapour increments look
like hidden humidity-control equipment, screen/floor condensation, or remaining
crop/ventilation mismatch.
Period reports aggregate the same inference across sufficient windows and
report both p95 required capacity and worst-case required capacity. The p95
value is the safer initial sizing target for calibration; isolated maxima are
treated as candidate events, sensor artifacts or unmodelled fast dynamics rather
than as continuous equipment capacity.

GreenFlux also provides a humidity-informed replay diagnostic:

```bash
uv run python examples/replay_greenlight_with_humidity_schedule.py \
  --installation HPS \
  --parameters outputs/calibration/greenlight_hps_replay_humidity_inference_smoke/parameters.json \
  --schedule outputs/calibration/greenlight_hps_replay_humidity_inference_smoke/validation/humidity_control_inference.csv \
  --limit 48 \
  --output-dir outputs/validation/greenlight_hps_humidity_informed_replay_smoke
```

The first smoke check intentionally used the raw inferred schedule. It reduced
temperature RMSE slightly (`1.22 -> 1.19 C`) but worsened RH, vapour-pressure and
vapour-residual metrics (`vapour RMSE 251 -> 293 Pa`; vapour residual RMS
`2.80e-6 -> 9.41e-6 kg m-2 s-1`). This means the inferred schedule is useful for
attribution, but should not be fed back as a direct controller without gain
calibration, smoothing and event filtering.

> **Superseded.** The single-window replay artifacts below are kept as a
> historical record. They were trained and scored on the same 24 h window and an
> out-of-sample audit (`examples/audit_calibration_out_of_sample.py`) showed they
> are severely overfit (temperature ~2 C in-sample, ~15-22 C out-of-sample). The
> exported projects now ship the 12-period staged Optuna calibration instead
> (out-of-sample temperature ~4.7 C HPS, ~4.9 C LED); see
> `docs/uncertainty_and_residual_diagnostics.md`.

The replay artifacts below optimized the joint environmental objective with
temperature, RH, vapour pressure and CO2 level errors.

| Installation | Valid records | Dropped records | Score | Pipe heat multiplier | Effective U | Opening gain | Vent area multiplier | Cd | Flow resistance | CO2 capacity | CO2 vent loss | CO2 timing | CO2 pulse gain | CO2 pulse tau | CO2 duty | Condensation multiplier | Temperature RMSE | RH RMSE | Vapour pressure RMSE | CO2 RMSE |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| HPS | 289 | 0 | 1.537 | 0.680 | 1.84 W m-2 K-1 | 0.101 | 1.01 | 0.750 | 0.005 | 0.999 | 1.42 | 0.255 | 0.261 | 916 s | 0.892 | 0.683 | 2.19 C | 6.68 percentage points | 267 Pa | 80.7 ppm |
| LED | 289 | 0 | 1.705 | 0.479 | 0.874 W m-2 K-1 | 0.196 | 0.999 | 0.749 | 0.003 | 1.14 | 1.32 | 0.190 | 0.219 | 60 s | 0.991 | 0.651 | 1.51 C | 6.39 percentage points | 298 Pa | 171 ppm |

The score is the normalized sum of temperature, RH, vapour pressure and CO2
RMSE using scales of 5 C, 20 percentage points, 500 Pa and 350 ppm. Lower is
better. Calibration artifacts now also include operating-regime metrics for
heating, ventilation, screens, lighting, CO2 dosing and high-humidity periods,
and the objective can optionally penalize regime-specific failures with
`regime_weight`. The JSON files in
`outputs/calibration/greenlight_*_replay/parameters.json` are the current best
calibrated artifacts for short GreenLight measured replay.

The default calibration objective has since been tightened with residual-aware
penalties for hidden heat, vapour and CO2 corrections. These residual terms are
computed from state increments, so they measure whether the simulator needed an
unmodelled source/sink to explain the observed next state. The latest 24 h
residual-aware checks used the same 289-record windows and a 120-evaluation
Powell refinement:

| Installation | Objective score | Temperature RMSE | RH RMSE | Vapour pressure RMSE | CO2 RMSE | Heat residual RMS | Vapour residual RMS | CO2 residual RMS | Interpretation |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| HPS | 2.086 | 2.74 C | 7.33 pp | 312 Pa | 91.2 ppm | 5.50 W m-2 | 1.90e-6 kg m-2 s-1 | 0.550 mg m-2 s-1 | More physically conservative vapour/CO2 balance; temperature remains usable. |
| LED | 2.087 | 1.58 C | 7.15 pp | 332 Pa | 176 ppm | 4.29 W m-2 | 1.56e-6 kg m-2 s-1 | 0.517 mg m-2 s-1 | CO2 residual improves, but CO2 level error still points to dosing/mixing gaps. |

These objective scores include residual penalties and should not be compared
numerically with the earlier level-RMSE score. They are best read as candidate
artifacts: before reexporting project JSON, run with a larger search budget and
accept the new parameters only if state errors, residuals and operating-regime
tables improve together.

The exported GreenLight project files apply the physical parts of those
artifacts directly to the project definition: effective envelope U, roof-vent
area/discharge/resistance and CO2 capacity/loss multipliers. The same files
also store a `measured_replay` calibration profile with the replay-only
parameters, including pipe heat multiplier, measured-opening scale,
condensation multiplier, dynamic cover-condensation parameters and CO2
pulse/memory terms.

The latest no-SciPy dynamic-grid check over the same 289-record windows tested
candidate cover-condensation states and then replayed the selected parameters
over sixteen 7-day periods per installation. Both HPS and LED produced 16/16
statistically sufficient periods. The selected parameters kept
`dynamic_condensation_enabled=False`, improved long-period temperature/RH/CO2
relative to the local-mixing candidate, and did not remove the vapour residual
gap. Therefore dynamic cover condensation is implemented but remains a
calibration candidate, not a default project baseline.

The physical ventilation integration changes the interpretation of the fit.
The old scalar model could achieve a slightly lower HPS score by inflating a
single ventilation opening proxy, but heat, vapour and CO2 did not share a
common exchange rate. The current result is more coherent: the same
project-defined roof vent exchange drives all three balances, and the
calibration now has an explicit flow-resistance term, a
measured-opening-to-effective-opening gain, CO2 dosing capacity/timing terms,
a CO2 ventilation-loss multiplier and a bounded CO2 pulse/memory term. With
that extra degree of freedom HPS returns to nominal roof area and discharge
coefficient instead of needing artificial flow resistance, while CO2 RMSE drops
from the original post-ventilation value of about 105 ppm to 80.7 ppm. LED
remains within the current short-replay CO2 target but the pulse model is not a
clear improvement over the previous no-pulse fit (`169 -> 171 ppm` RMSE).
Corrected regime diagnostics show LED is most biased during measured
`co2_injection_on` events. The generalized diagnostics now let us verify that a
future LED dosing fix does not simply move error into heating, ventilation,
screen, lighting or high-humidity periods.

A first local sensor-mixing check now compares measured CO2 against a
sensor-proximal concentration while residual attribution still uses the global
whole-compartment CO2 state.

| Installation | Objective score | Temperature RMSE | RH RMSE | Vapour pressure RMSE | CO2 RMSE | CO2-on RMSE | CO2-on bias | CO2 residual RMS | Interpretation |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| HPS | 2.142 | 2.69 C | 8.80 pp | 341 Pa | 80.2 ppm | 100 ppm | -15.9 ppm | 0.492 mg m-2 s-1 | CO2 improves, but humidity/vapour and total score regress; do not export yet. |
| LED | 2.038 | 1.59 C | 7.20 pp | 331 Pa | 159 ppm | 192 ppm | -72.3 ppm | 0.505 mg m-2 s-1 | Promising LED improvement; needs larger-budget and longer replay validation. |

Both candidate runs selected `local_volume_fraction=0.25`,
`exchange_rate_s=0.001`, `injection_capture_fraction=0.3` and
`sensor_global_weight=0.0`. These values should be accepted into exported
project JSON only after longer crop-coupled validation does not reveal drift or
regime-specific regressions.

The candidate was then checked over 16 non-overlapping 7-day periods per
installation. All 16 HPS periods and all 16 LED periods passed sufficiency
criteria for sample count, duration and CO2 dosing-on/off regime counts.
Local mixing improved CO2 RMSE in 15/16 HPS periods and 16/16 LED periods, and
improved CO2 residual RMS in 16/16 periods for both installations. However,
vapour-pressure RMSE worsened in most HPS periods and all LED periods, so this
is not yet an accepted public baseline.

## Longer Crop-Coupled Replay

The project-local crop-coupled replay uses each exported `measured_replay`
profile, keeps the crop model active in the greenhouse air balance, and writes
climate, flux and crop-state columns to each project result folder.

```bash
uv run python examples/validate_greenlight_long_crop_coupled.py --installation HPS --days 7
uv run python examples/validate_greenlight_long_crop_coupled.py --installation LED --days 7
```

| Installation | Days | Samples | Assessment | Temperature RMSE | RH RMSE | Vapour pressure RMSE | CO2 RMSE | Final LAI | Final fruit | Mean transpiration |
| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| HPS | 2 | 576 | usable but needs calibration | 2.44 C | 6.64 pp | 305 Pa | 116 ppm | 1.22 | 0.700 g m-2 | 0.0349 kg m-2 h-1 |
| LED | 2 | 576 | usable but needs calibration | 1.77 C | 6.51 pp | 318 Pa | 207 ppm | 1.18 | 0.583 g m-2 | 0.0413 kg m-2 h-1 |
| HPS | 3 | 864 | usable but needs calibration | 2.45 C | 7.34 pp | 328 Pa | 122 ppm | 1.27 | 1.23 g m-2 | 0.0326 kg m-2 h-1 |
| LED | 3 | 864 | usable but needs calibration | 1.90 C | 6.80 pp | 370 Pa | 226 ppm | 1.21 | 1.01 g m-2 | 0.0381 kg m-2 h-1 |
| HPS | 7 | 2016 | not close enough yet | 6.06 C | 14.8 pp | 526 Pa | 225 ppm | 1.38 | 4.02 g m-2 | 0.0423 kg m-2 h-1 |
| LED | 7 | 2016 | not close enough yet | 7.22 C | 16.5 pp | 565 Pa | 314 ppm | 1.13 | 1.70 g m-2 | 0.0442 kg m-2 h-1 |

The result is useful as a stress test: the crop-coupled state remains finite
and physically signed, while the climate fit drifts beyond useful bounds by
7 days. Longer-horizon calibration should therefore prioritize dynamic
cover/screen/floor states, heating-pipe water-side dynamics and multi-day CO2
mixing before treating crop parameters as the main source of error.

## AGC Crop Calibration

The crop calibration runner uses AGC 2019 Reference indoor climate, PAR and
production records to fit a small, identifiable tomato crop parameter set. The
first executable target is cumulative fresh yield.

| Team | Calibration climate records | Full-resolution climate records | Crop observations | Quality records | Production records | Calibration RMSE | Full-resolution RMSE | LAI max | Photosynthesis multiplier | Fruit growth multiplier | Harvest time constant | Dry matter fraction |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Reference | 2286 | 28761 | 23 | 8 | 8 | 0.348 kg m-2 | 0.356 kg m-2 | 2.7 | 0.5 | 0.5 | 14 d | 0.0901 |

This result uses measured indoor PAR, plant-density observations and fruit
dry-matter content. The calibration uses an hourly crop step for efficient
parameter search, then the selected parameters are checked at the native
5-minute climate resolution. The remaining error is now small for cumulative
yield over this 100-day window, but the selected photosynthesis/source
multiplier should still be validated against LAI, biomass pools and harvest
timing before treating it as a cultivar-level parameter.

## Train/Validation Split

The split workflow fits parameters on the first 24 h and evaluates the same
parameters unchanged on the following 24 h.

| Installation | Split | Temperature RMSE | RH RMSE | CO2 RMSE | Assessment |
| --- | --- | ---: | ---: | ---: | --- |
| HPS | train | 3.04 C | 6.28 percentage points | 92 ppm | usable but needs calibration |
| HPS | validation | 2.56 C | 15.0 percentage points | 179 ppm | usable but needs calibration |
| LED | train | 3.25 C | 7.66 percentage points | 189 ppm | usable but needs calibration |
| LED | validation | 2.34 C | 14.1 percentage points | 112 ppm | usable but needs calibration |

## Interpretation

The result is useful because it proves the real-data pathway works: measured
weather and actuator traces can drive a project-defined greenhouse model.

Both HPS and LED are now in a useful first-order range after replacing the old
heating proxy with real pipe geometry, calibrating an effective compartment U
value and allowing a bounded effective ventilation-opening scale. The effective
U is lower than a single exposed-glass cover coefficient because the
experimental compartments share boundaries with neighbouring compartments and
corridors.

The remaining gaps are structural:

- heating uses real pipe rail and grow-pipe lengths/diameters, but still needs
  calibrated radiation/convection split and water-side dynamics
- humidity now supports explicit vapour sources/sinks, crop transpiration,
  cover/screen/floor condensation surfaces, active dehumidification/fogging
  equipment and vapour-pressure validation. In GreenLight, no dehumidifier,
  fogging or humidity-control schedule is documented, so the current
  humidity-control schedule is a residual diagnostic rather than an observed
  actuator trace.
- CO2 has measured dosing capacity, ventilation loss, pulse/memory replay and
  crop uptake, but still lacks full controller timing and compartment mixing
  fidelity
- envelope heat loss is now represented with an effective U, but still lacks
  explicit roof/wall/corridor boundary components
- the ventilation-opening scale is identifiable enough to improve HPS, but
  should become a true vent geometry/discharge model instead of a scalar

## Next Implementation Targets

1. Build AGC setpoint/action adapters for humidity, heating, ventilation,
   screens, lighting, CO2 and irrigation, then use AGC `dx_sp`/`dx_vip` before
   promoting any humidity-control inference into an open-loop replay input.
2. Split the effective envelope into roof, neighbouring compartment and
   corridor boundary components.
3. Replace the scalar ventilation-opening scale with vent geometry, discharge
   and screen pressure-loss components.
4. Add a LED-specific lamp heat partition and water-cooling sink based on the
   GreenLight methodology.
5. Improve AGC crop calibration with LAI/plant-density observations, fruit dry
   matter measurements and resource constraints.
