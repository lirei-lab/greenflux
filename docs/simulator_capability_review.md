# Simulator Capability Review

Audit date: 2026-06-04

This review compares the current Python package against established greenhouse,
crop and building-energy simulation ecosystems. The goal is not to add optional
frameworks yet, but to identify what the package itself should implement next.
GreenFlux is also intended to become a reliable generator of physically
coherent datasets for anomaly detection, fault diagnosis, stochastic/optimal
control and sensor observability studies.

For a more detailed literature/state-of-art audit of the implemented equipment,
greenhouse environment and crop modules, see
`docs/equipment_environment_crop_fidelity_review.md`.

## References Reviewed

- GreenLight: open-source greenhouse and crop model focused on climate, crop and
  supplemental lighting interactions. It extends Vanthoor-style greenhouse
  models with top lights, interlights, grow pipes and blackout screens.
  <https://github.com/davkat1/GreenLight>
- GreenLight-Gym: reinforcement-learning benchmark environment based on
  GreenLight for high-tech greenhouse crop production control.
  <https://github.com/BartvLaatum/GreenLight-Gym>
- PCSE/WOFOST: Python Crop Simulation Environment with WOFOST, LINGRA and
  LINTUL3 implementations, plus weather, soil and agromanagement providers.
  <https://pcse.readthedocs.io/>
- AquaCrop-OSPy: Python implementation of FAO AquaCrop-OS, focused on crop-water
  productivity and water stress.
  <https://github.com/aquacropos/aquacrop>
- DSSAT/CSM: modular crop modeling ecosystem covering many crops with shared
  soil, weather and management modules.
  <https://dssat.net/about/>
- TRNSYS greenhouse studies: building-energy-style greenhouse models typically
  include weather/operation data, greenhouse construction, radiation,
  ventilation/infiltration, ground coupling and crop components.

## Current Strengths

- Physics-first greenhouse climate components:
  - air, top air, cover, floor, canopy, thermal screen and solar balance helpers
  - heat, vapour and CO2 transfer equations
  - ventilation, condensation, evaporation, radiation and convection helpers
- Tomato crop implementation:
  - compact and staged fruit models
  - measured AGC crop/yield comparison for tomato calibration
  - crop time-series export to CSV/xarray
- HVAC and energy foundations:
  - CHP, heat pump, hot-water storage and simple controls
  - lighting and heating energy accounting
- Developer architecture:
  - domain packages
  - residual graph primitives
  - port-level graph builders
  - scenario CLI and configuration layer

## Main Missing Capabilities

### Equipment and Actuators

Compared with GreenLight and TRNSYS-style greenhouse models, the package still
needs a richer equipment catalog:

- Heating:
  - boiler models
  - pipe loops with supply/return temperatures as connected circuits
  - grow pipes inside the canopy
  - mixing valves, pump curves and control valves
  - buffer tank dispatch linked to heating circuits
- Lighting:
  - separate HPS, LED top-light and LED interlight models
  - spectral split into PAR, NIR and FIR
  - dimming and blackout-light-pollution control
  - lamp heat distribution to air, canopy, screen, cover, floor and pipes
- Screens and envelope:
  - blackout screen in addition to thermal screen
  - insect/shade screens
  - optical and thermal material parameter catalog
  - multi-layer covers and cover ageing/soiling coefficients
- Ventilation and cooling:
  - roof and side vent geometry models
  - fan ventilation
  - pad-and-fan evaporative cooling
  - fogging/misting
  - leakage/infiltration as a separate subsystem
- Humidity and CO2:
  - active dehumidifier model with latent/sensible energy balance
  - heat recovery ventilation
  - CO2 tank/boiler/flue-gas source models
  - CO2 distribution and dosing control constraints
- Irrigation and fertigation:
  - irrigation events and drippers
  - substrate/root-zone water balance
  - drainage/reuse
  - EC/pH/nutrient state placeholders
  - salinity and fertility stress hooks

### Crop Models

Compared with PCSE, AquaCrop and DSSAT, crop coverage is currently narrow:

- only tomato is implemented
- no general crop registry or crop parameter database
- no soil/substrate water stress coupled to crop growth
- no nutrient or salinity stress
- no cultivar/phenology parameter catalog
- limited management operations:
  - planting/transplanting
  - pruning
  - truss management
  - harvest rules
  - crop density changes
- no quality/yield-grade outputs:
  - fresh weight
  - dry matter percentage
  - fruit size distribution
  - marketable yield

### Scenario and Data Layer

Other mature crop simulators invest heavily in input data management. The
package should add:

- experiment/scenario schema with:
  - crop calendar
  - equipment inventory
  - control strategy
  - management events
  - energy tariffs
  - CO2 and water resource constraints
- reusable parameter libraries:
  - greenhouse geometry/materials
  - lamps
  - screens
  - heating pipes
  - crops/cultivars
  - substrate/root-zone
- validation datasets:
  - tomato crop trace
  - greenhouse climate trace
  - equipment energy trace
  - full greenhouse project simulations driven by measured GreenLight weather
    and actuator states

### Dataset, Fault and Sensor Layer

To support ML, control and observability workflows, the package should also
add:

- sensor models:
  - bias, noise, drift, dropout, freeze and latency
  - separate true-state and measured-state streams
  - sensor metadata and units
- fault injection:
  - actuator stuck or degraded response
  - equipment capacity degradation
  - sensor faults
  - envelope or screen leakage changes
  - irrigation and CO2 distribution faults
- dataset manifests:
  - project, case, weather and calibration provenance
  - fault metadata
  - variable names, units and sampling interval
  - train/validation/test split metadata
- observability studies:
  - sensor subset selection
  - hidden-state reconstruction targets
  - fault detectability under missing or noisy sensors
- control benchmarks:
  - stochastic weather scenarios
  - resource-cost objectives
  - crop, energy, water and CO2 trade-off metrics

## Priority Recommendation

The next package improvements should stay inside the current architecture:

1. Build a first-class `equipment` package.
   - `equipment.heating`
   - `equipment.lighting`
   - `equipment.screens`
   - `equipment.ventilation`
   - `equipment.humidity`
   - `equipment.co2`
   - `equipment.irrigation`

2. Build a `rootzone` package.
   - substrate water storage
   - irrigation/drainage
   - water stress factor
   - optional salinity/nutrient placeholders

3. Generalize crop handling.
   - crop registry
   - cultivar parameters
   - management events
   - tomato remains the first validated crop
   - add interfaces for lettuce/cucumber/pepper later

4. Extend scenarios.
   - equipment inventory in TOML/YAML
   - crop calendar and management events
   - energy/resource outputs

5. Add a dataset-generation layer.
   - sensor perturbation models
   - fault injection
   - dataset manifests
   - ML benchmark metadata

6. Convert `Greenhouse_1` residual graph from port identities to equipment
   constitutive equations.
   - start with lamps, screens and heating pipes because they are high-impact
     and already appear in GreenLight-style benchmarks.

## Near-Term Implementation Targets

Highest value additions before optional framework integration:

- `greenflux.equipment.lighting`
  - HPS/LED top/interlight
  - PAR/NIR/FIR heat split
  - dimming and energy use
- `greenflux.equipment.heating`
  - boiler
  - pipe circuit
  - pump/mixing valve
- `greenflux.rootzone`
  - substrate water balance
  - irrigation/drainage
  - crop water stress scalar
- `greenflux.crop.registry`
  - common crop/cultivar parameter interface
  - tomato parameter presets
- scenario schema update:
  - equipment inventory
  - crop management calendar
  - resource accounting
- dataset-generation schema:
  - sensor models
  - fault injections
  - random seeds
  - train/validation/test splits
  - exported truth/measurement/action streams

This sequence strengthens the Python package directly and keeps optional
simulation frameworks as later adapters rather than architectural dependencies.
