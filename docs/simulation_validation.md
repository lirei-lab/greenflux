# Simulation Validation

Audit date: 2026-06-05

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
Ran 316 tests
OK
```

The test suite now includes explicit flow-coupling checks for crop
transpiration, CO2 uptake/injection, ventilation exchange and the reconstructed
vapour/CO2 state balances. It also includes residual checks for screen air
exchange, convection-condensation, convection-evaporation and coupled
ventilation heat/vapour transfer. See `docs/flow_coupling_validation.md` for
the current coupling contract.

GreenLight replay reports now include operating-regime diagnostics for heating
on/off, roof open/closed, screen open/closed, lighting on/off, CO2 dosing
on/off and high/normal humidity. The calibration objective can also add
regime-weighted penalties and now includes default residual-aware penalties for
hidden heat, vapour and CO2 correction terms. This makes post-calibration
checks harder to game with one good average fit.

## Dynamic Error Layers

Validation reports include layered metrics for time-aligned state variables:

- **Level error**: conventional RMSE/MAE/bias on the simulated state value.
- **Increment error**: RMSE/MAE/bias on `x[t] - x[t-1]`, which checks whether
  the model responds with the correct step-to-step dynamics even when the
  absolute level is shifted.
- **Increment-rate error**: the same increment comparison normalized by `dt`,
  reported per hour in GreenLight reports.
- **Drift**: final error, drift per day and maximum absolute error, which
  separates slow accumulated state error from short-term response error.
- **Horizon windows**: daily windows by default, so a long replay can show when
  the calibration starts losing validity.

Increment error is especially important for greenhouse climate and crop-coupled
states because errors propagate through heat, vapour, CO2 and biomass balances.
A model can have a tolerable RMSE while still reacting too slowly to lighting,
ventilation or dosing events; conversely, it can have good increments but a
biased initial condition or storage state.

## GreenLight Climate Replay

Dataset: GreenLight LED/HPS Bleiswijk tomato data, 2009-2010.

The replay uses measured outdoor weather and measured actuator states: lighting,
roof vent openings, thermal and blackout screens, pipe temperatures and CO2
injection state. The model is compared against measured indoor air temperature,
relative humidity, vapour pressure and CO2 concentration.

The current exported project JSON files use the accepted short-replay
calibration artifacts below.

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

## Residual-Aware Calibration Check

The default replay calibration objective now adds moderate penalties for hidden
heat, vapour and CO2 residuals reconstructed from state increments. The score
below is not directly comparable with the exported-project score above because
it includes residual terms. It is useful for deciding whether a calibration is
physically cleaner, not only lower in pointwise RMSE.

Command:

```bash
uv run --extra optimization python examples/calibrate_greenlight_replay.py --installation HPS --limit 289 --scipy-max-evaluations 120
uv run --extra optimization python examples/calibrate_greenlight_replay.py --installation LED --limit 289 --scipy-max-evaluations 120
```

| Installation | Objective score | Temperature RMSE | RH RMSE | Vapour pressure RMSE | CO2 RMSE | Heat residual RMS | Vapour residual RMS | CO2 residual RMS | Main interpretation |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| HPS | 2.086 | 2.74 C | 7.33 pp | 312 Pa | 91.2 ppm | 5.50 W m-2 | 1.90e-6 kg m-2 s-1 | 0.550 mg m-2 s-1 | Lower hidden vapour and CO2 residuals, with similar climate fit. |
| LED | 2.087 | 1.58 C | 7.15 pp | 332 Pa | 176 ppm | 4.29 W m-2 | 1.56e-6 kg m-2 s-1 | 0.517 mg m-2 s-1 | Lower CO2 residual, but LED CO2 level error still needs better dosing/mixing physics. |

Compared with a state-RMSE-only objective on the same 24 h window, the
residual-aware run reduced the HPS vapour residual substantially and reduced
the LED CO2 residual while preserving the same order of climate error. The
next accepted project export should use a longer search budget and then
regenerate `projects/greenlight_*_bleiswijk/project.json` only if residuals,
state errors and operating-regime diagnostics all improve together.

## Longer Crop-Coupled Replay

The same calibrated profiles were replayed for 2, 3 and 7 days with the tomato
crop model coupled at every 5-minute climate step. These runs use measured
weather and actuator traces, include crop transpiration and CO2 uptake in the
air balances, and write crop state variables to each project-local result
folder.

```bash
uv run python examples/validate_greenlight_long_crop_coupled.py --installation HPS --days 7
uv run python examples/validate_greenlight_long_crop_coupled.py --installation LED --days 7
```

| Installation | Days | Samples | Assessment | Temperature RMSE | RH RMSE | Vapour pressure RMSE | CO2 RMSE | Final LAI | Final fruit | Mean transpiration |
| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| HPS | 2 | 576 | usable but needs calibration | 2.44 C | 6.64 pp | 305 Pa | 116 ppm | 1.22 | 0.700 g m-2 | 0.0349 kg m-2 h-1 |
| LED | 2 | 576 | usable but needs calibration | 1.77 C | 6.51 pp | 318 Pa | 207 ppm | 1.18 | 0.583 g m-2 | 0.0413 kg m-2 h-1 |
| HPS | 3 | 864 | usable but needs calibration | 2.45 C | 7.34 pp | 328 Pa | 122 ppm | 1.27 | 1.23 g m-2 | 0.0326 kg m-2 h-1 |
| LED | 3 | 864 | usable but needs calibration | 1.90 C | 6.80 pp | 370 Pa | 226 ppm | 1.21 | 1.01 g m-2 | 0.0381 kg m-2 h-1 |
| HPS | 7 | 2016 | not close enough yet | 6.06 C | 14.8 pp | 526 Pa | 225 ppm | 1.38 | 4.02 g m-2 | 0.0423 kg m-2 h-1 |
| LED | 7 | 2016 | not close enough yet | 7.22 C | 16.5 pp | 565 Pa | 314 ppm | 1.13 | 1.70 g m-2 | 0.0442 kg m-2 h-1 |

Interpretation: the 24-hour calibration remains useful through about 2-3 days,
but it is not stable over a 7-day replay. The crop coupling remains numerically
coherent and exposes plausible early-season state growth, but these GreenLight
records do not provide direct crop observations for this exact replay window.
The 7-day drift points to missing longer-horizon climate physics rather than a
crop-only calibration issue.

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
