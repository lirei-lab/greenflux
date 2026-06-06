# Equipment, Environment And Crop Fidelity Review

Audit date: 2026-06-05

This review checks the current GreenFlux equipment, greenhouse environment and
crop models against greenhouse-model literature and mature simulator
architectures. The goal is not to claim perfect parity with any external model.
The goal is to identify which parts are already physically coherent, which
parts are acceptable for data-generation use, and which parts must improve
before GreenFlux can be treated as a high-fidelity greenhouse digital twin.

## References Reviewed

- GreenLight paper: "GreenLight - An open source model for greenhouses with
  supplemental lighting: Evaluation of heat requirements under LED and HPS
  lamps", Biosystems Engineering, 2020.
  <https://www.sciencedirect.com/science/article/pii/S1537511020300738>
- GreenLight source repository.
  <https://github.com/davkat1/GreenLight>
- Vanthoor greenhouse design thesis, "A model-based greenhouse design method",
  Wageningen University, 2011.
  <https://research.wur.nl/en/publications/a-model-based-greenhouse-design-method/>
- Vanthoor tomato yield model description/validation.
  <https://library.wur.nl/WebQuery/wurpubs/410684>
- TOMGRO greenhouse tomato growth model description.
  <https://www.sciencedirect.com/science/article/pii/0308521X9390024V>
- Stanghellini transpiration thesis, "Transpiration of greenhouse crops: an aid
  to climate management", Wageningen University, 1987.
  <https://research.wur.nl/en/publications/transpiration-of-greenhouse-crops-an-aid-to-climate-management>
- Greenhouse crop transpiration review, "Modelling Crop Transpiration in
  Greenhouses: Different Models for Different Applications", Agronomy, 2019.
  <https://www.mdpi.com/2073-4395/9/7/392>
- PCSE documentation for Wageningen crop-model infrastructure, WOFOST, LINGRA
  and LINTUL3.
  <https://pcse.readthedocs.io/>
- FAO AquaCrop description.
  <https://www.fao.org/aquacrop/en/>
- AquaCrop-OSPy repository and paper entry.
  <https://github.com/aquacropos/aquacrop>
- AquaCrop integration decision for GreenFlux.
  See `docs/aquacrop_integration_review.md`.
- DSSAT official model components and Cropping System Model architecture.
  <https://dssat.net/models-overview/components/>
- DSSAT CSM paper record.
  <https://hub.ifdc.org/handle/20.500.14297/2965>
- OpenStudio overview for building-energy modeling architecture.
  <https://openstudio.net/>
- GreenLight-Gym benchmark paper and repository.
  <https://arxiv.org/abs/2410.05336>
  <https://github.com/BartvLaatum/GreenLight-Gym>

## Overall Assessment

GreenFlux is currently best described as a physically grounded, modular
greenhouse simulator with measured-data calibration and residual diagnostics.
It is not yet a full GreenLight-equivalent or KASPRO/Vanthoor-style dynamic
greenhouse model, and it is not yet a PCSE/DSSAT-level crop framework.

The strongest pieces are:

- package boundaries by physical domain
- explicit heat, vapour and CO2 flux publication
- shared roof-vent exchange used by heat, vapour and CO2
- tomato crop state with staged fruit development
- project-level calibration and measured replay
- dynamic validation layers and hidden-residual attribution
- reproducible project-local outputs for ML/control/fault studies

The main fidelity gaps are:

- equipment thermal dynamics are mostly static or algebraic
- greenhouse environment is mostly one-zone air with simplified thermal mass
- lighting lacks full HPS/LED thermal-radiative distribution and interlighting
- CO2 lacks a validated local distribution/sensor mixing layer
- crop lacks water, nutrient, salinity, management-event and quality coupling
- root-zone and irrigation are not yet tightly coupled to crop growth and
  transpiration stress

## Equipment Review

External Python equipment libraries were reviewed separately in
`docs/equipment_modeling_libraries.md`. The practical decision is to start with
CoolProp for humid-air and thermodynamic property support, then consider TESPy
for heat-pump/chiller/dehumidifier component networks once a fallback GreenFlux
equipment interface exists.

| Equipment area | Current GreenFlux status | Literature/state-of-art expectation | Assessment |
| --- | --- | --- | --- |
| Lighting | `LampFixture` exposes HPS/LED-style PAR/NIR/FIR/convective splits; project definitions include installed power and PAR efficiency. | GreenLight separates HPS and LED behavior because LED/HPS differ in PAR efficiency, operating temperature and heat distribution. Modern lighting models need top-light/interlight distinction, spectrum, lamp heat distribution and screen/light-pollution interactions. | Partially correct. Good abstraction, but fractions are still coarse defaults and not validated as a full lamp heat-distribution model. |
| Heating | Boiler, pipe circuit, pipe segments and GreenLight-style pipe rail/grow-pipe geometries exist. Replay uses measured pipe temperatures with a heat-transfer multiplier. | GreenLight/Vanthoor-style models represent pipe heat transfer, grow pipes, heating network effects and their impact on greenhouse climate. High-fidelity energy models also need water-side dynamics, valves, pumps and storage dispatch. | Coherent first layer. Missing water-side dynamics, valve/pump curves, storage dispatch and radiative/convective split validation. |
| Ventilation | `RoofVent` includes opening, wind, stack effect, leakage, flow resistance and screen resistance. `GreenhouseUnit` uses the same exchange rate for heat, vapour and CO2. | State-of-art greenhouse climate models use physically shared exchange for sensible heat, water vapour and CO2, with vent geometry and screen effects. | One of the strongest modules. Still needs side vents, top-air coupling, insect/shade screen pressure losses and broader measured validation. |
| Screens and envelope | Thermal, blackout and shade screen material effects exist; envelope boundary assemblies can expose per-boundary heat losses; optional cover, screen and floor condensation expose surface temperatures and vapour sink diagnostics. | Greenhouse models need optical, longwave, convective and vapour effects of screens/covers, plus surface storage and condensation. | Useful but incomplete. Surface sinks are implemented, but current GreenLight period validation has not selected them as the accepted baseline. |
| Humidity control | Dehumidifier and fogging systems expose vapour removal/addition, energy accounting and `GreenhouseUnit` fluxes. Greenhouse replay includes condensation approximations. | Greenhouse humidity modeling should distinguish transpiration, condensation, ventilation, fogging/misting, active dehumidification and heat recovery. | Correct signs and units as equipment primitives. Needs inferred/observed controls, heat recovery and measured validation. |
| CO2 equipment | Tank, flue-gas source placeholder, dosing memory and a conservative local/sensor mixing diagnostic exist. Replay calibrates capacity, ventilation loss, duty factor, pulse/memory and local sensor-mixing parameters. | Greenhouse CO2 models should include dosing capacity, source type, combustion/flue-gas coupling, ventilation loss, crop uptake, distribution and controller timing. | Better than a single hidden CO2 scalar because global mass balance and sensor-local concentration are separated. Still needs calibration against real sensor placement and controller timing. |
| Irrigation/fertigation | Project equipment definitions include irrigation/fertigation metadata; root-zone water helpers exist. | Crop simulators such as AquaCrop, PCSE and DSSAT treat water balance and management as first-class drivers of crop stress and yield. | Early-stage. Needs event scheduling, substrate storage, drainage/reuse, EC/pH/nutrient states and coupling to crop stress. |

### Equipment Acceptance Criteria

Before a new equipment model is considered high confidence, it should satisfy:

- bounded and unit-tested physical outputs
- explicit source/sink sign convention
- project schema fields for all calibratable parameters
- energy/resource accounting where applicable
- operating-regime validation against measured replay
- residual improvement without hiding error in another balance

## Greenhouse Environment Review

The current `GreenhouseUnit` is a reusable explicit one-zone greenhouse
assembly. It is appropriate for controlled simulations, dataset generation and
short measured replay, provided limitations are documented.

Implemented environmental strengths:

- heat, vapour and CO2 state updates are explicit
- ventilation heat/vapour/CO2 coupling uses a shared physical exchange
- crop transpiration and crop CO2 uptake are included in air balances
- solar is partitioned to air, canopy and floor
- envelope losses can be scalar or boundary-specific
- fluxes are exported so downstream checks can reconstruct balances
- dynamic metrics and hidden residuals expose model gaps

State-of-art expectations from GreenLight/Vanthoor/KASPRO-style greenhouse
models:

- multiple thermal states: cover, screen, canopy, floor, pipes, top air, soil
- longwave and shortwave radiation exchange between surfaces
- condensation on cover and screens driven by surface vapour pressure
- separate air/top-air ventilation and screen exchange
- heating pipe dynamic response and water-side transport
- explicit lamp heat paths to surfaces and air
- validated CO2 mixing/distribution and crop uptake

Assessment:

- **Acceptable for short, calibrated replay and synthetic ML baseline data**:
  yes, if validation reports and residual diagnostics are included.
- **Acceptable as a high-fidelity digital twin**: not yet.
- **Most important environmental gap**: dynamic surface states and CO2 mixing.

## Crop Review

The GreenFlux tomato crop model currently includes:

- buffer, leaf, stem, fruit and harvested biomass states
- LAI from specific leaf area and leaf biomass
- net canopy photosynthesis response to PAR, CO2 and temperature
- explicit water-stress input that can reduce photosynthesis and transpiration
- organ growth, growth respiration and maintenance respiration
- leaf pruning and harvest rates
- staged fruit development with a configurable development matrix
- AGC crop calibration against cumulative fresh yield

This is a solid greenhouse-tomato starting point and is consistent with the
general crop-modeling idea that crop state evolves from weather/climate,
photosynthesis, respiration, partitioning and management.

However, compared with mature crop systems such as PCSE/WOFOST, AquaCrop and
DSSAT, GreenFlux still lacks:

- crop registry and cultivar parameter provenance
- transplanting, density changes, pruning, truss management and harvest events
- root-zone/substrate water stress coupled into photosynthesis/transpiration
- nutrient, EC, pH and salinity stress
- quality outputs: dry matter, fruit size, marketable classes and defects
- phenology validation beyond tomato yield
- uncertainty or parameter posterior reporting
- multi-crop support beyond tomato

Compared with greenhouse-specific tomato models such as TOMGRO and the
Vanthoor tomato-yield model, the current model is useful but should still be
validated against LAI, biomass pools, fruit development, harvest timing and
dry-matter content before being treated as cultivar-calibrated.

AquaCrop/AquaCrop-OSPy should be treated as a crop-water benchmark, not a
drop-in greenhouse crop backend. It is valuable for checking daily water
productivity, irrigation stress and root-zone behaviour, while GreenFlux must
keep the sub-daily crop feedbacks to greenhouse vapour and CO2 balances inside
the native `greenflux.crop` and `greenflux.rootzone` modules.

### Crop Acceptance Criteria

For crop model changes:

- preserve carbon-balance sign conventions
- validate LAI and biomass pools, not only cumulative yield
- expose cultivar parameters and provenance
- support management events as data, not hidden code
- report crop-environment feedback: transpiration, CO2 uptake and canopy PAR
- check climate calibration does not use crop parameters to hide environment
  residuals

## What Is Already Coherent

These parts align well with the literature and should be preserved:

- modular domain separation, similar in spirit to PCSE/DSSAT component
  boundaries
- project-level site, geometry, equipment, crop and simulation-case definition
- shared physical exchange rate for ventilation across heat, vapour and CO2
- explicit crop transpiration and CO2 exchange in greenhouse air balances
- residual attribution as a diagnostic for missing mechanisms
- measured replay and crop calibration as public validation workflows

## What Should Not Be Claimed Yet

Do not claim that GreenFlux currently has:

- full GreenLight equation parity
- full dynamic greenhouse surface-state fidelity
- validated LED/HPS lamp heat-distribution parity
- validated CO2 distribution/mixing fidelity
- PCSE/DSSAT-level crop generality
- AquaCrop-level water-productivity modeling
- validated irrigation/fertigation/nutrient dynamics
- full digital-twin-grade prediction over multi-week horizons

## Priority Fixes

1. **CO2 distribution and sensor/local mixing**
   - Initial bounded local-zone/sensor-volume layer implemented.
   - Default configuration preserves the global conservative CO2 reading.
   - GreenLight replay can now score sensor CO2 while residual attribution
     keeps using the global conservative CO2 state.
   - Next: run higher-budget LED/HPS calibration and accept only if dosing-on
     regimes improve without degrading global mass-balance residuals.

2. **Dynamic cover/screen/floor states**
   - Add thermal capacitance and surface vapour pressure.
   - Split condensation into cover and screen sinks.

3. **Lighting heat-distribution model**
   - Replace coarse fractions with fixture parameter objects.
   - Separate top lights, interlights, PAR/NIR/FIR, convective heat, radiative
     heat and optional LED cooling.

4. **Heating water-side dynamics**
   - Add pipe inlet/outlet state, mass flow, pump/mixing valve and storage
     dispatch.

5. **Crop management and root-zone coupling**
   - Add management event schema.
   - Drive `crop_water_stress` from irrigation/substrate state rather than
     manual simulation input.
   - Compare daily water-productivity summaries against AquaCrop-OSPy only as
     an optional benchmark.

6. **Validation matrix**
   - Keep 24 h residual-aware GreenLight replay.
   - Add 2-3 day crop-coupled acceptance thresholds.
   - Add AGC crop validation targets for LAI, dry matter and harvest timing.

## State-Of-Art Position

GreenFlux is already better structured than many one-off greenhouse simulators
because it has explicit projects, modular equipment, reusable crop models,
validation reports and residual diagnostics. It is also better suited than
general crop simulators alone for greenhouse ML/control datasets because it
models equipment, actuation and indoor climate directly.

The trade-off is fidelity: GreenLight remains the stronger reference for
supplemental-lighting greenhouse climate dynamics, and PCSE/DSSAT/AquaCrop
remain stronger references for broad crop, soil, water and management
coverage. The right development strategy is therefore not to copy one simulator
wholesale, but to keep GreenFlux's project-oriented architecture while filling
the missing equipment/environment/crop mechanisms in the priority order above.
