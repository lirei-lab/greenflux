# External Integrations

**Analysis Date:** 2026-06-15

## Overview

GreenFlux is an **offline scientific simulator**. It has **no network integrations**: no HTTP APIs, no databases, no auth providers, no webhooks, no cloud services, and no telemetry. All external coupling is through **local file inputs** (measured datasets, scenario/project files) and **local file outputs** (CSV/NetCDF/PNG). Optional Python scientific libraries provide solver, plotting and optimisation capabilities.

This document therefore describes the **external data inputs**, the **scientific library integrations**, and how **projects/datasets are wired**.

## External Data Inputs (measured datasets)

Datasets are downloaded once into `data/raw/` (download landing pages cached in `data/downloads/`). Inventory and provenance documented in `docs/data/downloaded_datasets.md`.

**GreenLight LED/HPS (Bleiswijk) — primary calibration/validation dataset:**
- Source DOI: `https://doi.org/10.4121/78968e1b-eaea-4f37-89f9-2b98ba3ed865` (4TU.ResearchData). License: CC BY-SA 4.0.
- Local extract: `data/raw/greenlight_led_hps/`
- Key files: `Raw data/Weather raw.csv`, `Raw data/HPS raw.csv`, `Raw data/LED raw.csv`, `Processed data/dataHPS.csv`, `Processed data/dataLED.csv`.
- Headerless processed columns are defined in `data/raw/greenlight_Readme.txt`; methodology in `greenlight_Methodology.txt`.
- Site: WUR Bleiswijk (lat 52.03, lon 4.53, Europe/Amsterdam), tomato cv. Sunstream.

**WUR Autonomous Greenhouse Challenge 2019 (AGC):**
- Source DOI: `https://doi.org/10.4121/uuid:88d22c60-21b3-4ea8-90db-20249a5be2a7`. License: CC0.
- Local extract: `data/raw/agc_2019/` (e.g. `Weather/Weather.csv`, `Reference/GreenhouseClimate.csv`, `Reference/Resources.csv`, `Reference/Production.csv`).
- Used by crop-calibration examples (`examples/calibrate_agc_crop.py`).

**Loaders:**
- `src/greenflux/io/calibration_data.py` - Reads measured CSV datasets (pandas).
- `src/greenflux/io/crop.py` - Crop dataset loaders.
- `src/greenflux/data.py` - Modelica `CombiTimeTable` text-table reader (`load_modelica_table`) with linear interpolation; bundled examples in `src/greenflux/resources/modelica_examples/`.

**Time normalisation:** GreenLight raw files use `Local time` strings (e.g. `19.10.09 15:15`); AGC files use MATLAB/Excel day numbers (`%time`). See `docs/data/downloaded_datasets.md` for the mapping to simulator weather fields.

## Data Storage

**Databases:** None.

**File storage:** Local filesystem only.
- Inputs: `data/raw/` (measured datasets), `projects/<id>/project.json`.
- Outputs: `outputs/` (calibration, validation, diagnostics) and `projects/<id>/results/` (per-run project results).

**Caching:** None (tooling caches only: `.pytest_cache/`, `.ruff_cache/`).

## Scientific Library Integrations (optional, lazy-imported)

| Library | Role | Wired in |
|---------|------|----------|
| `numpy` | Core numerics (mandatory) | throughout `src/greenflux` |
| `scipy` | `solve_ivp` ODE integration (`--solver ivp`) | `src/greenflux/simulators/scipy.py`, `systems/greenhouse_unit_ode.py`, `projects/runs.py` |
| `pandas` | CSV/dataset ingest | `src/greenflux/io/calibration_data.py`, `io/crop.py` |
| `xarray` | NetCDF dataset output (`--xarray`) | `src/greenflux/io/xarray.py` |
| `matplotlib` | PNG figures (`--plots`) | `examples/plot_validation.py`, `examples/tomato_plots.py`, scenario writers |
| `optuna` | TPE sampler for calibration (`optuna.create_study`, `TPESampler`) | `src/greenflux/analysis/optimization.py:142-147` |
| `pydantic` | Scenario settings validation models | `src/greenflux/config.py` |
| `psychrolib` / `CoolProp` | Psychrometric / fluid property backends | `src/greenflux/equations/psychrometric_backends.py`, `src/greenflux/fluid/` |
| `pvlib` | Solar position/irradiance (optional) | `solar` extra |
| `pint` | Unit handling (optional) | `units` extra |
| `numba` | Optional JIT acceleration | `performance` extra |
| `pyyaml` / `tomli` | Scenario file parsing | `src/greenflux/config.py`, CLI `run` |

All optional libraries are imported inside functions and raise actionable `ModuleNotFoundError` messages when the matching extra is not installed (e.g. `config.py:119`).

## How Projects & Datasets Are Wired

1. A project lives at `projects/<project_id>/` with `project.json` (geometry, equipment, crop, empirical coefficients, `calibration_profiles`, `simulations` cases, `site`, `metadata`).
2. `site.weather_source` / simulation `forcing_source` (e.g. `"greenlight:HPS"`) bind a case to a measured dataset under `data/raw/` (root overridable via CLI `--data-root`).
3. `greenflux project-run projects/<id>/project.json --case <name>` (`src/greenflux/cli.py`) builds the model via `src/greenflux/projects/builder.py` and runs it through `src/greenflux/projects/runs.py`.
4. Results are written into `projects/<id>/results/<run-id>/` (timestamped) and, for batch work, into `outputs/`.
5. Calibration profiles reference their source artifact (e.g. `outputs/calibration/greenlight_hps_full_12p120/parameters.json`); calibration runners are example scripts (`examples/calibrate_greenlight_*.py`) wired through `src/greenflux/projects/calibration.py` and `src/greenflux/analysis/optimization.py`.

Existing projects: `projects/bleiswijk_tomato/`, `projects/greenlight_hps_bleiswijk/`, `projects/greenlight_led_bleiswijk/`.

## Authentication & Identity

Not applicable — no auth, no users, no network.

## Monitoring & Observability

Not applicable — no error tracking or telemetry. Diagnostics are file outputs under `outputs/diagnostics/` and `outputs/validation/`.

## CI/CD & Deployment

**Hosting:** None (library/CLI, run locally).

**CI pipeline:** None detected in-repo (note: active git dir is the `.git-local` sandbox artifact; standard `git`/CI metadata not authoritative here).

## Environment Configuration

**Required env vars:** None.

**Secrets:** None. No `.env*`, credential, or key files present.

## Webhooks & Callbacks

**Incoming:** None.

**Outgoing:** None.

## Vendored Code

- `vendor/energydatamodel/` - Unrelated third-party package, optional `edm` extra (py>=3.12). Not part of core data flow.

---

*Integration audit: 2026-06-15*
