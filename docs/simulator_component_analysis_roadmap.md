# Simulator Component and Analysis Roadmap

Audit date: 2026-06-04

This roadmap compares the package against GreenLight, GreenLight-Gym,
PCSE/WOFOST, AquaCrop-OSPy, DSSAT and OpenStudio/EnergyPlus/Honeybee. It is
focused on what should be integrated into this Python package, not on optional
adapters alone.

## Priority 1: Greenhouse Equipment Catalog

Mature greenhouse simulators treat equipment as first-class model objects, not
as hidden coefficients inside the climate balance.

Implemented base modules:

- `greenflux.equipment.screens`
  - thermal screens
  - blackout screens
  - shade/insect screen placeholders
  - optical and heat-loss modifiers
- `greenflux.equipment.ventilation`
  - roof vents
  - side vents
  - fan ventilation
  - leakage/infiltration
- `greenflux.equipment.humidity`
  - active dehumidifier
  - fogging/misting
  - latent/sensible energy accounting
- `greenflux.equipment.co2`
  - tank source
  - boiler/flue-gas source placeholder
  - dosing capacity and purity constraints
- `greenflux.equipment.irrigation`
  - dripper lines
  - irrigation/fertigation events
  - EC/pH metadata

Project integration:

- `EquipmentDefinition` now declares a reusable equipment inventory with
  screen, ventilation, humidity, CO2 and irrigation definitions.
- `GreenhouseProject.equipment_inventory()` converts project definitions into
  ready-to-use equipment model objects.

Remaining gaps:

- side vents and insect-screen pressure-loss details
- detailed boiler/CHP/flue-gas coupling to heat generation
- irrigation scheduling and substrate/root-zone dynamics
- equipment resource accounting in simulation reports

Validation targets:

- GreenLight LED/HPS dataset for lighting, ventilation, screens and climate.
- AGC 2019 dataset for irrigation, drain, CO2 and resources.
- Project-level simulations driven by measured weather and actuator records.

## Priority 2: Crop and Management Layer

Crop simulators such as PCSE/WOFOST, AquaCrop and DSSAT are strong because they
separate crop genotype/cultivar parameters, soil or substrate state, weather and
agromanagement.

Implemented base modules:

- `greenflux.actuation`
  - shared greenhouse actuator command object
  - command validation and clipping against actuator limits
  - conversion to `GreenhouseUnitInputs`
- `greenflux.management`
  - static management policy
  - day/night management policy
  - daily time-window helper

Remaining gaps:

- `greenflux.crop.registry`
  - crop type registry
  - cultivar presets
  - parameter aliases and provenance
- `greenflux.management.events`
  - transplanting
  - plant-density changes
  - pruning
  - truss management
  - harvest rules
  - irrigation and fertigation schedules
- crop output quality:
  - fresh weight
  - dry matter percentage
  - fruit size class
  - marketable yield

Validation targets:

- AGC crop parameters, production and tomato-quality files.
- GreenLight tomato trial data.
- PCSE/DSSAT-style management event tests.

## Priority 3: Calibration and Sensitivity Analysis

OpenStudio, PCSE workflows and crop-modeling ecosystems typically include
formal calibration and uncertainty workflows.

Missing modules:

- `greenflux.analysis.metrics`
  - RMSE, MAE, bias, normalized RMSE, NSE
  - grouped metrics by variable and period
- `greenflux.analysis.calibration`
  - parameter bounds
  - objective functions
  - residual table generation
  - optional SciPy least-squares/minimize integration
- `greenflux.analysis.uncertainty`
  - Monte Carlo
  - Morris/Sobol style sensitivity hooks
  - confidence intervals

Validation targets:

- Fit greenhouse climate against AGC/GreenLight periods.
- Report train/validation split metrics.
- Warn when fitted parameters leave plausible physical ranges.

## Priority 4: Project Simulation Runner

The new `greenflux.projects` layer defines sites, geometry, crop, equipment
and cases. The next step is execution.

Missing modules:

- `greenflux.projects.runner`
  - resolve `SimulationCaseDefinition.forcing_source`
  - load EPW/TMY/AGC/GreenLight forcing
  - build model bundle
  - run named cases
  - write outputs to `outputs/projects/<project_id>/<case_name>/`
- `greenflux.projects.reports`
  - climate/crop/energy/water/CO2 summary
  - equipment resource accounting
  - plausibility warnings

Validation targets:

- Run a project case from GreenLight HPS/LED data.
- Run a project case from EPW/TMY weather.
- Confirm output paths and metadata are stable.

## Priority 5: Residual Graph and Advanced Solvers

The package has residual graph tooling, but more advanced greenhouse
simulations still need a connected dynamic residual assembly.

Missing modules:

- broader port registration for heat, vapour, CO2 and fluid-water networks
- component constitutive equations replacing aggregate headline equations
- stiff ODE/DAE solver adapters

Validation targets:

- variable-by-variable comparisons against measured greenhouse time series
- residual closure checks for connected component assemblies
- residual/Jacobian sparsity regression tests

## Immediate Implementation Order

1. Add management events and crop registry.
2. Add calibration metrics/objectives.
3. Add project runner and reports.
4. Continue replacing aggregate `Greenhouse_1` equations with connected
   port-level component equations.
