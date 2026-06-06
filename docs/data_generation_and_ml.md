# Data Generation And ML Workflows

GreenFlux should be usable as more than a greenhouse simulator. Its role is to
produce physically coherent datasets that let researchers and developers test
machine-learning, control and sensor algorithms before deploying them on real
greenhouse systems.

The package should therefore keep two promises at the same time:

1. Generated data must remain grounded in interpretable physical balances.
2. Generated datasets must be structured enough for downstream algorithmic
   workflows.

## Target Algorithm Families

### Unsupervised Anomaly Detection

GreenFlux can generate normal operating traces and controlled abnormal traces
for methods that learn without labelled real faults:

- reconstruction models such as autoencoders
- density and distance methods
- change-point detection
- state-space residual monitoring
- graph-based consistency checks between sensors and actuators

Useful outputs include climate states, actuator commands, equipment power,
crop fluxes, CO2 exchange, vapour balances, weather forcing and dynamic
validation metrics.

### Fault Detection And Diagnosis

The simulator should support repeatable fault injection. Faults should be
represented as explicit scenario or project perturbations rather than hidden
changes in equations.

Priority fault families:

- sensor bias, drift, freeze, dropout and increased noise
- actuator stuck-open/stuck-closed states
- degraded heating, lighting, ventilation, humidification or CO2 capacity
- screen leakage or misreported screen position
- cover heat-transfer changes caused by ageing, soiling or damage
- irrigation under-supply, over-supply and drainage blockage

Each fault dataset should store the fault type, start time, severity, affected
asset and affected measured variables.

Fault datasets should also support causal analysis: the injected fault is the
known intervention, the simulator state is the latent truth and the measurement
stream is what a detector or controller would observe. See
`docs/causal_and_parameter_inference.md` for the causal-schema and residual
attribution plan.

### Stochastic And Optimal Control

GreenFlux problems expose deterministic simulation environments today, but they
are intended to support stochastic and optimal control workflows:

- model-predictive control experiments
- stochastic weather and price scenarios
- robust policy evaluation
- resource-aware objective functions
- crop, energy, water and CO2 trade-off studies

The core control contract should stay physical: actions represent vent opening,
screen closure, lighting power, heating power, CO2 injection and humidity
source/sink terms. Higher-level controllers can then be layered above that
contract without changing the equipment model definitions.

### Observability And Sensor Optimization

GreenFlux should make it possible to ask which sensors are needed to recover or
predict important greenhouse states:

- indoor temperature, vapour pressure and CO2 observability
- crop-state observability from climate, PAR, CO2 and irrigation traces
- sensor placement and sensor subset selection
- value of redundant sensors under noise and dropout
- fault detectability under limited instrumentation

The required dataset shape is richer than a simple climate CSV. Runs should
export true simulated states, measured/sensor-corrupted states, actuator traces,
weather forcing and latent fluxes so observability algorithms can compare
available measurements against the hidden physical state.

## Dataset Design Principles

### Separate Truth From Measurement

Generated datasets should distinguish:

- **true state**: simulator internal state and physically computed fluxes
- **measurement**: sensor outputs after noise, bias, delay, missingness or
  quantization
- **control action**: commanded actuator value
- **equipment response**: achieved actuator or equipment output
- **exogenous forcing**: weather, tariffs, schedules and crop-management events

This separation prevents ML datasets from mixing model truth with what a real
greenhouse controller would actually observe.

### Prefer Project-Local Results

Project-specific studies should write results under:

```text
projects/<project_id>/results/<study_name>/<run_id>/
```

Reusable examples belong under `examples/`, but generated outputs belong under
project result folders or `outputs/` for generic examples. This keeps public
examples clean and lets each real greenhouse project carry its own provenance.

### Store Provenance

Every generated dataset should make it possible to recover:

- GreenFlux version
- project id and simulation case
- weather source
- calibration profile
- control policy or action schedule
- random seed, if stochastic perturbations are used
- injected faults, if any
- exported variables and units

### Use Dynamic Metrics, Not Only Pointwise RMSE

For dynamic greenhouse states, a good dataset generator needs to know whether
the simulator responds correctly, not only whether average levels match.
Validation should report:

- level RMSE/MAE/bias
- increment error on `x[t] - x[t-1]`
- increment-rate error normalized by step duration
- drift and final error
- horizon-window metrics
- operating-regime diagnostics
- physical residual checks for heat, vapour and CO2 balances
- crop macro statistics for LAI, biomass, photosynthesis, yield and driver
  contribution shares

These layers help separate bad initial conditions, slow drift, timing errors
and incorrect state-response dynamics.

For crop-coupled datasets, use
`greenflux.analysis.crop_statistics.analyze_crop_driver_variation` to report
whether PAR, CO2, temperature or water stress explain the macro crop variation.
This is especially important for controller studies: a controller should not be
judged only by final yield if the yield signal is actually dominated by an
uncontrolled weather or stress trajectory.

## Recommended Dataset Layers

| Layer | Purpose | Example variables |
| --- | --- | --- |
| Weather | Exogenous forcing | outdoor temperature, RH, wind, radiation |
| Actuation | Control inputs | vents, screens, heating, lighting, CO2 |
| Equipment | Physical response | heat output, lamp power, CO2 capacity |
| Climate state | Model state | air temperature, vapour pressure, CO2 |
| Crop state | Biological state | LAI, biomass pools, fruit, harvested mass |
| Fluxes | Balance terms | transpiration, ventilation, CO2 uptake |
| Sensors | Observable data | noisy or faulty measurements |
| Labels | Optional metadata | fault type, severity, regime, split |
| Metrics | Validation context | increments, drift, regime scores, crop macro statistics |

## Near-Term Implementation Targets

1. Add a first-class fault-injection layer for sensors and actuators.
2. Add sensor models with noise, bias, drift, dropout and latency.
3. Add dataset manifests that describe variables, units, provenance and fault
   metadata.
4. Add benchmark cases for anomaly detection and fault detection.
5. Add stochastic weather/control scenario sampling with explicit random seeds.
6. Add observability utilities for sensor-subset experiments.
7. Add residual-attribution and causal-schema exporters for hidden equipment,
   control and sensor effects.

These additions should build on the existing `projects`, `problems`,
`experiments`, `benchmarks`, `analysis` and `io` packages instead of replacing
the current architecture.
