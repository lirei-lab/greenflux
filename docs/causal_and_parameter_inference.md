# Causal And Parameter Inference

GreenFlux should support causal analysis and parameter estimation, but these
capabilities should enter as optional analysis backends instead of core
simulation dependencies.

The simulator's core job is to produce physically coherent trajectories with
known states, controls, equipment responses, weather forcing and fluxes. Causal
and optimization frameworks should then consume those trajectories to answer
well-scoped questions.

## Local Status

Current GreenFlux capabilities:

- deterministic parameter grids in `greenflux.analysis.sensitivity`
- bounded SciPy minimization in `greenflux.analysis.optimization`
- optional Optuna bounded optimization through `greenflux[optimization]`
- GreenLight replay calibration workflows
- crop calibration workflows
- dynamic validation metrics: level error, increment error, drift and horizon
  windows
- residual attribution for hidden heat, vapour and CO2 source/sink terms
- project-local outputs with state, actuation, crop and flux time series

Current gaps:

- no causal graph or structural causal model API
- no treatment/outcome/confounder schema
- no causal discovery workflow
- no posterior/uncertainty-oriented calibration workflow

See `docs/uncertainty_and_residual_diagnostics.md` for the current uncertainty
inventory and the residual-correlation workflow used to decide whether model
errors still contain structured information after calibration.

## Parameter Estimation Recommendation

### Keep SciPy For Local Calibration

SciPy remains appropriate for small, smooth or moderately sized bounded
calibration problems:

- envelope heat-transfer correction
- ventilation coefficients
- CO2 duty/capacity multipliers
- condensation/dehumidification multipliers
- crop scalar multipliers

It is deterministic, familiar and already integrated.

### Add Optuna As The Next Optional Backend

Optuna is the best next backend for GreenFlux calibration because greenhouse
parameter spaces will become conditional and multi-regime:

- use one search branch when dehumidification is present
- use another branch when CO2 injection is pulse-based
- tune different screen/ventilation coefficients by installation
- optimize multi-objective climate/crop/resource losses
- prune expensive simulation trials
- store and resume studies

Recommended package design:

```text
greenflux.analysis.optimization
  BoundedParameter
  BoundedOptimizationResult
  minimize_bounded_parameters       # SciPy backend
  optimize_bounded_parameters_optuna # optional Optuna backend
```

Optuna should live behind an optional extra such as:

```toml
optimization = ["optuna>=4"]
```

Do not make Optuna a required dependency. The core simulator should stay small.

Current status: Optuna is integrated as an optional backend for bounded
parameters and is now available in the multi-period GreenLight calibration
workflow:

```bash
uv run --extra optimization python examples/calibrate_greenlight_multi_period.py \
  --installation HPS \
  --period-days 1 \
  --stride-days 14 \
  --max-periods 8 \
  --backend optuna \
  --optuna-trials 120
```

Use Optuna when the objective is evaluated over many independent 24 h windows
and the residual/bias diagnostics have identified plausible mechanisms and
bounds. Do not use a large unconstrained search as a substitute for physics:
the best trials should still be accepted only if level errors, increment
errors, residuals and parameter plausibility all improve together.

### Later: Bayesian Calibration

For uncertainty quantification, use a Bayesian workflow later, probably through
PyMC or CausalPy/PyMC models. This is useful for credible intervals on inferred
hidden flows, but it is heavier than needed for the next calibration step.

Bayesian optimization and Bayesian posterior calibration are different tools:

- Optuna/TPE is useful now for efficient black-box search over bounded
  parameters.
- Bayesian posterior calibration is useful later for uncertainty intervals,
  parameter identifiability and probabilistic scenario generation.

GreenFlux should first stabilize multi-period Optuna calibration, then add
posterior workflows for the smaller subset of parameters that remain
identifiable after residual diagnostics.

## Causal Inference Recommendation

### Start With A GreenFlux Causal Schema

Before adopting a causal library, define our own project-level causal schema:

```text
weather forcing -> greenhouse state
actuation command -> equipment response -> greenhouse state
greenhouse state -> crop fluxes -> crop state
hidden control/equipment residual -> greenhouse state
sensor model -> measured variables
```

This schema should identify:

- treatment variables: heating, vents, screens, lighting, CO2 injection,
  dehumidification, irrigation
- outcomes: temperature, vapour pressure, CO2, crop growth, resource use,
  anomaly score
- confounders: weather, time of day, crop state, controller setpoints,
  previous state
- mediators: equipment response, ventilation exchange, crop transpiration,
  CO2 uptake
- hidden variables: unobserved controller logic, sensor bias, unmeasured
  dehumidification, leakage, mixing volume

### Use DoWhy For Explicit Assumption Checks

DoWhy is the most natural first causal-inference adapter because it makes the
causal graph and assumptions explicit, then separates modeling, identification,
estimation and refutation. That matches GreenFlux's goal: avoid treating
correlation as causality when controllers and hidden equipment affect the data.

Recommended use cases:

- effect of CO2 injection on measured CO2 after adjusting for ventilation and
  previous CO2
- effect of screen closure on heat loss after adjusting for outside weather and
  heating state
- effect of ventilation on vapour pressure after adjusting for crop
  transpiration, outside humidity and temperature
- effect of lighting on air temperature and crop assimilation through heat and
  radiation mediators

DoWhy should be an optional adapter, not a core dependency.

### Use Causal Discovery Only As Exploratory Evidence

Causal discovery packages such as causal-learn can help propose edges from
large generated datasets, but observational greenhouse data are strongly
confounded by controllers, setpoints and hidden equipment. Discovery results
must therefore be treated as hypotheses, not proof.

Recommended use:

- compare learned graphs against the physics graph
- find unexpected lagged associations
- flag candidate hidden variables
- prioritize residual attribution studies

Do not let causal discovery overwrite the physical model.

### Do Not Start With EconML/CausalML

EconML and CausalML are useful for heterogeneous treatment effects and uplift
modeling, but they are not the first need. GreenFlux first needs explicit
causal graphs, residual attribution and generated treatment/intervention
datasets. Heterogeneous effect estimation can come after that.

### CausalPy Is Useful Later For Interventions

CausalPy is attractive for quasi-experiments such as interrupted time series,
synthetic controls and difference-in-differences. It becomes useful when we
have project runs with known interventions:

- dehumidifier added at a known date
- CO2 controller changed
- screen strategy changed
- sensor replacement or calibration event

## Residual Attribution Workflow

The immediate goal is not full causal automation. The first implemented step is to
turn model gaps into interpretable inferred residuals:

```text
observed state change
  - simulated known physics
  = inferred hidden forcing
```

Priority residuals:

- inferred heating correction `W m-2`
- inferred dehumidification or condensation `kg m-2 s-1`
- inferred CO2 source/sink `mg m-2 s-1`
- inferred ventilation/leakage exchange `m3 m-2 s-1`
- inferred sensor bias or drift

Those residuals then become candidate hidden causes for causal analysis.

Implemented utility:

```python
from greenflux.analysis import attribute_greenhouse_unit_residual

residual = attribute_greenhouse_unit_residual(
    previous_state,
    observed_next_state,
    simulated_step,
    greenhouse_unit.parameters,
    dt_s=300.0,
)
```

GreenLight measured-replay validation also writes residual attribution outputs
directly:

```text
validation/
  timeseries.csv
  residuals.csv
  report.md
```

The validation report includes a residual attribution table, and the replay
calibration `parameters.json` includes the same residual summary for automated
comparison between calibration runs.

Use these fields as calibration diagnostics:

- `inferred_heat_correction_w_m2`: positive values suggest missing heat gain,
  underestimated heating, underestimated solar gain or overestimated losses.
- `inferred_vapour_source_kg_m2_s`: positive values suggest missing
  humidification/transpiration; negative values suggest missing
  dehumidification, condensation or ventilation sink.
- `inferred_co2_source_mg_m2_s`: positive values suggest missing CO2
  injection or underestimated outside/mixing source; negative values suggest
  missing crop uptake, ventilation or other sink.

These residual time series should be summarized by regime before calibration:

- day/night
- vents open/closed
- screen open/closed
- lighting on/off
- high/low outside humidity
- crop growth stage

Persistent residual structure in one regime is better evidence for a missing
equipment/control mechanism than a single aggregate RMSE.

Residuals should also be checked against model inputs. The goal is to decide
whether remaining errors behave like random uncertainty or still contain
diagnostic structure. Strong residual correlation with lighting, heating,
screens, vents, humidity, CO2 dosing, crop fluxes or time lags should trigger a
targeted model/calibration change before adding broader parameter search. See
`docs/uncertainty_and_residual_diagnostics.md` for the decision table.

## Calibration With Residual Objectives

The recommended calibration objective is layered:

```text
loss =
  state level error
  + state increment error
  + inferred hidden flux penalty
  + parameter prior penalty
```

Example objective skeleton:

```python
from greenflux.analysis import BoundedParameter, OptunaOptimizationOptions
from greenflux.analysis import optimize_bounded_parameters_optuna

parameters = (
    BoundedParameter("envelope_u_w_m2_k", 4.5, 2.0, 8.0),
    BoundedParameter("co2_capacity_m", 4.0, 2.0, 8.0),
)

result = optimize_bounded_parameters_optuna(
    objective,
    parameters,
    options=OptunaOptimizationOptions(trials=120, sampler_seed=4),
)
```

The objective should reward physically coherent explanations:

- lower temperature, vapour and CO2 increment errors
- residuals centered near zero after known equipment is modeled
- residual signs that agree with known missing equipment before it is modeled
- moderate parameter movement unless data strongly support a change

GreenFlux now uses this strategy in the default GreenLight environment
calibration. The objective includes level errors and moderate residual
penalties:

```python
GreenLightCalibrationObjective(
    vapour_pressure_weight=1.0,
    heat_residual_weight=0.15,
    vapour_residual_weight=0.15,
    co2_residual_weight=0.15,
)
```

The residual terms are normalized by physical scales:

- heat residual RMS: `10 W m-2`
- vapour residual RMS: `3e-6 kg m-2 s-1`
- CO2 residual RMS: `0.75 mg m-2 s-1`

This does not replace state-error calibration. It prevents the optimizer from
choosing parameters that look acceptable in aggregate while requiring large
unexplained heat, vapour or CO2 sources at each dynamic step.

The first residual-aware GreenLight checks confirm the trade-off expected from
this objective. On the 289-record HPS replay, hidden vapour residual RMS dropped
to `1.90e-6 kg m-2 s-1` while temperature RMSE stayed in a usable range
(`2.74 C`). On LED, hidden CO2 residual RMS dropped to `0.517 mg m-2 s-1`,
but CO2 level RMSE remained high (`176 ppm`). That pattern is useful: it tells
us when a parameter search is making the dynamic balance cleaner, and when a
structural mechanism such as CO2 mixing/distribution is still missing.

## Recommended Implementation Order

1. Done: add residual attribution utilities for heat, vapour and CO2 balances.
2. Done: add an Optuna backend for bounded parameter search.
3. Done: add staged Optuna search spaces for thermal/ventilation, CO2 and
   vapour-condensation groups in the multi-period GreenLight workflow.
4. Add a causal schema/dataframe exporter for project results.
5. Add residual-input and lagged residual-input correlation diagnostics.
6. Add conditional Optuna search spaces for optional equipment only when
   residual evidence or metadata supports that equipment.
7. Add a DoWhy adapter for explicit graph-based causal-effect checks.
8. Add fault/sensor perturbation datasets with known interventions.
9. Add causal discovery as exploratory comparison against the physical graph.
10. Add CausalPy/EconML/CausalML only when the project has enough intervention
   datasets to justify treatment-effect workflows.

## Dependency Policy

Recommended optional extras:

```toml
optimization = ["optuna>=4"]
causal = ["dowhy>=0.12"]
causal-discovery = ["causal-learn>=0.1"]
```

These should not be added to `all` until Python-version compatibility and
dependency weight are verified in CI.
