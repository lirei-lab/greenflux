# Hierarchical Calibration Strategy

GreenFlux calibration should be layered. A full crop cycle is necessary, but it
should not be the only calibration objective. Long biological horizons
accumulate unknown perturbations, controller choices, sensor biases and weather
errors. If every parameter is fitted against the full cycle at once, the
optimizer can improve yield by hiding climate, CO2 or humidity errors in crop
parameters.

The accepted strategy is therefore:

```text
short climate windows -> multi-day resource windows -> full crop cycle -> phase holdout
```

The implementation lives in `greenflux.analysis.hierarchical_calibration`.

## Layer 1: Short Climate And Balance Dynamics

Purpose:

- calibrate fast environmental states
- preserve heat, vapour and CO2 balance signs
- catch controller timing and actuator-response errors

Typical horizon:

- many independent 24 h windows
- sampled across cold/warm, sunny/cloudy, lighting on/off, CO2 dosing on/off
  and high-humidity periods

Calibrated mechanisms:

- envelope heat loss
- pipe heat transfer
- ventilation area/discharge/resistance
- CO2 capacity, timing, local mixing and ventilation loss
- condensation and humidity sinks only when residual evidence supports them

Blocking checks:

- temperature, RH, vapour pressure and CO2 level errors
- increment errors
- hidden heat/vapour/CO2 residuals
- regime sufficiency
- crop plausibility checks that prevent absurd LAI/transpiration feedbacks

This layer should usually wrap `GreenLightReliabilityAssessment` through
`climate_replay_layer`.

## Layer 2: Multi-Day Resource And Actuation Consistency

Purpose:

- validate accumulated resources and equipment duty cycles
- detect controller or equipment size mismatch
- expose slow drift without letting it dominate short-state calibration

Typical horizon:

- 3-7 day windows
- overlapping or non-overlapping, depending on data availability

Targets:

- heating energy
- lighting electricity
- CO2 consumption
- irrigation volume
- drainage
- dehumidification/fogging duty
- vent/screen/lighting duty fractions

Blocking checks:

- energy/resource bias by window
- physically plausible duty cycles
- no resource improvement that worsens climate residuals

This layer can be built with `resource_window_layer`.

For measured AGC-style daily resource files, GreenFlux now provides a reusable
macro path:

- load records with `load_agc_resource_records`
- summarize them with `summarize_agc_resources`
- gate them with `assess_resource_macro_statistics`
- wrap the result with `resource_macro_layer`

This currently validates data coverage and physical plausibility of accumulated
heat, electricity, CO2, irrigation and drainage. A stricter model-vs-measured
resource-fit layer should be added when the executable equipment models expose
comparable simulated heat, electricity, CO2 dosing and water flows over the same
windows.

For executable simulations, use `ResourceFluxSample` or
`greenhouse_unit_resource_flux_sample` to integrate simulated rates into the
same units:

- W m-2 heat/electricity -> kWh m-2
- mg CO2 m-2 s-1 -> kg CO2 m-2
- kg water m-2 s-1 -> L water m-2

Then compare measured and simulated totals with
`compare_resource_macro_statistics` and wrap the result with
`resource_fit_layer`. This is the preferred promotion gate once the project run
contains simulated resource flows over the same horizon as the measured
resource table.

## Layer 3: Full Crop Cycle Macro Statistics

Purpose:

- calibrate slow biological states
- validate that generated datasets have useful crop signal
- ensure crop parameters do not compensate for climate errors

Typical horizon:

- complete cultivation cycle where possible
- otherwise biologically meaningful phases with explicit caveats

Targets:

- LAI
- leaf, stem, fruit and harvested biomass
- fresh and dry yield
- harvest timing
- fruit load
- integrated photosynthesis and respiration
- crop CO2 uptake
- transpiration and water stress

Required macro diagnostics:

- driver variation and contribution shares for PAR, CO2, temperature and water
  stress
- phase summaries for vegetative, flowering/fruit set, fruit loading, stable
  harvest and end-cycle periods
- yield and biomass checks that do not hide climate residual failures

This layer should use `greenflux.analysis.crop_statistics` and can be wrapped
with `crop_cycle_layer`.

## Layer 4: Phase Holdout And Promotion

Purpose:

- prevent overfitting to one season or one growth phase
- decide whether a parameter set can be promoted to a project baseline

Recommended phase split:

- vegetative establishment
- flowering and fruit set
- fruit load buildup
- stable harvest
- end-of-cycle stress or senescence

Implementation:

- define windows with `CropPhaseWindow`
- summarize a continuous crop run with `summarize_crop_phases`
- wrap the phase checks with `crop_phase_holdout_layer`

Promotion rule:

- A model can be accepted for short-horizon ML/control data only if Layer 1
  passes.
- A model can be accepted for resource studies only if Layers 1 and 2 pass.
- A model can be accepted for crop-cycle data generation only if Layers 1, 2
  and 3 pass.
- A model can be published as a calibrated project baseline only if all
  blocking layers pass or the failed scope is explicitly excluded.

## Implementation Pattern

Example:

```python
from greenflux.analysis import (
    CropPhaseWindow,
    HierarchicalCalibrationAssessment,
    climate_replay_layer,
    crop_cycle_layer,
    crop_phase_holdout_layer,
    resource_fit_layer,
    resource_macro_layer,
    summarize_crop_phases,
)

phases = summarize_crop_phases(
    crop_summary,
    (
        CropPhaseWindow("vegetative", 0.0, 20.0),
        CropPhaseWindow("fruit_load", 20.0, 55.0),
        CropPhaseWindow("stable_harvest", 55.0, 100.0),
    ),
)

assessment = HierarchicalCalibrationAssessment(
    model_id="greenlight_hps_bleiswijk",
    layers=(
        climate_replay_layer(short_window_reliability),
        resource_macro_layer(resource_macro_assessment, resource_statistics),
        resource_fit_layer(resource_comparison_assessment),
        crop_cycle_layer(crop_macro_assessment, crop_macro_statistics),
        crop_phase_holdout_layer(phases),
    ),
)
```

Use `resource_window_layer(horizon_days=..., checks=...)` instead when the
project has explicit model-vs-measurement resource-bias checks over rolling
windows.

The resulting object has:

- `accepted`
- `decision`
- `score`
- `failed_layers`
- `as_dict()`

Outputs can be written with:

```python
from greenflux.analysis import write_hierarchical_calibration_outputs

write_hierarchical_calibration_outputs(assessment, "outputs/validation/hierarchical")
```

## Practical Rule

Do not fit all parameters on the full crop cycle at once.

Use the full cycle to calibrate and validate slow crop/resource parameters.
Keep fast climate and controller dynamics anchored by many short, statistically
sufficient windows.
