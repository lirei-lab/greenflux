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

## Execution Roadmap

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

Goal: split humidity sinks into cover and screen pathways rather than one
single multiplier.

Implementation tasks:

- estimate cover and screen surface temperatures separately
- compute cover condensation and screen condensation as separate fluxes
- model screen closure as both heat-transfer and vapour-transfer resistance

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

Validation:

- climate calibration does not degrade crop production fit
- crop calibration does not hide climate mass-balance errors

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
- Phase 2c generalizes regime diagnostics across temperature, RH, vapour
  pressure and CO2 for heating on/off, roof open/closed, screen open/closed,
  lighting on/off, CO2 dosing on/off and high/normal humidity periods.
- The GreenLight calibration objective now supports an optional
  `regime_weight` term so future calibrations can penalize mode-specific
  failures instead of optimizing only global RMSE.
- The default GreenLight calibration objective now includes residual-aware
  penalties for hidden heat, vapour and CO2 correction terms reconstructed from
  dynamic state increments.
- Calibrated HPS and LED GreenLight projects are exported to
  `projects/greenlight_hps_bleiswijk/project.json` and
  `projects/greenlight_led_bleiswijk/project.json` with a `measured_replay`
  calibration profile attached.

## Latest Exported-Project Validation

Command:

```bash
uv run python examples/calibrate_greenlight_replay.py --installation HPS --limit 289 --scipy-max-evaluations 300
uv run python examples/calibrate_greenlight_replay.py --installation LED --limit 289 --scipy-max-evaluations 300
```

| Installation | Score | Temperature RMSE | RH RMSE | Vapour pressure RMSE | CO2 RMSE | Main diagnostic |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| HPS | 1.537 | 2.19 C | 6.68 pp | 267 Pa | 80.7 ppm | CO2 acceptable; pulse/memory removes the need for artificial vent resistance |
| LED | 1.705 | 1.51 C | 6.39 pp | 298 Pa | 171 ppm | CO2 within target, but injection-on periods remain biased low |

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
