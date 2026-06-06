# AquaCrop Integration Review

Review date: 2026-06-06

This note evaluates whether GreenFlux should integrate AquaCrop or
AquaCrop-OSPy as a model backend.

## Sources Reviewed

- FAO AquaCrop overview:
  <https://www.fao.org/aquacrop/overview/about-aquacrop/en>
- FAO land and water toolbox description:
  <https://www.fao.org/land-water/land/land-governance/land-resources-planning-toolbox/category/details/en/c/1026354/>
- AquaCrop-OSPy repository:
  <https://github.com/aquacropos/aquacrop>
- AquaCrop-OSPy documentation:
  <https://aquacropos.github.io/aquacrop/>

## What AquaCrop Is Good At

AquaCrop is a crop-water productivity model. Its strongest domain is the
field-scale relationship between weather, soil water, irrigation management,
crop water stress, biomass and yield. It is intentionally simpler than
large crop-model suites, while still representing the plant-soil-water
mechanisms needed for water-limited production.

AquaCrop-OSPy is useful because it provides a Python-accessible implementation
of most AquaCrop-OS features. It can be valuable as an external benchmark for:

- daily crop water productivity
- irrigation strategy comparison
- soil/root-zone water balance behaviour
- water-stress effects on biomass and yield
- crop parameter sanity checks for non-greenhouse or water-limited scenarios

## Fit With GreenFlux

GreenFlux has a different center of gravity. Its main target is greenhouse
climate, equipment, actuation, crop feedbacks and calibrated data generation at
sub-daily timesteps. Temperature, vapour and CO2 are dynamic greenhouse states,
and crop transpiration and CO2 uptake feed directly back into those balances.

Because of that, AquaCrop should not replace the native GreenFlux crop model in
the core greenhouse loop:

- AquaCrop is mainly daily and field/root-zone oriented.
- It does not model greenhouse equipment, ventilation, screens, lamps,
  dehumidification, fogging or CO2 distribution.
- It is strongest when water is the limiting factor, while GreenFlux must also
  represent climate-control and actuator-driven perturbations.
- A hard dependency would make the public simulator heavier without improving
  the indoor climate balances directly.

## Integration Decision

Do not add AquaCrop as a mandatory dependency.

Use AquaCrop as an optional reference for crop-water and root-zone development.
The native GreenFlux architecture should keep:

- `greenflux.crop` for greenhouse crop carbon, biomass, phenology and feedbacks
- `greenflux.rootzone` for substrate/root-zone water, drainage and stress
- `greenflux.equipment.irrigation` for fertigation hardware and nutrient
  solution metadata
- project JSON files for cultivar, substrate and irrigation parameters

The useful AquaCrop-inspired mechanism is the water-stress scalar that links
root-zone water status to transpiration and photosynthesis. GreenFlux now
supports this explicitly through `crop_water_stress` in `GreenhouseUnitInputs`,
with the stress applied to both canopy transpiration and crop carbon
assimilation.

## Optional Future Adapter

An optional adapter can still be useful later, but it should be isolated:

- dependency extra: `crop-water`
- module boundary: `greenflux.integrations.aquacrop`
- direction: export GreenFlux project weather/crop/root-zone scenarios to
  AquaCrop-OSPy, run a daily comparison, import benchmark outputs
- no direct mutation of GreenFlux greenhouse climate states
- no acceptance of AquaCrop yield agreement unless greenhouse climate,
  irrigation and crop measurements are also consistent

The adapter should answer benchmarking questions:

- Are daily transpiration and irrigation needs plausible?
- Is water-stress timing consistent with measured drain/root-zone data?
- Does predicted biomass/yield under water stress match AGC-style crop data?
- Are GreenFlux crop parameters producing unreasonable water productivity?

## Current Priority

The priority is to strengthen the native root-zone and crop coupling before
adding an external adapter:

1. Drive `crop_water_stress` from `greenflux.rootzone` rather than manual input.
2. Add irrigation and drainage schedules as first-class project simulation
   inputs.
3. Validate water stress against AGC irrigation, drain and root-zone traces.
4. Add crop validation targets for LAI, dry matter, fruit load, harvest timing
   and water productivity.
5. Only then compare selected daily summaries against AquaCrop-OSPy.

