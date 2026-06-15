# GreenLight LED Bleiswijk

Calibrated GreenFlux project for the GreenLight LED Bleiswijk tomato
installation. It stores calibrated envelope, ventilation and CO2 equipment
parameters plus a `measured_replay` calibration profile derived from the
GreenLight LED/HPS dataset.

## Structure

- `project.json`: calibrated project definition.
- `scripts/run_simulation.py`: project-local launcher.
- `scripts/calibrate.py`: project-local measured-replay calibration launcher.
- `scripts/validate.py`: project-local measured-replay validation launcher.
- `calibration/`: generated local calibration artifacts ignored by git.
- `results/`: generated local run outputs ignored by git.

## Parameter Provenance

This project is exported from the GreenLight measured-replay calibration
workflow documented in `docs/real_data_validation.md`.

- Dataset source: GreenLight LED/HPS Bleiswijk tomato evaluation data,
  2009-2010, LED compartment.
- Methodology metadata defines the base project: tomato cultivar `Sunstream`,
  compartment floor area 144 m2, 5.7 m eave height, 6.7 m ridge height, 23 deg
  roof slope, LED top lighting at 116 W m-2 and 1.6 umol PAR/J, and nominal CO2
  dosing capacity of 720 mg s-1 per compartment, represented as 5 mg m-2 s-1.
- The calibration used measured outdoor weather and measured actuator traces:
  lighting, roof vents, energy screen, blackout screen, pipe temperatures and
  CO2 dosing state.
- Physical parameters now come from the **12-period staged Optuna** calibration
  `outputs/calibration/greenlight_led_full_12p120/parameters.json`, with a
  floor/soil **thermal-mass node** (capacity 4e5 J m-2 K-1, exchange 12
  W m-2 K-1) and a **moisture-buffer node** enabled. This replaced an earlier
  single-window replay fit that the out-of-sample audit exposed as severely
  overfit; the thermal-mass node fixes the night-time temperature crash and the
  moisture-buffer node fixes the day-wet/night-dry humidity swing. The canopy
  energy node is left **off** for LED, where it regressed humidity and vapour
  out-of-sample.
- Calibration quality is reported **out-of-sample** (the honest figure):
  temperature RMSE **~2.0 C**, RH RMSE **~7.4 pp** and vapour-pressure RMSE
  ~256 Pa (moisture-buffer exchange retuned to 2e-8), averaged over a held-out
  day-window set sampling the full ~112-day
  dataset. The previous single-window replay fit reported 1.51 C, but that was
  in-sample on one day and degraded to ~22 C / ~48 pp out-of-sample; see
  `docs/uncertainty_and_residual_diagnostics.md` and
  `examples/audit_calibration_out_of_sample.py`.
- CO2 is **controlled-tracking**, not predicted: the dataset carries a binary
  dosing status (not a flux), which makes raw-replay CO2 structurally *inverted*
  versus measured. Dosing toward the measured setpoint
  (`--co2-setpoint-gain`, default 0.03) gives out-of-sample CO2 RMSE **~82 ppm**;
  the raw binary path (~710 ppm, inverted) should not be used. See the CO2 section
  of `docs/uncertainty_and_residual_diagnostics.md`.

The public repository stores the exported calibrated `project.json`; raw
datasets and generated calibration artifacts are intentionally external/local.
New calibration runs use the residual-aware objective by default, so a fresh
`scripts/calibrate.py` run can produce different candidate parameters. Reexport
`project.json` only after the candidate improves state errors, hidden residuals
and operating-regime diagnostics together.

## Current Multi-Period Calibration Artifacts

The latest retained calibration artifact for this project is:

```text
projects/greenlight_led_bleiswijk/calibration/multi_period_optuna_staged_12p120/
```

It was produced with 12 independent 24 h windows, staged Optuna search and 360
objective evaluations. The score is 4.6002 with 12/12 sufficient periods. The
reliability gate is still `not_accepted_for_scope`, so these parameters are
kept as the current best multi-period candidate and diagnostic baseline, not
automatically promoted into `project.json`.

The matching diagnostics are stored under:

```text
projects/greenlight_led_bleiswijk/results/diagnostics/staged_12p120/
```

The dominant remaining issue is night/heating-off temperature and vapour level
bias. CO2 is much closer after staged calibration, so the next model change
should focus on slow thermal boundary states, pipe/screen/floor dynamics and
night initialization before widening CO2 parameters again.

## Run With CLI

```bash
uv run --extra plots greenflux project-run projects/greenlight_led_bleiswijk/project.json --run-id baseline --plots
uv run greenflux project-run projects/greenlight_led_bleiswijk/project.json --run-id baseline_ivp --solver ivp
uv run python examples/compare_project_solvers.py projects/greenlight_led_bleiswijk/project.json
```

## Run With Project Script

```bash
uv run --extra plots python projects/greenlight_led_bleiswijk/scripts/run_simulation.py --run-id baseline --plots
uv run python projects/greenlight_led_bleiswijk/scripts/run_simulation.py --run-id baseline_ivp --solver ivp
```

## Calibrate And Validate

These commands use the external GreenLight raw dataset at
`data/raw/greenlight_led_hps` and write artifacts inside this project folder:

```bash
uv run python projects/greenlight_led_bleiswijk/scripts/calibrate.py --run-id baseline --limit 289
uv run python projects/greenlight_led_bleiswijk/scripts/validate.py --run-id 24h --hours 24 --calibration-hours 6
uv run python examples/validate_greenlight_long_crop_coupled.py --installation LED --days 7
```

Calibration outputs are written to:

```text
projects/greenlight_led_bleiswijk/calibration/greenlight_replay/baseline/
```

Validation outputs are written to:

```text
projects/greenlight_led_bleiswijk/results/validation/greenlight_open_loop/24h/
projects/greenlight_led_bleiswijk/results/validation/greenlight_crop_coupled_7d/baseline/
```

## Run With SDK

```python
from pathlib import Path

from greenflux.projects.runs import ProjectWorkspace

workspace = ProjectWorkspace.from_project_dir(
    "projects/greenlight_led_bleiswijk",
    data_root=Path("data/raw"),
)
run = workspace.run_greenhouse_unit_case(run_id="baseline", plots=True)

print(run.paths.summary_json)
print(run.paths.figures)
print(run.result.final_state.vapour_pressure_pa)

calibration = workspace.calibrate_greenlight_replay(
    installation="LED",
    run_id="baseline",
    data_root=Path("data/raw/greenlight_led_hps"),
)
validation = workspace.validate_greenlight_open_loop(
    installation="LED",
    run_id="24h",
    data_root=Path("data/raw/greenlight_led_hps"),
)

print(calibration.paths.parameters_json)
print(validation.paths.report_md)
```

Outputs are written to:

```text
projects/greenlight_led_bleiswijk/results/measured_open_loop/baseline/
```

With plots enabled, that folder includes `climate.png`, `actuation.png` and
`crop.png`.

## Latest Project-Run Quality

A measured-control project run is generated with:

```bash
uv run --extra simulation greenflux project-run projects/greenlight_led_bleiswijk/project.json --run-id baseline --solver ivp
```

Outputs land under
`projects/greenlight_led_bleiswijk/results/measured_open_loop/baseline/`.

Quality summary for the first 24 h window via this **project-run path** (a simpler
weather/actuator forcing than the calibrated GreenLight replay, so its numbers are
higher than the out-of-sample replay accuracy quoted under *Parameter Provenance*):

| Variable | RMSE | Bias | Increment RMSE |
| --- | ---: | ---: | ---: |
| air temperature | 7.83 C | -7.28 C | 0.27 C |
| relative humidity | 28.7 pp | +28.4 pp | 1.57 pp |
| vapour pressure | 401 Pa | -158 Pa | 47.8 Pa |
| CO2 | 197 ppm | -128 ppm | 18.7 ppm |

The canonical accuracy figure is the out-of-sample replay number in *Parameter
Provenance* (~1.9 C temperature, ~8 pp RH); this project-run path is a lighter
diagnostic that does not apply the GreenLight pipe/CO2-memory replay model. The
first-24 h window is an atypically hard day for the multi-period calibration,
which is why its temperature here is higher than the out-of-sample average.

The real measured-weather replay requires the external GreenLight dataset under
`data/raw/greenlight_led_hps`.
