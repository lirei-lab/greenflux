# Calibration data and hardcoded-coefficient audit

This note separates three things that should not be mixed:

- measured greenhouse data for fitting and validation
- weather/crop data that can drive scenarios or crop-side cross-checks
- model constants that are either physical constants, correlation defaults, or empirical coefficients

See `docs/data_access.md` for download and extraction instructions. See
`docs/data/downloaded_datasets.md` for the local development inventory with
row counts and file roles.

## Best datasets for this simulator

### Primary greenhouse calibration targets

1. Autonomous Greenhouse Challenge, Second Edition (2019)
   - Source: https://research.wur.nl/en/datasets/autonomous-greenhouse-challenge-second-edition-2019/
   - DOI: 10.4121/uuid:88d22c60-21b3-4ea8-90db-20249a5be2a7
   - Crop/system: six-month cherry tomato production in six high-tech WUR Bleiswijk compartments.
   - Variables: outdoor and indoor climate, irrigation, actuator status, requested/realized setpoints, resource consumption, harvest, crop parameters, tomato quality, irrigation/drain samples, and slab/root-zone information.
   - Use first for: climate-control calibration, CO2 injection/loss, irrigation/root-zone validation, crop production, and resource-use checks.

2. GreenLight LED/HPS evaluation data
   - Source: https://research.wur.nl/en/datasets/data-from-greenlight-an-open-source-model-for-greenhouses-with-su/
   - DOI: 10.4121/78968e1b-eaea-4f37-89f9-2b98ba3ed865
   - Crop/system: tomato greenhouse data used with the GreenLight model, including HPS and LED toplight cases.
   - Variables: outdoor weather, indoor climate, greenhouse climate-control actions, and energy simulations.
   - Use first for: heat demand, supplemental lighting, indoor climate, and comparison against a mature open greenhouse simulator.

3. Packaged reference tables in this repo
   - Packaged example table: `src/greenflux/resources/modelica_examples/10Dec-22Nov.txt`
   - Use first for: smoke-testing greenhouse example simulations and ensuring packaged data assets load from the public wheel.
   - Limitation: these are not measured calibration data and should not be used to fit empirical greenhouse coefficients.

### Reference simulators and crop-side validation

- GreenLight model repository: https://github.com/davkat1/GreenLight
  - Use for equation-structure comparison, greenhouse/crop variable naming, and GreenLight-style model organization.

- PCSE/WOFOST: https://pcse.readthedocs.io/en/stable/
  - Use for crop-process comparisons: phenology, respiration, biomass partitioning, evapotranspiration, and agromanagement data handling.
  - It is not greenhouse climate data, but it is a strong crop-model reference.

- AquaCrop-OSPy: https://github.com/aquacropos/aquacrop
  - Use for root-zone water balance and water-stress cross-checks.

- DSSAT: https://dssat.net/
  - Use for crop calibration workflow design, multi-crop extension planning, and minimum calibration/evaluation data requirements.

### Weather forcing

- NASA POWER Daily API: https://power.larc.nasa.gov/docs/services/api/temporal/daily/
  - Use for solar and meteorological forcing when site weather station data are unavailable.
  - Not sufficient by itself for greenhouse calibration because it lacks indoor climate, controls, crop state, and resource use.

- Climate.OneBuilding EPW files: https://climate.onebuilding.org/
  - Use for typical-year scenario studies and EnergyPlus-style weather workflows.
  - Not a measured greenhouse trace.

## Hardcoded-coefficient audit

### Parameterized now

- `src/greenflux/systems/greenhouse_1.py`
  - Added `Greenhouse1EmpiricalCoefficients`.
  - The full Python trajectory and residual graph now expose greenhouse-control and aggregate-flow coefficients as parameters.
  - This covers ventilation gains, heating control gain/max flow, RH clamps/gains, top-zone temperature/vapour mixing, cover/screen/floor/canopy temperature heuristics, PAR conversion, CO2 storage/loss, thermal-flow partitions, cover-sky radiation coefficient, soil reference temperature, and canopy vapour proxy.

### Still open

- `src/greenflux/scenarios/tomato.py`
  - `_par_from_inputs` still contains crop-radiation conversion coefficients:
    - canopy extinction coefficient
    - solar W/m2 to PAR conversion
    - lamp PAR contribution
  - Recommendation: introduce a `TomatoRadiationParameters` or generic `CropRadiationParameters` dataclass and include it in scenario config.

- `examples/tomato_plots.py`, `examples/staged_tomato.py`, `examples/tomato_sensitivity.py`
  - These examples duplicate PAR conversion assumptions.
  - Recommendation: import the same radiation parameter helper used by scenarios.

- `src/greenflux/systems/examples.py`
  - `GreenhouseExampleConfig` mixes physical/scenario defaults with aggregate empirical equations.
  - Recommendation: split into scenario presets and empirical model coefficients.

### Acceptable but should be documented

- Psychrometric constants, water heat capacity, Stefan-Boltzmann style constants, CO2 ppm/mg/m3 conversion, and heat-transfer correlation constants can remain near their equations.
- The next improvement is not to remove these constants, but to document their domains and expose uncertain correlation coefficients where they are used for calibration.

## Recommended next implementation steps

1. Add `CropRadiationParameters` and use it in `scenarios/tomato.py` plus all tomato examples.
2. Add dataset loader adapters for the WUR Autonomous Greenhouse Challenge and GreenLight datasets.
3. Create calibration objective functions for:
   - indoor temperature
   - indoor vapour pressure/RH
   - CO2 concentration
   - heating/electricity use
   - LAI/biomass/harvest
   - irrigation and drain/root-zone water state
4. Add a calibration report command that prints fitted parameters, residual plots, and plausibility warnings.
