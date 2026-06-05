# Simulation Validation

Audit date: 2026-06-04

GreenFlux validation is based on running the Python simulator against measured
greenhouse datasets and checking that the simulated trajectories stay within
physically useful error ranges. Internal source-reference tooling is not part
of the public validation contract.

## Reproducible Commands

```bash
uv run python -m unittest discover -s tests
uv run python examples/calibrate_greenlight_replay.py --installation HPS --limit 289 --scipy-max-evaluations 300
uv run python examples/calibrate_greenlight_replay.py --installation LED --limit 289 --scipy-max-evaluations 300
uv run python examples/export_greenlight_calibrated_projects.py
uv run python examples/calibrate_agc_crop.py --team Reference --days 100
uv build
```

The latest full test run completed with:

```text
Ran 305 tests
OK
```

The test suite now includes explicit flow-coupling checks for crop
transpiration, CO2 uptake/injection, ventilation exchange and the reconstructed
vapour/CO2 state balances. It also includes residual checks for screen air
exchange, convection-condensation, convection-evaporation and coupled
ventilation heat/vapour transfer. See `docs/flow_coupling_validation.md` for
the current coupling contract.

GreenLight replay reports now include operating-regime diagnostics for
heating on/off, roof open/closed, screen open/closed, lighting on/off, CO2
dosing on/off and high/normal humidity. The optional calibration objective can
also add a regime-weighted penalty, which makes post-calibration checks harder
to game with one good average fit.

## GreenLight Climate Replay

Dataset: GreenLight LED/HPS Bleiswijk tomato data, 2009-2010.

The replay uses measured outdoor weather and measured actuator states: lighting,
roof vent openings, thermal and blackout screens, pipe temperatures and CO2
injection state. The model is compared against measured indoor air temperature,
relative humidity, vapour pressure and CO2 concentration.

| Installation | Valid records | Score | Temperature RMSE | RH RMSE | Vapour pressure RMSE | CO2 RMSE | Main interpretation |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| HPS | 289 | 1.537 | 2.19 C | 6.68 pp | 267 Pa | 80.7 ppm | Acceptable short replay; CO2 and ventilation are physically coherent. |
| LED | 289 | 1.705 | 1.51 C | 6.39 pp | 298 Pa | 171 ppm | Useful short replay; CO2 is still biased low during dosing-on events. |

The score is a normalized sum of temperature, RH, vapour pressure and CO2 RMSE
using scales of 5 C, 20 percentage points, 500 Pa and 350 ppm. Lower is better.
The stricter GreenLight-style fidelity targets used for post-calibration review
are 2.0 C temperature RMSE, 8 percentage points RH RMSE, 250 Pa vapour-pressure
RMSE and 150 ppm CO2 RMSE, with the same variables inspected by operating
regime before a model change is accepted.

The calibrated projects are persisted as:

- `projects/greenlight_hps_bleiswijk/project.json`
- `projects/greenlight_led_bleiswijk/project.json`

These projects store calibrated physical parameters for envelope heat loss,
roof ventilation and CO2 equipment. Replay-only parameters such as measured vent
opening scale, pipe heat multiplier, CO2 timing/pulse and condensation
multiplier are stored in each project's `measured_replay` calibration profile.

## Crop Calibration

Dataset: Autonomous Greenhouse Challenge 2019, Reference team.

The crop runner uses measured indoor climate, PAR, plant density, fruit
dry-matter and production observations. The executable target is cumulative
fresh yield.

| Team | Calibration climate records | Full-resolution climate records | Crop observations | Production records | Calibration RMSE | Full-resolution RMSE | LAI max | Photosynthesis multiplier | Fruit growth multiplier |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Reference | 2286 | 28761 | 23 | 8 | 0.348 kg m-2 | 0.356 kg m-2 | 2.7 | 0.5 | 0.5 |

This validates that the crop model can match observed cumulative production over
the 100-day calibration window while using measured greenhouse climate inputs.
The remaining crop work is to validate LAI, biomass pools and harvest timing as
separate targets instead of relying only on cumulative fresh yield.

## Packaged Example Simulations

The greenhouse example simulations use packaged reference tables under
`greenflux.resources.modelica_examples`; they no longer require `vendor/`
repositories. The examples validate that the public wheel can load its own data
assets and execute the greenhouse/crop simulation paths:

```bash
uv run python -c "from greenflux.systems.examples import load_example_tables; print([len(t.rows) for t in load_example_tables()])"
```

Expected table lengths:

```text
[8280, 8280, 16560]
```

## Package Validation

The package was built as both source distribution and wheel:

```text
dist/greenflux-0.1.0.tar.gz
dist/greenflux-0.1.0-py3-none-any.whl
```

The wheel includes the packaged example resources:

- `greenflux/resources/modelica_examples/10Dec-22Nov.txt`
- `greenflux/resources/modelica_examples/SP_10Dec-22Nov.txt`
- `greenflux/resources/modelica_examples/SC_usable_10Dec-22Nov.txt`

The public repository ignores `vendor/`, raw datasets, generated outputs and
build artifacts. Reproducing the real-data calibration requires downloading the
external datasets documented in `docs/data/downloaded_datasets.md`; running the
core package, unit tests and packaged examples does not require vendored source
repositories.
