# Codebase Structure

**Analysis Date:** 2026-06-15

## Directory Layout

```
greenhouses/
├── src/greenflux/        # Main package (installed as `greenflux`)
│   ├── cli.py            # CLI entry point (`greenflux` console script)
│   ├── systems/          # Physical model assembly (greenhouse_unit, _ode, greenhouse_1)
│   ├── components/       # Air, solar, screen, greenhouse nodes
│   ├── equations/        # Scalar physics primitives (psychrometrics, fluid flow/heat)
│   ├── flows/            # Coupled heat/vapour/mass transfer wrappers
│   ├── equipment/        # Ventilation, co2, humidity, envelope, heating, lighting, ...
│   ├── crop/             # Staged tomato model, photosynthesis, partitioning, fruit
│   ├── simulators/       # Integration drivers (core=fixed-step Euler, scipy=IVP)
│   ├── projects/         # Declarative project schema, builder, runs, store, paths
│   ├── analysis/         # Validation, calibration, balance decomposition, diagnostics
│   ├── io/               # CSV / xarray / calibration-data readers and writers
│   ├── scenarios/        # Scenario runners (e.g. tomato)
│   ├── weather/          # Weather schema and file loaders (pvlib/epw)
│   ├── fluid/            # Fluid property helpers
│   ├── rootzone/         # Root-zone / substrate models
│   ├── controls/         # Control-signal helpers
│   ├── actuation/        # Actuator management
│   ├── management/       # Higher-level orchestration helpers
│   ├── problems/         # Problem/benchmark definitions
│   ├── benchmarks/       # Benchmark harnesses
│   ├── experiments/      # Experiment scripts/helpers
│   ├── resources/        # Bundled data (Modelica example text tables)
│   ├── constants.py      # Physical constants + unit conversions
│   ├── config.py         # Validated user-facing configuration models
│   ├── interfaces.py     # Reusable port/state objects mirroring Modelica interfaces
│   ├── graph.py          # Minimal equation-graph primitives
│   ├── assets.py         # Greenhouse asset definitions (zones, illumination, screens)
│   └── data.py           # Modelica CombiTimeTable readers
├── examples/             # Runnable example/validation/calibration scripts
├── projects/             # Concrete project definitions (project.json + results)
│   ├── bleiswijk_tomato/
│   ├── greenlight_hps_bleiswijk/
│   └── greenlight_led_bleiswijk/
├── tests/                # Pytest suite (test_*.py)
├── data/                 # Raw measured datasets (data/raw)
├── outputs/              # Generated scenario/example outputs
├── docs/                 # Documentation
├── scripts/              # Auxiliary scripts
├── vendor/               # Vendored references (out of scope): Greenhouses-Library, energydatamodel
├── pyproject.toml        # Package metadata, deps, console script
└── uv.lock               # uv lockfile
```

## Directory Purposes

**`src/greenflux/systems/`:**
- Purpose: Top-level model assembly binding all layers into steppable models.
- Key files: `greenhouse_unit.py` (flux-returning `step`), `greenhouse_unit_ode.py` (vector pack/unpack + derivatives), `greenhouse_1.py` (traceable Modelica port), `examples.py`.

**`src/greenflux/equations/`:**
- Purpose: Pure scalar physics functions ported from `Greenhouses.Functions`.
- Key files: `psychrometrics.py`, `fluid_flow.py`, `fluid_heat_transfer.py`, `functions.py`, `psychrometric_backends.py`.

**`src/greenflux/flows/`:**
- Purpose: Compose scalar equations into coupled transfer results.
- Key files: `heat_and_vapour.py`, `mass_transfer.py`, `canopy_transpiration.py`, `ventilation.py`, `heat_transfer.py`.

**`src/greenflux/equipment/`:**
- Purpose: Actuator and passive-element models, each a dataclass with `output`/`step`.
- Key files: `ventilation.py`, `co2.py`, `humidity.py`, `envelope.py`, `heating.py`, `lighting.py`, `screens.py`, `irrigation.py`, `heat_pumps.py`, `sizing.py`.

**`src/greenflux/crop/`:**
- Purpose: Staged tomato crop biology.
- Key files: `model.py`, `photosynthesis.py`, `partitioning.py`, `fruit_development.py`, `state.py`, `parameters.py`, `_math.py`.

**`src/greenflux/simulators/`:**
- Purpose: Integration drivers.
- Key files: `core.py` (`simulate_fixed_step`, `ModelProtocol`, `SimulationResult`), `scipy.py` (`simulate_ivp`, `ScipyIVPOptions`), `air.py` (Euler air-temperature helper).

**`src/greenflux/projects/`:**
- Purpose: Declarative project lifecycle.
- Key files: `schema.py` (validated definitions + JSON mapping), `builder.py` (build units, resolve controls, run helpers), `runs.py` (run-to-disk orchestration), `store.py` (`ProjectStore` load/save), `paths.py` (result directory layout), `calibration.py`.

**`src/greenflux/analysis/`:**
- Purpose: Validation, calibration, diagnostics.
- Key files: `greenlight_validation.py` (`simulate_greenlight_open_loop`), `multiperiod_calibration.py`, `balance_decomposition.py`, `hierarchical_calibration.py`, `metrics.py`, `sensitivity.py`, `reliability.py`.

**`projects/` (repo root):**
- Purpose: Concrete project instances. Each holds `project.json`, `README.md`, `scripts/`, and a `results/` folder for run outputs.

**`vendor/`:**
- Purpose: Vendored upstream references (`Greenhouses-Library` Modelica source, `energydatamodel`). Out of scope; do not modify or import at runtime.

## Key File Locations

**Entry Points:**
- `src/greenflux/cli.py`: CLI (`greenflux run`, `greenflux project-run`).
- `src/greenflux/systems/greenhouse_unit.py`: `GreenhouseUnit.step` physics assembly.
- `src/greenflux/projects/runs.py`: `run_project_greenhouse_unit_case`.
- `src/greenflux/analysis/greenlight_validation.py`: `simulate_greenlight_open_loop`.

**Configuration:**
- `pyproject.toml`: package metadata, deps, `[project.scripts] greenflux`.
- `src/greenflux/config.py`, `src/greenflux/constants.py`.
- `projects/<id>/project.json`: per-project model definition.

**Core Logic:**
- `src/greenflux/systems/`, `src/greenflux/flows/`, `src/greenflux/equipment/`, `src/greenflux/crop/`, `src/greenflux/equations/`.

**Testing:**
- `tests/test_*.py` (e.g. `test_architecture.py`, `test_air.py`, `test_canopy_transpiration.py`).

## Naming Conventions

**Files:**
- snake_case modules named by domain noun: `greenhouse_unit.py`, `mass_transfer.py`.
- ODE/vector helpers suffixed `_ode`: `greenhouse_unit_ode.py`.
- Tests prefixed `test_`: `test_balance_decomposition.py`.

**Directories:**
- Lowercase plural by layer/domain: `equations/`, `flows/`, `equipment/`, `systems/`.

**Symbols:**
- Dataclasses per layer follow the quintet: `<Thing>Parameters`, `<Thing>State`, `<Thing>Inputs`, `<Thing>Fluxes`, `<Thing>Step`.
- Field names carry explicit unit suffixes: `air_temperature_k`, `vapour_pressure_pa`, `co2_mg_m3`, `*_w_m2`, `*_kg_m2_s`.
- Functions are snake_case verbs: `simulate_fixed_step`, `solve_canopy_equilibrium`, `pack_greenhouse_unit_state`.

## Where to Add New Code

**New physical equation (scalar):**
- Implementation: `src/greenflux/equations/<domain>.py`.
- Tests: `tests/test_<domain>.py`.

**New equipment element:**
- Implementation: `src/greenflux/equipment/<element>.py` as a frozen dataclass with `output`/`step`.
- Wire into assembly: add parameter field to `GreenhouseUnitParameters` and a flux field to `GreenhouseUnitFluxes`; populate in both `greenhouse_unit.py:step` and `greenhouse_unit_ode.py` derivatives.

**New coupled flow:**
- Implementation: `src/greenflux/flows/<flow>.py` composing equation primitives.

**New crop process:**
- Implementation: `src/greenflux/crop/<process>.py`; integrate via `crop/model.py`.

**New project definition:**
- Data: `projects/<project_id>/project.json` (loaded via `projects/store.py`).
- Schema changes: `src/greenflux/projects/schema.py`.

**New analysis/validation workflow:**
- Implementation: `src/greenflux/analysis/<workflow>.py`.
- Runnable script: `examples/<workflow>.py`.

**Shared constants/conversions:**
- `src/greenflux/constants.py`.

## Special Directories

**`vendor/`:**
- Purpose: Upstream Modelica library and data-model references.
- Generated: No. Committed: Yes. Runtime use: None.

**`outputs/`:**
- Purpose: Generated scenario/example artifacts.
- Generated: Yes. Committed: Typically not (build output).

**`projects/<id>/results/`:**
- Purpose: Per-run timeseries CSV, summary JSON, statistics, figures.
- Generated: Yes, by `projects/runs.py`.

**`src/greenflux/resources/`:**
- Purpose: Bundled Modelica example text tables (declared as package data in `pyproject.toml`).
- Generated: No. Committed: Yes.

---

*Structure analysis: 2026-06-15*
