# Uncertainty And Residual Diagnostics

GreenFlux should treat uncertainty as a set of testable hypotheses, not as a
generic noise term. The practical question is:

```text
Do residuals still contain structured information after known physics,
weather, controls and crop fluxes are modeled?
```

If residuals are centered, weakly correlated with inputs and similar across
regimes, the remaining error is closer to random uncertainty. If residuals are
correlated with weather, actuation, crop state or time-of-day, they point to a
missing physical mechanism, controller effect, sensor issue or parameter
subspace.

This document extends `docs/causal_and_parameter_inference.md` with a concrete
uncertainty inventory and a diagnostic plan for deciding where calibration
should move next.

## Uncertainty Inventory

### Weather Forcing

Possible uncertainty:

- outside temperature sensor noise or bias
- outside relative-humidity sensor noise or bias
- global radiation bias, shading or pyranometer calibration error
- wind speed at the greenhouse vents differing from the weather mast
- wind direction effects omitted from scalar ventilation models
- sky temperature or longwave radiation uncertainty
- rain/wetting effects not represented in cover moisture state
- cloud transients smoothed or missing from data

Likely residual signature:

- heat residual correlated with radiation, outside temperature or sky proxy
- vapour residual correlated with outside humidity, rain or high RH events
- CO2 residual correlated with wind speed or roof opening through ventilation

Calibration direction:

- radiation transmissivity and lamp/solar heat partition
- wind-driven ventilation coefficient
- longwave/sky or cover boundary model
- weather sensor bias model before changing greenhouse physics

### Actuation And Equipment

Possible uncertainty:

- roof opening command differs from real vent aperture
- vent discharge coefficient changes with screen state or wind direction
- screen position has leakage, deadband or unmodelled porosity
- pipe inlet temperature is not equal to effective heat release
- pipe heat transfer split between convection and radiation is wrong
- lighting electrical input, PAR fraction or heat fraction is uncertain
- LED fixture cooling removes heat from the compartment but is not measured
- CO2 injection status is momentary rather than full-step duty cycle
- hidden dehumidification/fogging/condensation equipment is absent from the
  measured GreenLight signals
- irrigation events change humidity/root-zone behaviour but are not available
  in GreenLight LED/HPS data

Likely residual signature:

- heat residual correlated with heating-on, pipe temperature or screen closure
- heat residual correlated with lighting-on, especially LED
- vapour residual correlated with screen closure or high humidity
- CO2 residual correlated with injection-on, roof opening or CO2 decay after
  dosing

Calibration direction:

- pipe heat-transfer multiplier and radiative/convective split
- lamp heat partition and LED cooling sink
- screen leakage and screen vapour resistance
- vent geometry, discharge and screen pressure-loss terms
- CO2 pulse/memory, local mixing and duty-cycle model
- explicit humidity equipment only when residuals support it or dataset
  documentation provides it

### Parameters And Structure

Possible uncertainty:

- effective envelope U-value hides roof, corridor wall and neighbouring
  compartment boundaries
- thermal mass of cover, screen, floor, pipes and crop is simplified
- condensation coefficients are regime-dependent
- ventilation coefficient is used as a scalar instead of a geometry model
- crop transpiration/photosynthesis coefficients are uncertain
- crop LAI and stem density are initialized too simply
- root-zone/substrate state is missing

Likely residual signature:

- low increment error but high level bias across periods
- persistent night/day bias after measured controls are replayed
- drift over multi-day windows while 24 h calibration passes
- vapour residual sign changes between high-humidity and normal-humidity
  periods

Calibration direction:

- split slow boundary states before broadening scalar U calibration
- add screen/floor moisture storage before increasing empirical condensation
- use crop observations and AGC data to constrain crop-state uncertainty
- calibrate across multiple periods, not just one contiguous window

### Sensors And Observation Model

Possible uncertainty:

- temperature/RH sensor bias
- CO2 sensor local concentration differs from global compartment concentration
- sensor drift over time
- sensor height changes with crop top
- missing data interpolation smooths fast events
- sensor latency relative to actuator logs

Likely residual signature:

- level bias with low increment error
- CO2 residual consistent with source-proximal local concentration
- period-specific offset not explained by weather or actuation
- residual autocorrelation over long windows

Calibration direction:

- sensor bias/drift model
- local CO2 sensor-mixing layer
- lagged observation model
- use residual diagnostics before changing physical equipment parameters

### Hidden Management And Crop Operations

Possible uncertainty:

- expert temperature setpoint changes not stored in GreenLight files
- pruning and harvest management are only partially documented
- irrigation and fertigation schedules are missing from GreenLight LED/HPS data
- plant density and stem density change through the season
- crop state differs between HPS and LED compartments

Likely residual signature:

- crop transpiration mismatch changes by date rather than weather regime
- vapour residual correlated with crop age or LAI proxy
- temperature/RH bias appears around management changes
- CO2 uptake mismatch during high-light periods

Calibration direction:

- use AGC for crop/root-zone/controller setpoint calibration
- introduce dated management events in project definitions
- avoid attributing management effects to envelope parameters

## Residual Information Tests

Run these checks after each calibration candidate:

1. **Residual mean and RMS**
   - Heat residual should be centered near zero.
   - Vapour residual should not require persistent hidden source/sink.
   - CO2 residual should not require persistent unmeasured dosing or sink.

2. **Residual autocorrelation**
   - Long positive/negative runs suggest missing slow states or sensor drift.
   - White-ish residuals are more consistent with noise.

3. **Input correlation**
   - Correlate residuals with weather and controls:
     - radiation
     - outside temperature
     - outside humidity
     - wind speed
     - roof opening
     - screen closure
     - heating power or pipe temperature
     - lighting power
     - CO2 injection
     - crop transpiration and CO2 uptake

4. **Lagged correlation**
   - Use lags such as 5, 10, 30, 60 and 120 minutes.
   - Lagged lighting/pipe correlations suggest missing thermal storage.
   - Lagged CO2 correlations suggest dosing memory or sensor mixing.
   - Lagged vapour correlations suggest moisture storage/condensation.

5. **Regime-conditioned summaries**
   - day/night
   - lighting on/off
   - heating on/off
   - screen open/closed
   - roof open/closed
   - CO2 dosing on/off
   - high/normal humidity
   - low/high radiation
   - early/mid/late crop stage

6. **Cross-period consistency**
   - If one parameter set only works in the first period, it is not reliable.
   - Use many independent 24 h windows as the primary quality comparison.
   - Treat 3-7 day runs as drift diagnostics rather than the main acceptance
     criterion, because perturbations and hidden controls accumulate in dynamic
     states.
   - If increment errors pass but level errors fail, prioritize slow states,
     boundary conditions or sensor offsets.
   - If level errors pass but residuals are structured, the model may be
     numerically close for the wrong reason.

## Diagnostic Decision Rules

| Residual pattern | Likely uncertainty | Calibration/model action |
| --- | --- | --- |
| Heat residual correlated with lighting-on | lamp heat partition, fixture cooling, radiation split | calibrate lamp convective/radiative/PAR/FIR fractions; add LED cooling sink |
| Heat residual correlated with heating-on or pipe temperature | pipe heat transfer, water-side dynamics, pipe thermal mass | split pipe radiation/convection; add pipe/water-side state |
| Heat residual correlated with screen closure at night | screen insulation, leakage, sky/cover boundary | calibrate screen thermal resistance; split cover/screen/floor states |
| Vapour residual correlated with high RH and screen closed | condensation, moisture storage, hidden dehumidification | add screen/floor moisture storage; calibrate condensation before hidden equipment |
| Vapour residual correlated with radiation and crop transpiration | crop transpiration/photosynthesis | calibrate crop conductance/LAI using AGC/crop data |
| CO2 residual correlated with injection-on | duty cycle, dosing capacity, local mixing | calibrate CO2 pulse/memory/local sensor layer |
| CO2 residual correlated with roof opening/wind | ventilation exchange or leakage | calibrate vent geometry and CO2 ventilation loss |
| Residual sign changes by period, not regime | parameter non-stationarity, management changes, sensor drift | add dated project events or sensor drift model |
| Increment error low but level bias high | slow states, boundary initial conditions, sensor bias | initialize cover/screen/floor/local CO2 states; add observation bias checks |
| Residuals centered but state RMSE high | observation noise or missing initial state | check sensor uncertainty and initial condition ensemble |

## Workflow For Calibration Direction

1. Run measured replay with candidate parameters.
2. Write `timeseries.csv`, `residuals.csv`, `humidity_control_inference.csv`
   and validation report.
3. Run period sufficiency and reliability gates.
4. Run bias diagnostics by period and regime.
5. Compute residual-input and lagged residual-input correlations.
6. Classify dominant residual signatures using the decision table above.
7. Choose the next smallest physical model change.
8. Recalibrate on multiple independent 24 h periods. Use coordinate search for
   small local checks and Optuna for wider non-linear searches with bounded,
   physically plausible spaces.
9. Accept only if:
   - level errors improve,
   - increment errors do not regress,
   - residual RMS decreases or becomes less structured,
   - parameter values remain physically plausible,
   - HPS and LED do not contradict the same mechanism.

## Implemented Residual Correlation Diagnostics

GreenFlux now includes a residual correlation diagnostic module:

```text
greenflux.analysis.residual_diagnostics
  GreenLightResidualCorrelationDiagnostic
  ResidualInputCorrelation
  ResidualRegimeSummary
  diagnose_residual_input_correlations()
  write_residual_correlation_report()
```

The public API names are:

- `diagnose_residual_input_correlations()`
- `write_residual_correlation_report()`
- `GreenLightResidualCorrelationDiagnostic`
- `ResidualInputCorrelation`
- `ResidualRegimeSummary`

Inputs:

- GreenLight multi-period validation summary
- optional GreenLight weather/control records for richer input signals
- residual time series reconstructed from each period result
- selected weather/control/crop variables
- lag grid
- operating-regime filters

Outputs:

- ranked residual-input correlations
- lagged correlation table
- per-regime residual summaries
- candidate mechanism labels
- recommended calibration target list

This keeps causal inference grounded in physics. Correlation is not proof of a
cause, but structured residual correlation is strong evidence about where the
next model improvement should be aimed.

Command-line usage for the current GreenLight staged Optuna artifacts:

```bash
uv run python examples/diagnose_greenlight_residual_correlations.py \
  --installation HPS \
  --parameters outputs/calibration/greenlight_hps_multi_period_optuna_staged_12p120/parameters.json \
  --period-days 1 \
  --stride-days 7 \
  --max-periods 12 \
  --output-dir outputs/validation/greenlight_hps_residual_correlations_staged_12p120

uv run python examples/diagnose_greenlight_residual_correlations.py \
  --installation LED \
  --parameters outputs/calibration/greenlight_led_multi_period_optuna_staged_12p120/parameters.json \
  --period-days 1 \
  --stride-days 7 \
  --max-periods 12 \
  --output-dir outputs/validation/greenlight_led_residual_correlations_staged_12p120
```

The diagnostic currently correlates inferred heat, vapour and CO2 residuals
against:

- replay controls: roof opening, screen closure, lighting, heating and CO2
  injection;
- weather records: outside temperature/RH, radiation, wind, vent positions,
  pipe temperatures and raw CO2 signal;
- crop and balance signals: crop transpiration, CO2 exchange, LAI, simulated
  condensation and humidity-equipment controls when present.

The default lag grid is 0, 5, 10, 30, 60 and 120 minutes. Positive lag means
the input happened before the residual being scored.

## Latest Staged-Optuna Residual Findings

These diagnostics were run after the 12-period staged Optuna calibration.

| Installation | Residual samples | Strongest residual-input structure | Interpretation |
| --- | ---: | --- | --- |
| HPS | 2870 | CO2 residual with CO2 injection signal at 5 min lag, `r=0.395`; heat residual with heating power at 0 min, `r=-0.290` | CO2 timing/memory remains structured after calibration. Heating/pipe dynamics also leave a detectable heat residual signature. |
| LED | 3444 | CO2 residual with CO2 injection signal at 5 min lag, `r=0.485`; heat residual with heating power at 0 min, `r=-0.239` | CO2 pulse/timing/local sensor behaviour still dominates residual structure. Heating-off thermal bias remains important. |

Regime residual means are small at aggregate level, which is good, but the
correlations show that residuals are not random. The next calibration work
should therefore remain targeted:

1. CO2 observation/dosing timing: add an explicit sampled/held dosing signal or
   observation lag before widening CO2 capacity again.
2. Heating and pipe dynamics: split pipe heat transfer into fast convective and
   slower radiative/water-side components.
3. LED night/heating-off boundary states: initialize or model screen/cover/floor
   slow states before adding latent equipment.
4. Vapour storage: prioritize screen/floor moisture state over calibrated
   dehumidifier/fogging unless metadata confirms those devices.
