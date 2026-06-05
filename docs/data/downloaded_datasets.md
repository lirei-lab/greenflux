# Downloaded Calibration Dataset Inventory

This document records the local dataset inventory used during GreenFlux
development. For user-facing download and extraction instructions, start with
[../data_access.md](../data_access.md).

The development copies were downloaded on 2026-06-04 into `data/raw/`.

## WUR Autonomous Greenhouse Challenge 2019

- Source DOI: https://doi.org/10.4121/uuid:88d22c60-21b3-4ea8-90db-20249a5be2a7
- Repository page resolved by DOI: https://data.4tu.nl/articles/_/12764777/2
- Downloaded archive: `data/raw/AutonomousGreenhouseChallenge_edition2.7z`
- Extracted folder: `data/raw/agc_2019/`
- License on repository page: CC0

Important extracted files:

| File | Rows | Columns | Use |
| --- | ---: | ---: | --- |
| `Weather/Weather.csv` | 47809 | 11 | Outdoor forcing: `Iglob`, `PARout`, `Rhout`, `Tout`, `Windsp`, rain, longwave/radiation metadata |
| `Reference/GreenhouseClimate.csv` | 47809 | 50 | Reference greenhouse indoor climate, actuator states, setpoints and control variables |
| `Reference/Resources.csv` | 166 | 7 | Daily/aggregate heat, electricity, CO2, irrigation and drain |
| `Reference/Production.csv` | 24 | 9 | Harvest/production observations |

The same schema exists for `AICU`, `Automatoes`, `Digilog`, `IUACAAS`, `TheAutomators` and `Reference`, with files:

- `CropParameters.csv`
- `GreenhouseClimate.csv`
- `GrodanSens.csv`
- `LabAnalysis.csv`
- `Production.csv`
- `Resources.csv`
- `TomQuality.csv`

This is the best first dataset for fitting the Python simulator because it contains outdoor forcing, indoor greenhouse response, control actions, resource use, harvest, tomato quality and slab/root-zone measurements.

## GreenLight LED/HPS Dataset

- Source DOI: https://doi.org/10.4121/78968e1b-eaea-4f37-89f9-2b98ba3ed865
- Repository page resolved by DOI: https://data.4tu.nl/datasets/78968e1b-eaea-4f37-89f9-2b98ba3ed865
- Downloaded files:
  - `data/raw/greenlight_Readme.txt`
  - `data/raw/greenlight_Methodology.txt`
  - `data/raw/greenlight_Processed_data.zip`
  - `data/raw/greenlight_Raw_data.zip`
- Extracted folder: `data/raw/greenlight_led_hps/`
- License on repository page: CC BY-SA 4.0
- Skipped for now: `Simulation data.zip`, because the repository reports a `Content-Length` of 538319416 bytes for that archive.

Important extracted files:

| File | Rows | Columns | Use |
| --- | ---: | ---: | --- |
| `Raw data/Weather raw.csv` | 36394 | 7 | Outdoor weather forcing with readable headers |
| `Raw data/HPS raw.csv` | 32257 | 15 | Indoor HPS compartment climate and controls |
| `Raw data/LED raw.csv` | 32257 | 14 | Indoor LED compartment climate and controls |
| `Processed data/dataHPS.csv` | 36393 | 24 | Headerless processed simulation input/output data, columns defined in `greenlight_Readme.txt` |
| `Processed data/dataLED.csv` | 36393 | 24 | Headerless processed simulation input/output data, columns defined in `greenlight_Readme.txt` |

Recommended first loader path:

1. Use raw CSV files first because they have human-readable headers.
2. Normalize time:
   - GreenLight raw files use `Local time` strings such as `19.10.09 15:15`.
   - AGC files use MATLAB/Excel-style day numbers in `%time`.
3. Map outdoor forcing to the simulator weather fields:
   - global radiation
   - outdoor temperature
   - outdoor relative humidity
   - wind speed
   - rain when relevant
4. Map indoor validation targets:
   - air temperature
   - relative humidity or vapour deficit
   - CO2 concentration
   - ventilation openings
   - screen positions
   - pipe temperatures/heating proxy
   - lighting state

## Immediate Calibration Targets

Start with these coefficients introduced in `Greenhouse1EmpiricalCoefficients`:

- ventilation temperature and RH gains
- heating control gain and max flow proxy
- RH screen/vent gains
- top-zone temperature and vapour mixing
- PAR conversion and canopy extinction
- CO2 injection/loss and mixing-depth proxy
- aggregate heat-flow partition fractions
- canopy vapour proxy

Then connect the remaining open hardcoded PAR assumptions in `scenarios/tomato.py` and the tomato examples.
