# Technology Stack

**Analysis Date:** 2026-06-15

## Languages

**Primary:**
- Python 3.10+ (`requires-python = ">=3.10"` in `pyproject.toml`) - All core simulator, CLI, analysis and project code under `src/greenflux/`. Classified for 3.10–3.13.

**Secondary:**
- Modelica text tables (`CombiTimeTable` format) - Not executed; consumed as numeric data resources. Parser: `src/greenflux/data.py` (`load_modelica_table`). Bundled examples in `src/greenflux/resources/modelica_examples/*.txt`.
- JSON - Project definitions and calibration profiles (e.g. `projects/*/project.json`).
- TOML / YAML - Scenario input files (consumed by the `greenflux run` CLI command).

## Runtime

**Environment:**
- CPython 3.10–3.13. Pure-Python package, no compiled extensions in core (numba is optional JIT).
- Local virtualenv present at `.venv/`.

**Package Manager:**
- `uv` (project hint). Lockfile `uv.lock` is present (committed).
- Build backend: `setuptools>=64.0` + `wheel` (`[build-system]` in `pyproject.toml`).
- Packages discovered via `[tool.setuptools.packages.find] where = ["src"]` (src layout).

## Frameworks

**Core:**
- No web/application framework. This is an offline scientific simulator.
- `numpy>=1.24` - The only mandatory runtime dependency; numeric state, vectorised flows, ODE state vectors.

**Testing:**
- `pytest>=7` (optional extra `dev`). Tests under `tests/`. Cache present at `.pytest_cache/`.

**Build/Dev:**
- `setuptools` build backend.
- `ruff` used for linting (cache present at `.ruff_cache/0.15.17`; not declared in `pyproject.toml` extras — run via `uvx`/external tooling).

## Key Dependencies

Mandatory:
- `numpy>=1.24` - Sole hard dependency; core numerics.

Optional extras (`[project.optional-dependencies]` in `pyproject.toml`) — feature-gated, imported lazily:

| Extra | Packages | Purpose |
|-------|----------|---------|
| `simulation` | `numpy>=1.21`, `scipy>=1.8` | `scipy.integrate.solve_ivp` ODE solver (`src/greenflux/simulators/scipy.py`, `systems/greenhouse_unit_ode.py`) |
| `data` | `pandas>=2.0`, `xarray>=2024.1` | Dataset/CSV loading, NetCDF output (`src/greenflux/io/xarray.py`, `io/calibration_data.py`) |
| `config` | `pydantic>=2`, `tomli` (py<3.11) | Scenario settings models + TOML parsing (`src/greenflux/config.py`) |
| `scenarios` | `pyyaml>=6` | YAML scenario files |
| `plots` | `matplotlib>=3.7`, `numpy>=1.24` | PNG figure generation |
| `optimization` | `optuna>=4` | TPE calibration sampler (`src/greenflux/analysis/optimization.py`) |
| `psychrometrics` | `psychrolib>=2.5`, `CoolProp>=7.0` | Psychrometric backends (`src/greenflux/equations/psychrometric_backends.py`) |
| `equipment-modeling` | `CoolProp>=7.0` | Fluid/equipment property modelling |
| `solar` | `pvlib>=0.10` | Solar position/irradiance |
| `units` | `pint>=0.23` | Unit handling |
| `performance` | `numba>=0.59` | Optional JIT acceleration |
| `edm` | `energydatamodel>=0.7.0` (py>=3.12) | Optional `vendor/energydatamodel` integration |
| `dev` | `pytest>=7` | Tests |
| `all` | union of the above | Full install |

**Lazy-import pattern:** Optional dependencies are imported inside functions/methods (e.g. `import optuna` at `src/greenflux/analysis/optimization.py:142`; `import tomli as tomllib` in `config.py:117`; `pydantic` guarded with `BaseModel = object` fallback in `config.py:15-19`). Core import of `greenflux` requires only numpy.

## Configuration

**Project / scenario inputs:**
- Project definitions: `projects/<project_id>/project.json` (geometry, equipment, crop, empirical coefficients, calibration profiles, simulation cases, site).
- Scenario files: TOML or YAML, passed to `greenflux run <scenario>`; parsed and validated in `src/greenflux/config.py` (pydantic `BaseModel` settings classes when available).
- Project schema/validation: `src/greenflux/projects/schema.py`, `projects/store.py`, `projects/paths.py`.

**Build:**
- `pyproject.toml` - Single source of build, dependency and metadata config.
- `[tool.setuptools.package-data]` ships `greenflux/resources/modelica_examples/*.txt`.

**No environment variables / `.env`:** No `.env*` files; no secret-backed configuration. Fully file-driven.

## Platform Requirements

**Development:**
- Python 3.10–3.13, `uv` for environment/dependency management.
- `uv sync` / install extras as needed (e.g. `uv pip install -e ".[all]"`).
- Run tests with `pytest`.

**Production:**
- Not a deployed service. Distributed as a wheel/CLI (`greenflux` console script → `greenflux.cli:main`, `[project.scripts]`). Runs locally / on compute nodes for batch simulation and calibration.

## CLI Entry Point

- Console script `greenflux` → `src/greenflux/cli.py:main` (argparse).
- Subcommands: `run` (TOML/YAML scenario; flags `--staged`, `--plots`, `--xarray`) and `project-run` (`projects/<id>/project.json`; flags `--solver fixed|ivp`, `--ivp-method RK45`, `--data-root data/raw`, initial-condition and control overrides).

## Vendored Code

- `vendor/energydatamodel/` - Unrelated third-party code, gated behind the optional `edm` extra (py>=3.12). Out of scope for the core simulator.

---

*Stack analysis: 2026-06-15*
