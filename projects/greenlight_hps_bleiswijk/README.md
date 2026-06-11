# GreenLight HPS Bleiswijk

Calibrated GreenFlux project for the GreenLight HPS Bleiswijk tomato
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
  2009-2010, HPS compartment.
- Methodology metadata defines the base project: tomato cultivar `Sunstream`,
  compartment floor area 144 m2, 5.7 m eave height, 6.7 m ridge height, 23 deg
  roof slope, HPS top lighting at 110 W m-2 and 1.8 umol PAR/J, and nominal CO2
  dosing capacity of 720 mg s-1 per compartment, represented as 5 mg m-2 s-1.
- The calibration used measured outdoor weather and measured actuator traces:
  lighting, roof vents, energy screen, blackout screen, pipe temperatures and
  CO2 dosing state.
- Physical parameters now come from the **12-period staged Optuna** calibration
  `outputs/calibration/greenlight_hps_full_12p120/parameters.json`, with the
  canopy energy node, a floor/soil **thermal-mass node** (capacity 4e5 J m-2 K-1,
  exchange 12 W m-2 K-1) and a **moisture-buffer node** enabled. This replaced an
  earlier single-window replay fit that the out-of-sample audit exposed as
  severely overfit; the thermal-mass node fixes the night-time temperature crash
  and the moisture-buffer node fixes the day-wet/night-dry humidity swing.
- Calibration quality is reported **out-of-sample** (the honest figure):
  temperature RMSE **~2.08 C**, RH RMSE **~9.0 pp** and vapour-pressure RMSE
  ~332 Pa, averaged over a held-out day-window set sampling the full ~112-day
  dataset. The previous single-window replay fit reported 2.19 C, but that was
  in-sample on one day and degraded to ~15 C / ~34 pp out-of-sample; see
  `docs/uncertainty_and_residual_diagnostics.md` and
  `examples/audit_calibration_out_of_sample.py`.

The public repository stores the exported calibrated `project.json`; raw
datasets and generated calibration artifacts are intentionally external/local.
New calibration runs use the residual-aware objective by default, so a fresh
`scripts/calibrate.py` run can produce different candidate parameters. Reexport
`project.json` only after the candidate improves state errors, hidden residuals
and operating-regime diagnostics together.

## Current Multi-Period Calibration Artifacts

The latest retained calibration artifact for this project is:

```text
projects/greenlight_hps_bleiswijk/calibration/multi_period_optuna_staged_12p120/
```

It was produced with 12 independent 24 h windows, staged Optuna search and 360
objective evaluations. The score is 6.9204 with 10/12 sufficient periods. The
reliability gate is still `not_accepted_for_scope`, so these parameters are
kept as the current best multi-period candidate and diagnostic baseline, not
automatically promoted into `project.json`.

The matching diagnostics are stored under:

```text
projects/greenlight_hps_bleiswijk/results/diagnostics/staged_12p120/
```

The dominant remaining issue is persistent CO2 under-prediction across major
regimes, so the next model change should focus on CO2 timing/memory and sensor
mixing before broadening unrelated equipment parameters.

## Run With CLI

```bash
uv run --extra plots greenflux project-run projects/greenlight_hps_bleiswijk/project.json --run-id baseline --plots
uv run greenflux project-run projects/greenlight_hps_bleiswijk/project.json --run-id baseline_ivp --solver ivp
uv run python examples/compare_project_solvers.py projects/greenlight_hps_bleiswijk/project.json
```

## Run With Project Script

```bash
uv run --extra plots python projects/greenlight_hps_bleiswijk/scripts/run_simulation.py --run-id baseline --plots
uv run python projects/greenlight_hps_bleiswijk/scripts/run_simulation.py --run-id baseline_ivp --solver ivp
```

## Calibrate And Validate

These commands use the external GreenLight raw dataset at
`data/raw/greenlight_led_hps` and write artifacts inside this project folder:

```bash
uv run python projects/greenlight_hps_bleiswijk/scripts/calibrate.py --run-id baseline --limit 289
uv run python projects/greenlight_hps_bleiswijk/scripts/validate.py --run-id 24h --hours 24 --calibration-hours 6
uv run python examples/validate_greenlight_long_crop_coupled.py --installation HPS --days 7
```

Calibration outputs are written to:

```text
projects/greenlight_hps_bleiswijk/calibration/greenlight_replay/baseline/
```

Validation outputs are written to:

```text
projects/greenlight_hps_bleiswijk/results/validation/greenlight_open_loop/24h/
projects/greenlight_hps_bleiswijk/results/validation/greenlight_crop_coupled_7d/baseline/
```

## Run With SDK

```python
from pathlib import Path

from greenflux.projects.runs import ProjectWorkspace

workspace = ProjectWorkspace.from_project_dir(
    "projects/greenlight_hps_bleiswijk",
    data_root=Path("data/raw"),
)
run = workspace.run_greenhouse_unit_case(run_id="baseline", plots=True)

print(run.paths.timeseries_csv)
print(run.paths.figures)
print(run.result.final_state.co2_mg_m3)

calibration = workspace.calibrate_greenlight_replay(
    installation="HPS",
    run_id="baseline",
    data_root=Path("data/raw/greenlight_led_hps"),
)
validation = workspace.validate_greenlight_open_loop(
    installation="HPS",
    run_id="24h",
    data_root=Path("data/raw/greenlight_led_hps"),
)

print(calibration.paths.parameters_json)
print(validation.paths.report_md)
```

Outputs are written to:

```text
projects/greenlight_hps_bleiswijk/results/measured_open_loop/baseline/
```

With plots enabled, that folder includes `climate.png`, `actuation.png` and
`crop.png`.

## Latest Project-Run Quality

The latest measured-control project run was generated with:

```bash
uv run --extra plots python projects/greenlight_hps_bleiswijk/scripts/run_simulation.py --run-id measured_quality_v3 --plots
```

Outputs:

```text
projects/greenlight_hps_bleiswijk/results/measured_open_loop/measured_quality_v3/
```

Quality summary for the first 24 h GreenLight window:

| Variable | RMSE | Bias | Increment RMSE |
| --- | ---: | ---: | ---: |
| air temperature | 2.186 C | -0.898 C | 0.190 C |
| relative humidity | 31.48 pp | 31.24 pp | 1.521 pp |
| vapour pressure | 776.1 Pa | 709.5 Pa | 50.39 Pa |
| CO2 | 107.6 ppm | -60.61 ppm | 26.29 ppm |

Temperature is now in the useful range for this project-run path. Humidity and
vapour pressure remain too high in the simulation, so the next project-model
work should focus on condensation/dehumidification and moisture-storage
mechanisms.

The real measured-weather replay requires the external GreenLight dataset under
`data/raw/greenlight_led_hps`.
