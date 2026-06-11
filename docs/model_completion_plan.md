# Greenhouse Model Completion Plan

Audit date: 2026-06-05

This plan turns the current calibrated prototype into an acceptable greenhouse
simulation model. "Acceptable" means that model improvements are physically
traceable, project-configurable, covered by tests and checked against measured
GreenLight replay data before being accepted.

## Acceptance Criteria

The model is considered acceptable for short measured-replay studies when:

- air temperature RMSE is below 2.5 C on 24 h HPS and LED GreenLight replay
- relative-humidity RMSE is below 8 percentage points on 24 h HPS and LED
- vapour-pressure RMSE is below 325 Pa on 24 h HPS and LED
- CO2 RMSE is below 100 ppm on HPS and below 200 ppm on LED until controller
  timing and mixing are modelled explicitly
- fitted parameters stay inside documented physical bounds
- each calibrated scalar has a path toward a named physical parameter
- global metrics do not hide operating-regime failures in heating, venting,
  screen, lighting, CO2 dosing or high-humidity periods
- all model changes have unit tests plus regenerated real-data reports

The solver path is considered acceptable for stiff/adaptive claims only when
`GreenhouseUnit` exposes a pure derivative contract and the SciPy `solve_ivp`
adapter is used in at least one measured replay benchmark. Until then,
project-run outputs are fixed-step explicit simulations with residual and
increment diagnostics.

For crop-cycle and data-generation claims, acceptance must use the hierarchical
strategy in `docs/hierarchical_calibration_strategy.md`. In short:

- short climate windows close fast temperature, vapour and CO2 dynamics;
- multi-day windows close resources and actuator duty;
- full crop cycles close LAI, biomass, harvest, water stress and driver
  contribution statistics;
- project baselines are promoted only for the scopes whose blocking layers
  pass.

## Execution Roadmap

### 0. Solver And State-Derivative Contract

Goal: stop treating the fixed-step Euler update as the only executable
integration path.

Implementation tasks:

- split `GreenhouseUnit.step` into flux calculation and state advancement
- define a vector state packing/unpacking contract for air, vapour, CO2,
  surface temperatures and crop states
- expose `state_derivatives(t, y, inputs)` for the greenhouse unit
- connect adaptive `simulate_ivp` for calibration/validation runs while keeping
  fixed-step mode for deterministic dataset generation
- expose clipping/unmet-balance diagnostics when non-negative state guards are
  triggered

Validation:

- compare fixed-step and adaptive runs on a benign short window
- use `BDF`/`Radau` on high-humidity and local-CO2-mixing windows
- fail tests when solver clipping or balance correction exceeds declared
  tolerances

### 1. Ventilation Physics

Goal: replace inconsistent ventilation calculations with one project-defined
roof-vent exchange model used by heat, vapour and CO2 balances.

Implementation tasks:

- use `RoofVent.exchange` inside `GreenhouseUnit`
- expose the resulting exchange rate in `GreenhouseUnitFluxes`
- keep roof opening, wind, temperature difference and screen closure coupled
  through the same equation
- calibrate physical-ish ventilation parameters before using any remaining
  generic opening scalar

Validation:

- unit tests for monotonic wind/opening behaviour
- unit tests proving heat, vapour and CO2 use the same exchange rate
- GreenLight HPS/LED replay with metrics table

### 2. CO2 Dynamics

Goal: reduce LED CO2 error without distorting temperature or humidity.

Implementation tasks:

- represent dosing delay or duty-window smoothing
- expose CO2 distribution/mixing efficiency as a project parameter
- validate crop uptake against the crop model rather than treating it as a
  hidden loss

Validation:

- CO2 RMSE and bias by day/night and vent-open/vent-closed regimes
- no regression in temperature, RH or vapour pressure

### 3. Condensation And Screens

Goal: split humidity sinks into cover, screen, floor and equipment pathways
rather than one single multiplier.

Implementation tasks:

- estimate cover and screen surface temperatures separately
- compute cover condensation and screen condensation as separate fluxes
- model screen closure as both heat-transfer and vapour-transfer resistance
- infer or reconstruct dehumidifier/fogging control schedules where measured
  data suggests hidden humidity-control action

Validation:

- vapour-pressure bias close to zero in both installations
- plausible condensation flux magnitudes during cold/high-RH periods

### 4. LED/HPS Thermal Specificity

Goal: prevent lamp calibration from compensating for missing fixture physics.

Implementation tasks:

- expose lamp convective/radiative/PAR/FIR fractions per fixture type
- add optional LED cooling or heat-removal sink where methodology supports it
- validate lamp-on and lamp-off regimes separately

Validation:

- no systematic temperature bias during lighting transitions
- calibrated pipe heat multiplier remains within plausible bounds

### 5. Integrated Crop-Environment Calibration

Goal: calibrate climate and crop coherently rather than independently.

Implementation tasks:

- include crop transpiration in humidity calibration diagnostics
- include crop CO2 uptake in CO2 diagnostics
- validate LAI, yield and dry-matter observations against AGC crop data
- use `greenflux.analysis.hierarchical_calibration` to combine short climate
  gates, resource windows and crop-cycle macro statistics without collapsing
  them into one opaque objective

Validation:

- climate calibration does not degrade crop production fit
- crop calibration does not hide climate mass-balance errors
- full-cycle crop acceptance reports driver contribution shares for PAR, CO2,
  temperature and water stress

## Execution Log

- GreenLight measured replay is implemented for HPS and LED.
- The environmental objective includes temperature, RH, vapour pressure and CO2.
- Calibration uses deterministic grid search followed by bounded
  `scipy.optimize.minimize` refinement.
- Phase 1 now uses one project-defined `RoofVent` exchange rate for heat,
  vapour and CO2 in `GreenhouseUnit`.
- `GreenhouseUnitFluxes` exposes `ventilation_exchange_m3_m2_s` so downstream
  reports can audit the physical exchange rate.
- `GreenhouseProject.to_greenhouse_unit_parameters()` passes
  `VentilationDefinition.to_roof_vent()` into the executable unit model.
- GreenLight calibration now includes `vent_area_multiplier` and
  `vent_discharge_coefficient` in addition to the measured-opening signal gain.
- Phase 1b adds `flow_resistance_coefficient` and
  `screen_flow_resistance_coefficient` to roof ventilation physics.
- `GreenhouseUnitFluxes` now exposes natural exchange, leakage exchange and
  flow-reduction diagnostics.
- Phase 2 adds CO2 dosing capacity, CO2 ventilation-loss and injection timing
  parameters, plus CO2 diagnostics by operating regime in replay reports.
- Phase 2b adds a bounded `CO2DosingMemory` model for short-term dosing pulses
  and local mixing after measured on/off commands.
- Phase 2d adds a `CO2LocalMixing` diagnostic layer for source-proximal or
  sensor-local CO2 concentration while preserving the conservative global CO2
  mass balance by default.
- Phase 2c generalizes regime diagnostics across temperature, RH, vapour
  pressure and CO2 for heating on/off, roof open/closed, screen open/closed,
  lighting on/off, CO2 dosing on/off and high/normal humidity periods.
- The GreenLight calibration objective now supports an optional
  `regime_weight` term so future calibrations can penalize mode-specific
  failures instead of optimizing only global RMSE.
- The default GreenLight calibration objective now includes residual-aware
  penalties for hidden heat, vapour and CO2 correction terms reconstructed from
  dynamic state increments.
- `GreenhouseUnitFluxes` now exposes air-temperature, vapour-pressure and CO2
  state tendencies plus vapour/CO2 clipping diagnostics, so fixed-step runs can
  be checked for silent numerical balance corrections.
- Project greenhouse-unit outputs now persist vapour-pressure and CO2 clipping
  diagnostics in both the timeseries CSV and the summary JSON, so each project
  run carries its own numerical state-guard audit.
- IVP project runs now persist SciPy solver diagnostics in the summary JSON,
  including method, tolerances, function evaluations, Jacobian evaluations,
  decompositions, status, message and event times.
- `examples/diagnose_project_clipping_stress.py` selects measured high-humidity
  GreenLight windows and compares fixed-step and IVP runs with clipping,
  quality and solver diagnostics. The script now forces and records the initial
  fast climate state from the first measured indoor temperature, RH and CO2
  value in each selected window. The first HPS/LED checks found zero vapour or
  CO2 clipping events in the selected stress windows, so current large humidity
  gaps point to slow-state warm-start, model structure or calibration rather
  than numerical state guards.
- Fogging/misting now subtracts latent evaporative cooling from the air
  sensible-energy balance in both the fixed-step greenhouse unit and the
  adaptive IVP derivative path; this closes the previous one-way humidity-only
  fogging coupling.
- `greenflux.systems.greenhouse_unit_ode` now provides a climate-state vector
  contract and `simulate_greenhouse_unit_climate_ivp` for SciPy adaptive
  integration of air temperature, vapour pressure, CO2, local CO2 and surface
  temperatures.
- `greenflux.systems.greenhouse_unit_ode` also provides a full-state staged
  tomato crop vector through `greenhouse_unit_state_derivatives`,
  `greenhouse_unit_state_names`, `pack_greenhouse_unit_state` and
  `simulate_greenhouse_unit_ivp`. Tests compare the derivative vector against
  fixed-step increments and compare adaptive full-state integration against a
  fine fixed-step reference on a smooth window.
- `GreenhouseUnit` now supports an optional dynamic cover-condensation surface
  with `cover_temperature_k`, `cover_condensation_kg_m2_s`,
  `cover_surface_vapour_pressure_pa` and heat-exchange diagnostics in the
  published flux contract.
- `EnvelopeDefinition`, `GreenhouseCalibrationProfile`, GreenLight calibration
  JSON and exported projects now carry `cover_condensation_*` parameters, so
  dynamic cover condensation can be enabled without private vendor files or
  ad-hoc script state.
- `GreenhouseUnit` now also exposes optional screen/floor condensation
  surfaces and active dehumidifier/fogging equipment flows. The public flux
  contract includes separate screen, floor and equipment terms plus
  `total_vapour_sink_kg_m2_s` for balance reconstruction.
- GreenLight validation now writes `humidity_control_inference.csv`, which
  translates vapour residuals into equivalent bounded dehumidifier and
  fogging/misting control schedules for post-run diagnosis.
- Period-sufficiency reports now aggregate inferred humidity-control schedules
  across sufficient windows, including p95 and maximum required capacity. The
  p95 capacity should guide first-pass equipment calibration, while extreme
  maxima should be inspected as events/anomalies or remaining model mismatch.
- A humidity-informed replay script can now apply an inferred schedule as an
  external diagnostic input. The first HPS smoke check showed that raw inferred
  controls worsen vapour metrics, so the schedule should be treated as
  attribution evidence until gain, deadband, smoothing and event filtering are
  calibrated.
- Sixteen 7-day period-sufficiency checks per GreenLight installation were run
  for baseline, local-mixing and dynamic-grid candidates. The dynamic-grid
  candidates improved long-period temperature/RH/CO2 relative to local mixing,
  but the optimizer kept dynamic cover condensation disabled and vapour
  residuals remained high.
- Calibrated HPS and LED GreenLight projects are exported to
  `projects/greenlight_hps_bleiswijk/project.json` and
  `projects/greenlight_led_bleiswijk/project.json` with a `measured_replay`
  calibration profile attached.
- Physical constants and recurring unit conversions are centralized in
  `greenflux.constants`, and floor-area equipment capacity conversions are
  centralized in `greenflux.equipment.sizing`.
- Multi-period Optuna now searches ventilation, CO2 equipment, local CO2
  mixing and dynamic cover-condensation parameters, matching the relevant
  mechanisms already available in the replay calibration path.
- Humidity equipment capacities remain out of the default multi-period search
  until measured metadata or holdout-stable residual evidence justifies fitting
  them.
- AGC `Resources.csv` is now loaded through `load_agc_resource_records`.
  `greenflux.analysis.resource_statistics` computes heat, electricity, CO2,
  irrigation, drainage, drain fraction and resource-use efficiencies for crop
  windows. The hierarchical report uses `resource_macro_layer` instead of a
  placeholder diagnostic.
- The current 100 d AGC Reference resource gate passes macro plausibility:
  347.1 kWh m-2 heat, 224.4 kWh m-2 electricity, 4.04 kg m-2 CO2, 394.5 L m-2
  irrigation and 44.8% drainage. This is a measured-data plausibility check,
  not yet a simulated-resource fit.
- Simulated resource accounting is now defined with `ResourceFluxSample`.
  `summarize_resource_fluxes` converts heat/electricity/CO2/water rates into
  the same macro units as AGC resources, `compare_resource_macro_statistics`
  computes measured-vs-simulated relative-bias checks, and
  `resource_fit_layer` exposes those checks to the hierarchical gate.

## Latest Exported-Project Validation

Command:

```bash
uv run python examples/calibrate_greenlight_replay.py --installation HPS --limit 289 --scipy-max-evaluations 300
uv run python examples/calibrate_greenlight_replay.py --installation LED --limit 289 --scipy-max-evaluations 300
```

These single-window figures are **in-sample** (trained and scored on the same
24 h window) and were later found severely overfit (~15-22 C out-of-sample); the
projects now ship the 12-period staged calibration. See the out-of-sample audit
in `docs/uncertainty_and_residual_diagnostics.md`.

| Installation | Score | Temperature RMSE | RH RMSE | Vapour pressure RMSE | CO2 RMSE | Main diagnostic |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| HPS | 1.537 | 2.19 C | 6.68 pp | 267 Pa | 80.7 ppm | In-sample only; ~15 C out-of-sample |
| LED | 1.705 | 1.51 C | 6.39 pp | 298 Pa | 171 ppm | In-sample only; ~22 C out-of-sample |

Interpretation:

- The unified ventilation model remains physically cleaner than the previous
  scalar proxy because heat, vapour and CO2 share the same exchange rate.
- HPS now keeps nominal roof area/discharge and only a small aggregate
  flow-resistance coefficient after adding CO2 memory, which is more plausible
  than the previous high-resistance fit.
- LED also keeps nominal roof area/discharge, but the pulse term does not
  resolve measured injection-on underprediction.
- HPS CO2 is now inside the strict target. LED CO2 is inside the current
  short-replay threshold but still biased low during measured dosing events,
  even after capacity/timing/memory calibration.
- Both installations are within useful short-replay ranges for temperature, RH
  and vapour pressure.
- Corrected CO2 regime diagnostics originally exposed LED `co2_injection_on`
  bias of about -141 ppm across seven short-replay samples. The diagnostics now
  cover all main replay variables across operating modes, so the next accepted
  calibration must improve that dosing regime without degrading heating,
  ventilation, lighting or high-humidity regimes.

## Latest Residual-Aware Objective Check

The new default objective adds hidden heat, vapour and CO2 residual penalties
to the same environmental level errors. This check used the first 289 records
and a 120-evaluation Powell refinement. Scores include residual terms and are
not numerically comparable with the exported-project score above.

| Installation | Objective score | Temperature RMSE | RH RMSE | Vapour pressure RMSE | CO2 RMSE | Heat residual RMS | Vapour residual RMS | CO2 residual RMS | Main diagnostic |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| HPS | 2.086 | 2.74 C | 7.33 pp | 312 Pa | 91.2 ppm | 5.50 W m-2 | 1.90e-6 kg m-2 s-1 | 0.550 mg m-2 s-1 | Residuals improve, especially vapour; state fit remains acceptable but not better. |
| LED | 2.087 | 1.58 C | 7.15 pp | 332 Pa | 176 ppm | 4.29 W m-2 | 1.56e-6 kg m-2 s-1 | 0.517 mg m-2 s-1 | CO2 residual improves; LED dosing/mixing still limits CO2 level fidelity. |

Interpretation:

- The new objective is stricter and more physically honest because it punishes
  hidden forcing needed to explain each observed dynamic step.
- The HPS run trades some level fit for a large reduction in hidden vapour
  residual, which is a plausible improvement for downstream causal/fault
  studies.
- The LED run reduces hidden CO2 residual but still leaves CO2 level error
  high, so the next structural model should target CO2 distribution and sensor
  mixing rather than simply increasing injection capacity.
- Do not reexport project JSON from a single low-budget residual-aware run.
  Accept a new artifact only after a larger search shows consistent gains in
  residuals, state RMSE and operating-regime tables.

## Next Active Step

Run a higher-budget residual-aware calibration, then implement an explicit CO2
mixing/distribution layer for the air volume if LED dosing-on bias persists.
Keep the existing whole-compartment mass balance, add a bounded sensor/local
mixing volume for validation, and verify that it improves LED dosing-on bias
without degrading HPS or the physically shared ventilation balance.

Initial implementation status:

- `GreenhouseUnit` now publishes global CO2, local CO2 and sensor CO2
  diagnostics separately.
- The default local mixing configuration follows the global conservative CO2
  state, so existing projects keep the same physical balance.
- Projects can declare `equipment.co2_mixing` with local volume fraction,
  exchange rate, injection capture fraction and sensor/global weighting.
- Project run outputs include local and sensor CO2 columns in `timeseries.csv`,
  and climate figures overlay global and sensor CO2.
- GreenLight validation now scores measured CO2 against the simulated sensor
  value while residual attribution continues to use global conservative CO2
  increments.
- The bounded optimizer can refine local CO2 volume, exchange, source capture
  and sensor/global weighting together with the existing climate parameters.
- Project calibration can now fit local volume fraction, injection capture and
  sensor/global weighting as explicit parameters instead of hiding LED
  dosing-on bias in ventilation or crop uptake.

## CO2 Local-Mixing Calibration Check

Command:

```bash
uv run --extra optimization python examples/calibrate_greenlight_replay.py --installation HPS --limit 289 --scipy-max-evaluations 120 --output-dir outputs/calibration/greenlight_hps_replay_localmix
uv run --extra optimization python examples/calibrate_greenlight_replay.py --installation LED --limit 289 --scipy-max-evaluations 120 --output-dir outputs/calibration/greenlight_led_replay_localmix
```

| Installation | Objective score | Temperature RMSE | RH RMSE | Vapour pressure RMSE | CO2 RMSE | CO2-on RMSE | CO2-on bias | CO2 residual RMS | Decision |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| HPS | 2.142 | 2.69 C | 8.80 pp | 341 Pa | 80.2 ppm | 100 ppm | -15.9 ppm | 0.492 mg m-2 s-1 | Do not replace exported project yet; CO2 improves, but RH/vapour and total score regress against the previous residual-aware check. |
| LED | 2.038 | 1.59 C | 7.20 pp | 331 Pa | 159 ppm | 192 ppm | -72.3 ppm | 0.505 mg m-2 s-1 | Accept as a promising candidate for the LED CO2 gap; still needs a larger budget and longer replay before exporting project JSON. |

Both runs selected the same physically interpretable local sensor structure:
`local_volume_fraction=0.25`, `exchange_rate_s=0.001`,
`injection_capture_fraction=0.3`, `sensor_global_weight=0.0`. This says the
measured CO2 sensor behaves closer to a local dosing volume than to the fully
mixed compartment during the 24 h replay. The global CO2 residual remains
computed from the conservative whole-compartment state, so this does not hide a
mass-balance error in the sensor channel.

The next accepted export should use a larger search and a longer crop-coupled
validation window. Export only if HPS and LED improve state errors, residuals
and operating-regime diagnostics together.

## Multi-Period Sufficiency Check

The local-mixing and dynamic-grid candidates were evaluated against 16
non-overlapping 7-day periods per installation. Each period was required to
contain at least 90% of the expected 5-minute samples and minimum CO2
dosing-on/off regime counts. All 16/16 HPS and 16/16 LED periods passed
sufficiency for the exported baseline, local-mixing candidate and dynamic-grid
candidate.

Summary:

| Installation | Candidate | Sufficient periods | CO2 wins vs baseline | CO2 residual wins vs baseline | Vapour wins vs baseline | Decision |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| HPS | localmix | 16/16 | 15/16 | 16/16 | 2/16 | Do not export; vapor-pressure regression remains. |
| HPS | dynamic-grid | 16/16 | 14/16 vs localmix | 9/16 vs localmix | 11/16 vs localmix | Improves state RMSE, but keeps dynamic cover condensation disabled and vapour residual worsens in 16/16 periods. |
| LED | localmix | 16/16 | 16/16 | 16/16 | 0/16 | Promising CO2 mechanism, but do not export until vapour dynamics improve. |
| LED | dynamic-grid | 16/16 | 14/16 vs localmix | 1/16 vs localmix | 16/16 vs localmix | Improves state RMSE, but keeps dynamic cover condensation disabled and does not improve CO2 residual. |

This makes the next priority more specific: keep the CO2 local-mixing and
cover-condensation mechanisms, but extend humidity physics to screen/floor
storage and equipment vapour sinks before accepting new long-horizon calibrated
project artifacts.

The 12-period Optuna plus latent-equipment hold-out check refines that
priority. A regime-conditioned dehumidifier/fogging policy inferred from
training residuals did not clearly improve hold-out vapour/RH, while the
`co2_local_mixing` variant produced the best hold-out score for both HPS and
LED. Therefore GreenFlux should treat GreenLight CO2 dosing as observed and
CO2 local/sensor mixing as a plausible next model component, but should keep
dehumidification/fogging as a latent diagnostic until independent controls,
setpoints or stronger hold-out improvements support it.

## Reliability Closure Criteria

The calibrated GreenLight projects now have a formal reliability gate in
`greenflux.analysis.reliability`. This is the closure mechanism for the current
modeling section:

1. Run the period-sufficiency workflow for HPS and LED.
2. Run `examples/assess_greenlight_reliability.py` for the declared horizon.
3. Accept the model only for the horizon/scope that passes the gate.
4. Keep longer horizons blocked until they pass the same level, increment,
   residual and crop-plausibility checks.

The current default scope is a 24 h measured-replay ensemble with crop coupling.
Longer 3-7 day replays are drift diagnostics, not the primary quality gate,
because unobserved perturbations and slow boundary errors accumulate in dynamic
states. The model should not yet be described as season-scale reliable because
the multi-day GreenLight checks still show drift and missing humidity/surface
physics.

The latest reliability gate accepted HPS and LED for the first calibrated
24-hour GreenLight window and rejected HPS/LED across all non-overlapping
1-day periods. This means the current section can be closed only as a
calibrated-window model. The next milestone is 24 h ensemble calibration:
parameters must be selected against representative 24 h windows across the
dataset, then accepted with the same reliability gate.

Initial multi-period calibration is implemented in
`examples/calibrate_greenlight_multi_period.py`. Smoke runs over three
separated 1-day windows improved the objective for both HPS and LED, and the
accepted dynamic layers were informative: increment and residual checks can pass
while level checks fail. The next implementation should target the level-bias
mechanisms directly: slow boundary states, better initialization, LED cooling
and humidity/surface storage.

Bias diagnostics are now available in
`examples/diagnose_greenlight_period_bias.py`. The first HPS/LED diagnostics
identify lit periods and high-humidity periods as the dominant failure regimes:
temperature is over-predicted during lighting, RH is under-predicted, vapour is
over-predicted, and LED CO2 remains under-predicted. This prioritizes lamp heat
partition/fixture cooling, moisture storage/condensation and CO2 memory before
more broad parameter-search work.
