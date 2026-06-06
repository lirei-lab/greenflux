# Model Coupling And Equipment Audit

Audit date: 2026-06-05

This audit checks whether GreenFlux model equations, project definitions,
equipment construction and calibration parameters are traceable enough for the
current measured-replay validation stage.

## Summary

GreenFlux is structured around reusable project definitions: site, geometry,
weather, envelope, ventilation, lighting, screens, humidity equipment, CO2
equipment, irrigation and crop are defined in `greenflux.projects.schema`, then
assembled by `greenflux.projects.builder` into executable system models. This
is the right direction for a public simulator because project JSON files can
carry calibrated physical parameters without depending on vendor repositories or
private scripts.

The latest audit found three implementation gaps:

- physical constants were duplicated across model modules;
- equipment capacities were sometimes expressed through inline divisions rather
  than an explicit sizing basis;
- multi-period Optuna calibration did not search all parameters already
  available in the single-replay environmental calibration path.

These gaps have been addressed for the core simulator:

- `greenflux.constants` now contains shared temperature, CO2, air, water-vapour,
  latent-heat, humidity-equipment and day/hour constants.
- `greenflux.equipment.sizing` now exposes floor-area capacity conversion
  helpers for equipment models normalized by greenhouse floor area.
- GreenLight CO2 tank capacity is now constructed from an absolute capacity and
  converted through the sizing helper.
- Multi-period Optuna now searches ventilation area/discharge/resistance, CO2
  capacity/loss/timing/pulse/local-mixing parameters and dynamic cover
  condensation parameters.

## Coupling Status

The calibrated `GreenhouseUnit` model has explicit coupling between:

- heat balance: solar, lighting, pipe heating, envelope heat loss, ventilation
  heat exchange and dehumidifier sensible heat;
- vapour balance: crop transpiration, outside weather humidity, ventilation,
  prescribed sinks/sources, cover/screen/floor condensation, dehumidifier
  removal and fogging addition;
- CO2 balance: dosing equipment, crop CO2 exchange, outside CO2, ventilation
  loss and optional local sensor mixing;
- crop state: PAR, air temperature and CO2 feed photosynthesis and development,
  while crop transpiration and CO2 uptake feed environmental balances;
- crop water limitation: `crop_water_stress` can reduce both transpiration and
  carbon assimilation, providing the native coupling point for future
  irrigation/substrate and AquaCrop-style water-productivity validation.

The `GreenhouseUnitFluxes` contract exposes the main exchange terms, including
crop transpiration, crop CO2 exchange, ventilation exchange, condensation,
dehumidifier/fogging flows and local/global CO2. This is enough to reconstruct
state residuals and diagnose whether climate errors are associated with missing
heat, vapour or CO2 forcing.

## Hardcoding Review

Core physical constants are now centralized. Remaining repeated numeric values
should be interpreted as:

- model coefficients or empirical parameters that belong to the specific
  equation, for example canopy resistance coefficients;
- dataset or experiment values, for example GreenLight floor area and tank
  capacity;
- test fixture values;
- legacy aggregate `Greenhouse_1` bridge terms that are still documented as
  empirical compatibility equations rather than the primary calibrated model.

Project-specific values must stay in project JSON, calibration profile JSON or
dataset adapters. Physical constants and unit conversions must stay in
`greenflux.constants`. Equipment total-to-area conversions should go through
`greenflux.equipment.sizing`.

## Equipment Construction And Sizing

Equipment construction is generally coherent:

- ventilation definitions build `RoofVent`, `FanVentilator` and infiltration
  models;
- humidity definitions build optional `Dehumidifier` and `FoggingSystem`
  models only when capacity is positive;
- CO2 definitions build tank or flue-gas sources and apply capacity
  multipliers at construction time;
- CO2 local mixing is a separate equipment definition, not hidden inside the
  balance equation;
- crop and irrigation definitions are independent project components.

Sizing rule:

- equipment capacities used by balances should be normalized by floor area only
  at a documented boundary;
- absolute capacities from a datasheet or dataset should be converted with
  `capacity_per_floor_area(total_capacity, floor_area_m2)`;
- project schemas should store normalized capacities when the equipment model
  itself operates per m2, but reports should document the source absolute value
  when available.

## Optuna Coverage

The multi-period Optuna backend now covers these parameter groups:

- thermal: pipe heat multiplier and effective envelope U;
- ventilation: opening scale, roof area multiplier, discharge coefficient and
  flow-resistance coefficient;
- CO2 equipment: injection duty, source capacity multiplier, ventilation-loss
  multiplier, injection timing blend, pulse gain and pulse time constant;
- CO2 distribution: local volume fraction, local exchange rate, injection
  capture fraction and sensor global weight;
- vapour sinks: static condensation multiplier and dynamic cover-condensation
  gate/area/temperature/response/heat-exchange parameters.

The default wide Optuna search is complemented by `backend=optuna-staged`,
which optimizes these same parameters in physically ordered groups:

1. thermal and ventilation parameters;
2. CO2 source, timing, local distribution and sensor mixing;
3. vapour and cover-condensation parameters.

The staged backend was run on 12 independent 24 h GreenLight windows with 120
trials per stage. HPS improved from the previous 12-window Optuna score
`7.2419` to `6.9204`; LED improved from `4.9728` to `4.6002`. Both runs still
failed the reliability gate because absolute temperature, vapour and CO2 level
errors remain too large, but the increment and residual layers are mostly
coherent. That is the current calibration boundary: the simulator dynamics are
usable for short replay windows, while level biases still point to missing
boundary states, sensor alignment or undocumented actuator effects.

Humidity equipment capacities are intentionally not part of the default
multi-period Optuna search yet. The holdout comparison showed that inferred
humidity policies did not generalize for GreenLight, while local CO2 mixing was
more consistently supported. Dehumidifier/fogging capacities should be added to
the main calibration only when measured equipment metadata or robust residual
evidence supports them.

## Modeling Risks

Known risks to keep visible:

- fogging contributes vapour and now subtracts its latent evaporative cooling
  from the air sensible-energy balance in both fixed-step and IVP greenhouse
  unit paths. The remaining simplification is that the commanded fogging mass
  is assumed to evaporate into the zone immediately;
- dehumidifier energy treatment is simplified: removed vapour, electric power
  and sensible heat are reported, but full latent heat release/rejection depends
  on equipment topology and needs a richer model before being calibrated;
- dynamic cover condensation can worsen holdout validation if it duplicates the
  static condensation sink, so it should be fitted with residual/regime checks;
- outside CO2 is currently fixed to a standard 400 ppm in GreenLight replay
  because the measured dataset does not provide outside CO2;
- local CO2 mixing improves dosing-regime diagnostics but can hide sensor
  placement issues if accepted only from level RMSE.
- crop water stress is now an explicit coupling input, but most project replay
  workflows still need irrigation, drainage and substrate data before that
  stress can be inferred rather than prescribed.

## Next Technical Priorities

1. Add an explicit humidity-equipment energy policy so dehumidifier heat
   rejection, fogging evaporation efficiency and non-instantaneous mist losses
   are physically selectable and testable.
2. Move outside CO2 from a replay adapter default into project/site/weather
   configuration when datasets provide it.
3. Diagnose staged-Optuna residuals by regime and input correlation to decide
   whether the remaining level bias is driven by weather offsets, screen/floor
   storage, outside CO2, sensor placement or undocumented equipment.
4. Add balance-level acceptance tables for each calibrated artifact, including
   residual-input correlations by regime.
5. Keep `Greenhouse_1` as an empirical reference bridge, but do not use its
   compatibility coefficients as the architectural target for the public SDK.
6. Drive crop water stress from `greenflux.rootzone` and AGC irrigation/drain
   data before adding optional AquaCrop-OSPy benchmark adapters.
