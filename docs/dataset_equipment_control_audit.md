# Dataset Equipment And Control Audit

This note records what the local dataset documentation says about equipment,
actuator signals and control information. It is meant to keep calibration
honest: measured actions can be replayed directly, but unmeasured equipment
must be treated as an inferred residual or as a separately calibrated model.

## GreenLight LED/HPS Bleiswijk

Primary local sources:

- `data/raw/greenlight_Readme.txt`
- `data/raw/greenlight_Methodology.txt`
- `data/raw/greenlight_led_hps/Raw data/Readme.txt`
- `data/raw/greenlight_led_hps/Processed data/Readme.txt`

External source:

- DOI: `https://doi.org/10.4121/78968e1b-eaea-4f37-89f9-2b98ba3ed865`

### Documented Equipment

The GreenLight trial used two neighbouring tomato compartments at WUR
Bleiswijk, one with HPS toplights and one with LED toplights. Both compartments
had:

- pipe-rail heating
- grow-pipe heating
- thermal screens
- blackout screens
- roof ventilation on wind and lee sides
- CO2 dosing
- artificial lighting

The methodology gives enough geometry to build a physical equipment inventory:

- compartment floor area: `144 m2`
- footprint: `9.6 m x 15 m`
- eave height: `5.7 m`
- ridge height: `6.7 m`
- roof: two ridges with `23 deg` slope
- pipe rail: `166.8 m` at `51 mm`, `6 m` at `29 mm`, `19.2 m` at `58 mm`
- grow pipe: `94.5 m` at `35 mm`, `70 m` at `29 mm`, `9.4 m` at `64 mm`,
  `37 m` at `51 mm`
- CO2 maximum injection: `720 mg/s` per compartment
- HPS electrical input: `110 W/m2`
- LED electrical input: `116 W/m2`
- lamp PPFD above crop: `170 umol/m2/s`
- HPS lamps: `16` lamps of `1000 W`
- LED spectrum: `12%` blue and `88%` red
- LED system: active water cooling, with extracted heat removed from the
  greenhouse

### Documented Measured Action Signals

The raw HPS/LED files contain 5-minute measurements from the greenhouse climate
computer:

| Signal | Meaning |
| --- | --- |
| `Indoor temperature (degC)` | indoor climate observation |
| `Indoor relative humidity (%)` | indoor climate observation |
| `Indoor vapor pressure deficit (g/m3)` | indoor climate observation |
| `Indoor CO2 concentration (ppm)` | indoor climate observation |
| `CO2 injection: (1=on, 2=off)` | momentary CO2 dosing status |
| `Lighting on or off (%)` | lamp status, `0` or `100` |
| `Grow pipe temperature (degC)` | grow-pipe inlet temperature; `0` means pump off |
| `Pipe rail temperature (degC)` | pipe-rail inlet temperature; `0` means pump off |
| `Wind side ventilation opening (%)` | wind-side roof opening |
| `Lee side ventilation opening (%)` | lee-side roof opening |
| `Energy screen position (%)` | thermal screen position |
| `Black out screen position (%)` | blackout screen position |

The processed files retain the same physical control surface in GreenLight
simulation order: weather, indoor climate, screen closures, vent apertures,
pipe-rail and grow-pipe inlet temperatures, lamp status, CO2 dosing status and
indoor CO2 concentration.

### Control Semantics

The methodology states that climate actuators were controlled by an Economic
Hoogendoorn climate controller and recorded every 5 minutes. It also states
that irrigation, pruning and temperature setpoints were modified dynamically by
experts.

Important limitations:

- GreenLight provides measured actuator outcomes, not the full controller
  setpoint history.
- The CO2 signal is momentary at the logging instant. A `1` means CO2 was being
  supplied at that moment at `720 mg/s` per compartment, not necessarily for the
  full preceding or following 5-minute interval.
- Temperature setpoints are described as dynamic, but they are not included as
  a time-series column in the GreenLight raw or processed files.
- Irrigation is described as managed by experts, but the GreenLight LED/HPS
  subset used here does not include an irrigation schedule.
- Dehumidifiers, fogging/misting devices and humidity setpoints are not
  documented as measured equipment or time-series control signals in the
  GreenLight files.
- LED water cooling is documented, but no cooling-water flow or cooling-water
  temperature time series is included.

### Implications For GreenFlux

For GreenLight, GreenFlux should use the measured actions as replay inputs:

- vents
- screens
- pipe temperatures
- lighting status
- CO2 dosing status

GreenFlux should not treat hidden dehumidifier, fogging or humidity-control
schedules as measured facts for GreenLight. The current
`humidity_control_inference.csv` output is therefore a diagnostic residual
translation: it estimates the equivalent vapour source/sink required to explain
the data, but it is not an observed actuator schedule.

The LED cooling sink should be represented as a documented but partly
unobserved equipment effect. Its capacity and heat-removal fraction can be
bounded from methodology and calibrated against lamp-on temperature residuals,
but it cannot be directly replayed from a measured cooling signal.

## Autonomous Greenhouse Challenge 2019

Primary local sources:

- `data/raw/agc_2019/ReadMe.pdf`
- `data/raw/agc_2019/Economics.pdf`
- `data/raw/agc_2019/*/GreenhouseClimate.csv`
- `data/raw/agc_2019/*/Resources.csv`
- `data/raw/agc_2019/*/CropParameters.csv`
- `data/raw/agc_2019/*/GrodanSens.csv`

External source:

- DOI: `https://doi.org/10.4121/uuid:88d22c60-21b3-4ea8-90db-20249a5be2a7`

### Documented Equipment And Signals

The AGC dataset is richer for control-model reconstruction. The documentation
states that it contains outdoor and indoor climate, irrigation, actuator
status, requested and realized climate setpoints, resource consumption,
harvest, crop parameters, tomato quality, lab analysis and root-zone/slab
sensor information.

Each greenhouse compartment has:

- total area: `96 m2`
- growing area: `62.5 m2`
- HPS lamps
- LED spectral channels
- energy and blackout curtains
- leeward and windward vents
- rail and crop heating pipes
- CO2 dosing
- irrigation and drain measurements
- slab sensors

### Climate, Actuator And Setpoint Columns

`GreenhouseClimate.csv` includes state and actuator signals such as:

- `Tair`, `Rhair`, `CO2air`, `HumDef`
- `VentLee`, `Ventwind`
- `AssimLight`
- `EnScr`, `BlackScr`
- `PipeLow`, `PipeGrow`
- `co2_dos`
- `Tot_PAR`, `Tot_PAR_Lamps`
- `water_sup`, `Cum_irr`

It also includes requested setpoints:

- `co2_sp`
- `dx_sp`
- `t_rail_min_sp`
- `t_grow_min_sp`
- `assim_sp`
- `scr_enrg_sp`
- `scr_blck_sp`
- `t_heat_sp`
- `t_vent_sp`
- `window_pos_lee_sp`
- `water_sup_intervals_sp_min`
- `int_blue_sp`, `int_red_sp`, `int_farred_sp`, `int_white_sp`

And realized setpoints or VIP values:

- `co2_vip`
- `dx_vip`
- `t_rail_min_vip`
- `t_grow_min_vip`
- `assim_vip`
- `scr_enrg_vip`
- `scr_blck_vip`
- `t_heat_vip`
- `t_ventlee_vip`
- `t_ventwind_vip`
- `window_pos_lee_vip`
- `water_sup_intervals_vip_min`
- `int_blue_vip`, `int_red_vip`, `int_farred_vip`, `int_white_vip`

`Resources.csv` gives daily resource checks:

- `Heat_cons`
- `ElecHigh`
- `ElecLow`
- `CO2_cons`
- `Irr`
- `Drain`

`CropParameters.csv`, `Production.csv`, `TomQuality.csv`, `LabAnalysis.csv`
and `GrodanSens.csv` add crop, production, quality, nutrient and root-zone
observations.

### Implications For GreenFlux

AGC should become the preferred dataset for learning and validating controller
structure because it contains both actuator outcomes and setpoint/VIP traces.
It can support:

- setpoint-following controller identification
- actuator saturation and lag analysis
- humidity-deficit control evaluation through `HumDef`, `dx_sp` and `dx_vip`
- irrigation/root-zone model calibration
- resource-balance validation against daily heat, electricity, CO2, irrigation
  and drain totals
- crop calibration against stem, truss, density, production and quality data

## Current Modeling Decisions

The dataset audit supports the following GreenFlux policy:

1. Replay observed actuator signals when the dataset provides them.
2. Fit physical equipment parameters only inside documented bounds.
3. Label residual-derived heat, vapour or CO2 schedules as inferred, not
   measured.
4. Use GreenLight mainly for HPS/LED greenhouse physics, lighting and measured
   replay validation.
5. Use AGC for control/setpoint inference, irrigation/root-zone dynamics,
   resource accounting and crop-production calibration.

## Priority Follow-Up Work

1. Add an AGC control adapter that maps `GreenhouseClimate.csv` columns into
   GreenFlux action, setpoint and observation objects.
2. Add AGC resource validators for daily heat, electricity, CO2, irrigation
   and drain totals.
3. Add an LED cooling-sink parameter block for GreenLight LED replay.
4. Keep GreenLight humidity-control schedules as residual diagnostics unless a
   measured humidity actuator source is added.
5. Use AGC `dx_sp` and `dx_vip` to calibrate explicit humidity-controller
   logic before applying any inferred humidity schedule in open-loop replay.
