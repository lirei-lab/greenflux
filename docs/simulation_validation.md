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
Ran 366 tests
OK (skipped=1)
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

**Read the out-of-sample caveat first.** The single-window replay figures below
were measured on the same 24 h window they were trained on (`--limit 289`). An
out-of-sample audit (`examples/audit_calibration_out_of_sample.py`, replaying the
calibration across day-windows spanning the full ~112-day dataset) showed those
figures are **severely overfit**: temperature RMSE degrades from 2.19 C to ~15 C
(HPS) and 1.51 C to ~22 C (LED) out-of-sample.

The exported projects have therefore been **regenerated from the 12-period staged
Optuna calibration plus floor/soil thermal-mass and moisture-buffer nodes** (which
fix a night-time temperature divergence and a day-wet/night-dry humidity swing;
see `docs/uncertainty_and_residual_diagnostics.md`). Honest out-of-sample
accuracy, measured on a held-out window set:

| Installation | Calibration | Out-of-sample Temp RMSE | Out-of-sample Vapour RMSE | Out-of-sample RH RMSE |
| --- | --- | ---: | ---: | ---: |
| HPS | 12p staged + canopy + thermal mass + moisture buffer | **2.08 C** | 332 Pa | 9.0 pp |
| LED | 12p staged + thermal mass + moisture buffer | **1.89 C** | 296 Pa | 8.2 pp |

Out-of-sample temperature meets the <2.5 C target and humidity now sits near the
8 pp target (down from ~15-22 C / ~35-48 pp with the pre-audit overfit
calibration).

CO2 is a separate, **structural** case: the dataset encodes dosing as a coarse
binary status, not a flux, so the raw replay produces a CO2 that is *inverted*
versus measured (correlation/causal tests in
`docs/uncertainty_and_residual_diagnostics.md`). Dosing toward the measured CO2
setpoint (`co2_setpoint_gain_mg_m2_s_per_ppm`, default 0.03 in the audit/figure
tools) cuts out-of-sample CO2 RMSE from ~690-710 ppm to **57 ppm (HPS) / 82 ppm
(LED)** and is the figure to quote; CO2 is then a controlled-tracking state, not a
blind prediction.

The earlier single-window replay artifacts (below) are retained only as a
historical record; they are no longer what the projects ship, because their
out-of-sample behaviour was not acceptable.

| Installation | Valid records | Score | Temperature RMSE | RH RMSE | Vapour pressure RMSE | CO2 RMSE | Main interpretation |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| HPS | 289 | 1.537 | 2.19 C | 6.68 pp | 267 Pa | 80.7 ppm | Overfit single-window replay; ~15 C out-of-sample. |
| LED | 289 | 1.705 | 1.51 C | 6.39 pp | 298 Pa | 171 ppm | Overfit single-window replay; ~22 C out-of-sample. |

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

## Validation Figures

`examples/plot_validation.py` renders the figure set that visually verifies
simulator quality and the time series. It replays a project's baked
`measured_replay` calibration over a contiguous window plus a strided sweep
across the whole dataset:

```bash
uv run --extra plots python examples/plot_validation.py --installation HPS
uv run --extra plots python examples/plot_validation.py --installation LED --analysis-days 4
```

Output lands under `outputs/diagnostics/validation_figures/`:

- `timeseries_overlay.png` - simulated vs measured air temperature, RH, vapour
  pressure and CO2 over a multi-day window, night shaded, with an actuator
  sub-panel (lighting, heating, roof opening). The basic tracking check.
- `parity.png` - 1:1 simulated-vs-measured scatter per variable with RMSE, MAE
  and bias annotated; separates bias (cloud offset) from spread.
- `error_trajectory.png` - residual (simulated minus measured) over time per
  variable; exposes drift and the night-time error shape.
- `period_rmse.png` - **the honesty figure**: RMSE per strided period across the
  ~112-day dataset with the in-sample (training) window highlighted. A large
  in-sample/out-of-sample gap signals overfit.
- `regime_error.png` - mean absolute error split by operating regime (day/night
  via solar radiation, humid/dry via measured RH); shows where error
  concentrates.

This drives the canonical GreenLight replay path; for the lighter
`greenflux project-run` forcing use the per-run `climate.png` from `--plots`.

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

## CO2 Sensor-Mixing Calibration Check

GreenFlux now separates conservative global CO2 from a configurable local
sensor concentration. This allows measured sensors near a dosing source to be
evaluated without changing the whole-compartment mass balance. A 120-evaluation
residual-aware check with joint local-mixing candidates produced:

```bash
uv run --extra optimization python examples/calibrate_greenlight_replay.py --installation HPS --limit 289 --scipy-max-evaluations 120 --output-dir outputs/calibration/greenlight_hps_replay_localmix
uv run --extra optimization python examples/calibrate_greenlight_replay.py --installation LED --limit 289 --scipy-max-evaluations 120 --output-dir outputs/calibration/greenlight_led_replay_localmix
```

| Installation | Objective score | Temperature RMSE | RH RMSE | Vapour pressure RMSE | CO2 RMSE | CO2-on RMSE | CO2-on bias | CO2 residual RMS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| HPS | 2.142 | 2.69 C | 8.80 pp | 341 Pa | 80.2 ppm | 100 ppm | -15.9 ppm | 0.492 mg m-2 s-1 |
| LED | 2.038 | 1.59 C | 7.20 pp | 331 Pa | 159 ppm | 192 ppm | -72.3 ppm | 0.505 mg m-2 s-1 |

The LED result improves the previous residual-aware CO2 RMSE from 176 ppm to
159 ppm and reduces the dosing-on bias substantially. HPS also improves CO2,
but its total residual-aware score and humidity/vapour metrics regress against
the previous check. Therefore these artifacts are treated as calibration
candidates, not yet as replacements for the exported project JSON files.

## Period Sufficiency Validation

To avoid accepting a candidate from one favorable 24 h window, GreenFlux now
supports statistically screened multi-period replay. A period is marked
sufficient only if it meets minimum duration/sample thresholds and required
operating-regime counts, by default at least 90% of the expected 5-minute
samples plus minimum CO2 dosing-on/off counts.

Command:

```bash
uv run python examples/validate_greenlight_period_sufficiency.py --installation HPS --project projects/greenlight_hps_bleiswijk/project.json --period-days 7 --stride-days 7 --output-dir outputs/validation/greenlight_hps_period_sufficiency_baseline
uv run python examples/validate_greenlight_period_sufficiency.py --installation HPS --parameters outputs/calibration/greenlight_hps_replay_localmix/parameters.json --period-days 7 --stride-days 7 --output-dir outputs/validation/greenlight_hps_period_sufficiency_localmix
uv run python examples/validate_greenlight_period_sufficiency.py --installation HPS --parameters outputs/calibration/greenlight_hps_replay_dynamic_grid/parameters.json --period-days 7 --stride-days 7 --output-dir outputs/validation/greenlight_hps_period_sufficiency_dynamic_grid
uv run python examples/validate_greenlight_period_sufficiency.py --installation LED --project projects/greenlight_led_bleiswijk/project.json --period-days 7 --stride-days 7 --output-dir outputs/validation/greenlight_led_period_sufficiency_baseline
uv run python examples/validate_greenlight_period_sufficiency.py --installation LED --parameters outputs/calibration/greenlight_led_replay_localmix/parameters.json --period-days 7 --stride-days 7 --output-dir outputs/validation/greenlight_led_period_sufficiency_localmix
uv run python examples/validate_greenlight_period_sufficiency.py --installation LED --parameters outputs/calibration/greenlight_led_replay_dynamic_grid/parameters.json --period-days 7 --stride-days 7 --output-dir outputs/validation/greenlight_led_period_sufficiency_dynamic_grid
```

Each installation produced 16 non-overlapping 7-day periods, and all 16 periods
were sufficient for both baseline and local-mixing candidates.

| Installation | Candidate | Sufficient periods | Mean T RMSE | Mean RH RMSE | Mean vapour RMSE | Mean CO2 RMSE | Mean CO2 residual RMS | Main result |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| HPS | baseline | 16/16 | 14.9 C | 34.8 pp | 798 Pa | 1910 ppm | 1.66 mg m-2 s-1 | Long-horizon drift is too high. |
| HPS | localmix | 16/16 | 11.8 C | 26.0 pp | 888 Pa | 1420 ppm | 1.39 mg m-2 s-1 | Improves temperature/RH/CO2, worsens vapour. |
| HPS | dynamic-grid | 16/16 | 9.56 C | 20.9 pp | 867 Pa | 1090 ppm | 1.37 mg m-2 s-1 | Improves T/RH/CO2 versus localmix, but keeps dynamic cover condensation disabled and vapour residual remains high. |
| LED | baseline | 16/16 | 21.9 C | 47.8 pp | 959 Pa | 914 ppm | 1.15 mg m-2 s-1 | Long-horizon drift is too high. |
| LED | localmix | 16/16 | 20.8 C | 45.4 pp | 1060 Pa | 818 ppm | 0.870 mg m-2 s-1 | Improves CO2 in 16/16 periods, worsens vapour in 16/16 periods. |
| LED | dynamic-grid | 16/16 | 19.1 C | 43.3 pp | 989 Pa | 752 ppm | 0.952 mg m-2 s-1 | Improves T/RH/vapour/CO2 versus localmix, but keeps dynamic cover condensation disabled. |

Decision: local CO2 mixing is statistically supported as a CO2/residual
improvement, especially for LED, but it is not sufficient for a publishable
long-horizon baseline because vapour-pressure dynamics regress. Dynamic
cover-condensation states have now been implemented and are carried through
project schemas, calibration JSON and reports; however, the current GreenLight
period checks do not select them as a baseline. The next fidelity priority is
therefore to extend surface physics beyond a single cover temperature, especially
screen/floor moisture storage, dehumidification and actuator-specific vapour
sinks, before exporting new calibrated `project.json` files.

## Reliability Gate

GreenFlux now has an explicit reliability gate for closing a calibrated model
inside a declared scope. The gate is implemented in
`greenflux.analysis.reliability` and writes machine-readable and Markdown
artifacts:

```bash
uv run python examples/assess_greenlight_reliability.py \
  --installation HPS \
  --period-days 1 \
  --stride-days 1 \
  --output-dir outputs/validation/greenlight_hps_reliability_24h

uv run python examples/assess_greenlight_reliability.py \
  --installation LED \
  --period-days 1 \
  --stride-days 1 \
  --output-dir outputs/validation/greenlight_led_reliability_24h
```

The default gate is intentionally scoped to many independent 24 h measured
replay windows with crop coupling, not full-season production forecasting.
This avoids judging local model quality mainly from accumulated perturbations,
hidden controls or boundary-condition errors over long horizons. Multi-day
runs remain useful drift diagnostics, but they should not be the primary
acceptance criterion for this stage.

The gate checks:

- dataset sufficiency: evaluated periods, sufficient fraction and horizon
- window pass fraction: the fraction of sufficient 24 h windows that pass
  variable-level limits
- level error: mean and p90-period RMSE for temperature, RH, vapour pressure
  and CO2
- dynamic response: mean increment RMSE for the same state variables
- physical residuals: hidden heat, vapour and CO2 residual RMS
- crop plausibility: final LAI bounds and mean transpiration bounds

Default acceptance limits for the 24 h ensemble scope are:

| Layer | Limit |
| --- | ---: |
| Horizon | <= 1 d |
| Sufficient fraction | >= 0.90 |
| Period pass fraction | >= 0.65 |
| Mean temperature RMSE | <= 3.0 C |
| Mean RH RMSE | <= 10 percentage points |
| Mean vapour-pressure RMSE | <= 400 Pa |
| Mean CO2 RMSE | <= 250 ppm |
| p90-period temperature RMSE | <= 5.0 C |
| p90-period RH RMSE | <= 15 percentage points |
| p90-period vapour-pressure RMSE | <= 600 Pa |
| p90-period CO2 RMSE | <= 400 ppm |
| Mean heat residual RMS | <= 15 W m-2 |
| Mean vapour residual RMS | <= 4e-6 kg m-2 s-1 |
| Mean CO2 residual RMS | <= 1.0 mg m-2 s-1 |
| Final LAI | 0.05 to 8.0 m2 m-2 |
| Mean transpiration | <= 0.35 kg m-2 h-1 |

Decision policy:

- If the gate passes, the model is accepted for short measured-replay,
  crop-coupled data generation and controller/anomaly studies over 24 h
  horizons sampled across many days.
- If the same project fails at 3-7 days, the failure is treated as drift or
  missing slow-state evidence. It blocks week-scale claims, but it should not be
  used alone to reject the local 24 h model if the 24 h ensemble gate passes.
- A model change should not be promoted from calibration output into
  `projects/greenlight_*_bleiswijk/project.json` unless it passes the gate for
  both HPS and LED or the limitation is explicitly documented.

Latest gate run:

| Installation | Scope | Period selection | Period pass fraction | Decision | Main interpretation |
| --- | --- | --- | ---: | --- | --- |
| HPS | 1 d measured replay, crop-coupled | first calibrated period | 1.00 | accepted | Reliable inside the calibrated short replay window. |
| LED | 1 d measured replay, crop-coupled | first calibrated period | 1.00 | accepted | Reliable inside the calibrated short replay window. |
| HPS | 24 h ensemble, crop-coupled | all non-overlapping periods | 0.043 | not accepted | The model reacts plausibly in increments, but calibrated parameters do not transfer across many daily windows. |
| LED | 24 h ensemble, crop-coupled | all non-overlapping periods | 0.018 | not accepted | The model reacts plausibly in increments, but daily level errors remain too high across the season. |
| HPS | 3 d measured replay, crop-coupled | all non-overlapping periods | not used | drift diagnostic | Multi-day runs expose accumulation, but are not the primary acceptance gate. |

The current reliability closure is therefore deliberately narrow: the exported
projects are accepted for calibrated 24 h measured replay checks in HPS and
LED, with physically plausible crop states and residuals. They are not accepted
as transferable all-season models. The next calibration milestone must optimize
against many independent 24 h periods directly.

## Multi-Period Calibration

The first multi-period calibration workflow is now available:

```bash
uv run python examples/calibrate_greenlight_multi_period.py \
  --installation HPS \
  --period-days 1 \
  --stride-days 14 \
  --max-periods 3 \
  --rounds 1 \
  --output-dir outputs/calibration/greenlight_hps_multi_period_smoke

uv run python examples/calibrate_greenlight_multi_period.py \
  --installation LED \
  --period-days 1 \
  --stride-days 14 \
  --max-periods 3 \
  --rounds 1 \
  --output-dir outputs/calibration/greenlight_led_multi_period_smoke
```

For broader non-linear searches, the same workflow can use Optuna through the
optional optimization extra:

```bash
uv run --extra optimization python examples/calibrate_greenlight_multi_period.py \
  --installation HPS \
  --period-days 1 \
  --stride-days 14 \
  --max-periods 8 \
  --backend optuna \
  --optuna-trials 120 \
  --optuna-seed 13 \
  --output-dir outputs/calibration/greenlight_hps_multi_period_optuna
```

Optuna is appropriate here because the objective is multi-period, non-linear
and has interacting parameters. It should be used after the residual/bias
diagnostics define plausible bounds and mechanisms. A small 10-trial smoke run
confirmed that the backend works, but did not beat the initial candidate; this
is expected and should not be read as evidence against Optuna. Meaningful runs
need larger budgets and, ideally, better priors from residual diagnostics.

The workflow scores each candidate over independent windows instead of one
contiguous calibration segment. Each window is initialized from measured
temperature, humidity and CO2, then simulated forward with the same parameter
set. The objective includes level error, increment error and hidden residuals.
The final candidate is passed through the reliability gate before it can be
considered for project export.

Smoke results:

| Installation | Periods | Initial score | Final score | Reliability | Main result |
| --- | ---: | ---: | ---: | --- | --- |
| HPS | 3 | 9.003 | 8.288 | not accepted | CO2, increments and residuals pass on sufficient periods, but temperature/RH/vapour levels remain too biased. |
| LED | 3 | 7.574 | 6.160 | not accepted | Increment and residual layers pass, but temperature/RH/vapour/CO2 level checks still fail. |
| HPS Optuna smoke | 3 | 9.003 | 9.003 | not accepted | 10 trials validated the backend but did not improve over the initial candidate; use larger budgets after narrowing bounds. |

Larger Optuna runs were then executed with 12 independent 24 h windows and 200
trials per installation:

```bash
uv run --extra optimization python examples/calibrate_greenlight_multi_period.py \
  --installation HPS \
  --period-days 1 \
  --stride-days 7 \
  --max-periods 12 \
  --backend optuna \
  --optuna-trials 200 \
  --optuna-seed 31 \
  --output-dir outputs/calibration/greenlight_hps_multi_period_optuna_12p200

uv run --extra optimization python examples/calibrate_greenlight_multi_period.py \
  --installation LED \
  --period-days 1 \
  --stride-days 7 \
  --max-periods 12 \
  --backend optuna \
  --optuna-trials 200 \
  --optuna-seed 37 \
  --output-dir outputs/calibration/greenlight_led_multi_period_optuna_12p200
```

| Installation | Periods | Initial score | Optuna score | Sufficient periods | Reliability | Main result |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| HPS | 12 | 13.067 | 7.2419 | 10/12 | not accepted | Strong objective improvement, but temperature, vapour pressure and CO2 level errors still fail the 24 h ensemble gate. |
| LED | 12 | 12.000 | 4.9728 | 12/12 | not accepted | Strong objective improvement with lower CO2 residuals, but level errors still fail temperature, vapour pressure and CO2 limits. |

This is a useful improvement but not a reliability closure. It says the current
physics can reproduce short-term responses across separated windows better than
before, while still missing slow-state or boundary-condition mechanisms that
set the absolute climate level. The next structural target is therefore not
more single-window fitting; it is to reduce multi-period level bias through
better envelope boundary states, screen/floor moisture storage, LED cooling and
regime-aware initialization/calibration.

The next calibration pass used a staged Optuna backend with the same 12
independent 24 h windows. Each installation received 120 trials for each
physically grouped stage: thermal/ventilation, CO2 distribution and vapour
condensation. This gives 360 objective evaluations per installation while
keeping the search interpretable.

```bash
uv run --extra optimization python examples/calibrate_greenlight_multi_period.py \
  --installation HPS \
  --period-days 1 \
  --stride-days 7 \
  --max-periods 12 \
  --backend optuna-staged \
  --optuna-trials 120 \
  --optuna-seed 41 \
  --output-dir outputs/calibration/greenlight_hps_multi_period_optuna_staged_12p120

uv run --extra optimization python examples/calibrate_greenlight_multi_period.py \
  --installation LED \
  --period-days 1 \
  --stride-days 7 \
  --max-periods 12 \
  --backend optuna-staged \
  --optuna-trials 120 \
  --optuna-seed 43 \
  --output-dir outputs/calibration/greenlight_led_multi_period_optuna_staged_12p120
```

| Installation | Periods | Initial score | Previous Optuna | Staged Optuna | Sufficient periods | Reliability | Main result |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| HPS | 12 | 13.067 | 7.2419 | 6.9204 | 10/12 | not accepted | Better temperature, vapour and CO2 level errors than the prior global Optuna run, but absolute level checks still fail. Increment and heat/vapour residual layers pass; CO2 residual is just above the limit. |
| LED | 12 | 12.000 | 4.9728 | 4.6002 | 12/12 | not accepted | Best current multi-period artifact. Increment and residual layers pass, CO2 p90 passes, and mean CO2 RMSE is close to the limit; temperature and vapour level errors still fail. |

The staged search improved both installations without adding unobserved
humidity equipment to the default calibration. HPS improved from score `7.2419`
to `6.9204`; LED improved from `4.9728` to `4.6002`. The improvements were
largest in absolute CO2 error: HPS mean CO2 RMSE moved from `475 ppm` to
`392 ppm`, and LED from `348 ppm` to `261 ppm`.

The reliability gate still rejects both artifacts because level errors remain
too large. This is now a useful diagnostic result: for both installations,
temperature, relative-humidity, vapour-pressure and CO2 increment RMSE pass the
gate, and heat/vapour residual RMS also pass. The remaining failure is a
multi-period level-bias problem, not a basic dynamic-response failure. Future
calibration should therefore target boundary offsets, weather/sensor alignment,
screen/floor moisture storage, outside CO2 assumptions and documented actuator
states before widening the search to latent dehumidifiers or fogging.

Bias and residual-correlation diagnostics were then regenerated for the staged
Optuna artifacts:

```bash
uv run python examples/diagnose_greenlight_period_bias.py \
  --installation HPS \
  --parameters outputs/calibration/greenlight_hps_multi_period_optuna_staged_12p120/parameters.json \
  --period-days 1 \
  --stride-days 7 \
  --max-periods 12 \
  --output-dir outputs/validation/greenlight_hps_bias_staged_12p120

uv run python examples/diagnose_greenlight_period_bias.py \
  --installation LED \
  --parameters outputs/calibration/greenlight_led_multi_period_optuna_staged_12p120/parameters.json \
  --period-days 1 \
  --stride-days 7 \
  --max-periods 12 \
  --output-dir outputs/validation/greenlight_led_bias_staged_12p120

uv run python examples/diagnose_greenlight_residual_correlations.py \
  --installation HPS \
  --parameters outputs/calibration/greenlight_hps_multi_period_optuna_staged_12p120/parameters.json \
  --period-days 1 \
  --stride-days 7 \
  --max-periods 12 \
  --output-dir outputs/validation/greenlight_hps_residual_correlations_staged_12p120

uv run python examples/diagnose_greenlight_residual_correlations.py \
  --installation LED \
  --parameters outputs/calibration/greenlight_led_multi_period_optuna_staged_12p120/parameters.json \
  --period-days 1 \
  --stride-days 7 \
  --max-periods 12 \
  --output-dir outputs/validation/greenlight_led_residual_correlations_staged_12p120
```

| Installation | Dominant staged bias | Strongest residual-input correlation | Calibration direction |
| --- | --- | --- | --- |
| HPS | CO2 is under-predicted in all major regimes; aggregate bias `-332 ppm`, lighting-on bias `-458 ppm`. | CO2 residual vs processed CO2 injection signal at 5 min lag, `r=0.395`; heat residual vs heating power, `r=-0.290`. | Prioritize CO2 signal timing/memory and sensor mixing. Then inspect pipe/water-side heat dynamics. |
| LED | Night/heating-off temperature is under-predicted; night bias `-5.95 C`, heating-off bias `-7.08 C`. CO2 aggregate bias is much smaller at `-44.7 ppm`. | CO2 residual vs processed CO2 injection signal at 5 min lag, `r=0.485`; heat residual vs heating power, `r=-0.239`. | Prioritize night boundary states and pipe/screen/floor thermal storage; keep improving CO2 timing but do not hide LED night bias inside CO2 parameters. |

This confirms that the next model change should be mechanism-specific. HPS
still needs a stronger CO2 observation/dosing timing model. LED no longer looks
primarily CO2-limited after staged calibration; its largest remaining signal is
night/heating-off thermal and vapour level bias.

## Latent Equipment Hold-Out Check

GreenFlux includes active humidity equipment and CO2 local-mixing models, but
GreenLight only documents the CO2 dosing signal. The humidity equipment
therefore has to be treated as a latent hypothesis unless another data source
confirms it. The comparison script learns a simple dehumidifier/fogging policy
from training-period residuals and evaluates it on hold-out periods:

```bash
uv run python examples/compare_greenlight_latent_equipment.py \
  --installation HPS \
  --parameters outputs/calibration/greenlight_hps_multi_period_optuna_12p200/parameters.json \
  --period-days 1 \
  --stride-days 7 \
  --max-periods 12 \
  --train-fraction 0.5 \
  --output-dir outputs/validation/greenlight_hps_latent_equipment_optuna_12p_holdout

uv run python examples/compare_greenlight_latent_equipment.py \
  --installation LED \
  --parameters outputs/calibration/greenlight_led_multi_period_optuna_12p200/parameters.json \
  --period-days 1 \
  --stride-days 7 \
  --max-periods 12 \
  --train-fraction 0.5 \
  --output-dir outputs/validation/greenlight_led_latent_equipment_optuna_12p_holdout
```

| Installation | Best hold-out variant | Score | T RMSE C | RH RMSE pp | Vapour RMSE Pa | CO2 RMSE ppm | Interpretation |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| HPS | `co2_local_mixing` | 4.582 | 5.84 | 8.92 | 588 | 495 | CO2 sensor-local mixing improves hold-out score slightly; inferred humidity policy is not clearly better than baseline. |
| LED | `co2_local_mixing` | 4.108 | 5.73 | 8.80 | 576 | 367 | CO2 sensor-local mixing is again best, but the gain is small and level errors remain too high. |

The latent-humidity policy does not provide a convincing hold-out gain, and
dynamic cover condensation in the current form worsens RH/vapour. Therefore the
model should not claim an observed GreenLight dehumidifier. The supported
interpretation is narrower: CO2 dosing is observed and local sensor/mixing
effects are plausible, while humidity residuals still point to missing
screen/floor storage, condensation dynamics, crop transpiration calibration or
unobserved humidity-control signals.

## Bias Diagnostics

GreenFlux now includes a bias diagnostic layer for the same period-validation
objects:

```bash
uv run python examples/diagnose_greenlight_period_bias.py \
  --installation HPS \
  --parameters outputs/calibration/greenlight_hps_multi_period_smoke/parameters.json \
  --period-days 1 \
  --stride-days 14 \
  --max-periods 3 \
  --output-dir outputs/calibration/greenlight_hps_multi_period_smoke/bias

uv run python examples/diagnose_greenlight_period_bias.py \
  --installation LED \
  --parameters outputs/calibration/greenlight_led_multi_period_smoke/parameters.json \
  --period-days 1 \
  --stride-days 14 \
  --max-periods 3 \
  --output-dir outputs/calibration/greenlight_led_multi_period_smoke/bias
```

The first diagnostics show the dominant level-bias regimes:

| Installation | Dominant regime | Main bias | Interpretation |
| --- | --- | --- | --- |
| HPS | lighting on | +9.18 C temperature, -20.5 pp RH, +650 Pa vapour | Lighting heat partition and moisture response are too strong during lit periods. |
| HPS | lighting off | -5.21 C temperature, +8.23 pp RH, -342 Pa vapour | Night heating/envelope/screen boundary states are too cold/wet. |
| LED | lighting on | +14.7 C temperature, -32.7 pp RH, +1073 Pa vapour | LED/toplight heat removal or fixture heat partition is missing at lit periods. |
| LED | high humidity | +14.7 C temperature, -35.1 pp RH, +1012 Pa vapour | The model is too hot and too dry in high-humidity regimes; inspect screen/floor moisture storage and condensation. |
| LED | CO2 all regimes | about -287 ppm mean CO2 | CO2 is still under-predicted across periods; inspect dosing memory/local mixing and ventilation losses. |

This narrows the next physics target. The multi-period model does not fail
because short-term dynamics are incoherent; it fails because the absolute
climate level shifts by regime. The next implementation should prioritize:

1. lamp heat partition and LED fixture-cooling heat removal
2. screen/floor moisture storage or condensation state for high-humidity periods
3. slow boundary-state initialization for night/envelope regimes
4. CO2 memory/local mixing across independent replay windows.

## Solver Comparison

The project runner now supports fixed-step Euler and adaptive SciPy IVP
integration:

```bash
uv run greenflux project-run projects/greenlight_hps_bleiswijk/project.json --solver fixed
uv run greenflux project-run projects/greenlight_hps_bleiswijk/project.json --solver ivp
uv run python examples/compare_project_solvers.py projects/greenlight_hps_bleiswijk/project.json
```

Measured GreenLight 24 h project-run comparisons show that adaptive integration
improves the numerical part of the problem, especially humidity increments, but
does not remove the remaining structural model gaps.

| Installation | Variable | Fixed RMSE | IVP RMSE | Fixed increment RMSE | IVP increment RMSE |
| --- | --- | ---: | ---: | ---: | ---: |
| HPS | air temperature | 2.186 C | 2.162 C | 0.1899 C | 0.1854 C |
| HPS | RH | 31.48 pp | 31.46 pp | 1.521 pp | 1.298 pp |
| HPS | vapour pressure | 776.1 Pa | 772.8 Pa | 50.39 Pa | 44.43 Pa |
| HPS | CO2 | 107.6 ppm | 107.0 ppm | 26.29 ppm | 26.46 ppm |
| LED | air temperature | 1.509 C | 1.491 C | 0.1702 C | 0.1682 C |
| LED | RH | 28.07 pp | 28.05 pp | 1.478 pp | 1.268 pp |
| LED | vapour pressure | 850.8 Pa | 846.5 Pa | 49.82 Pa | 44.32 Pa |
| LED | CO2 | 189.3 ppm | 189.0 ppm | 26.04 ppm | 26.29 ppm |

Interpretation: the IVP route is now valuable to users because it is reachable
from project scripts and CLI, and it gives a cleaner dynamic humidity signal.
The large humidity level bias remains a physics/calibration issue rather than a
solver issue.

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
external datasets documented in `docs/data_access.md`; running the
core package, unit tests and packaged examples does not require vendored source
repositories.
