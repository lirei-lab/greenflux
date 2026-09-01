## Project

**GreenFlux — Full-Physics Adaptive (IVP) Solver Parity**

GreenFlux is a modular Python greenhouse simulator (`greenflux` package, `greenflux` CLI, managed with `uv`) that models greenhouse climate (air temperature, humidity/vapour, CO2) and tomato crop dynamics, validated against the GreenLight HPS/LED Bleiswijk measured-replay dataset. This milestone brings the simulator's full physics — the floor/soil thermal-mass node, the moisture-buffer node, CO2 setpoint-tracking dosing, and dynamic cover-condensation states — into the SciPy adaptive **IVP** (`solve_ivp`) derivative path, which today carries only the canopy + transpiration terms. The goal is to make the adaptive solver a true equal of (and ultimately better than) the explicit fixed-step path, then promote it to the recommended default.

**Core Value:** The IVP/ODE path must reproduce the explicit-step physics correctly (parity-verified) so the adaptive solver delivers the **validated** climate accuracy without the fixed-step artifacts — if that one thing fails, the milestone has no value.

### Constraints

- **Tech stack**: Python 3.10+, `uv`; `numpy` core; IVP requires the `simulation` extra (`scipy`), recalibration requires the `optimization` extra (`optuna`) — keep these lazy-imported and feature-gated.
- **Compatibility**: the explicit fixed-step path must remain functional and deterministic (dataset generation depends on it) even after IVP becomes the default.
- **Correctness bar**: IVP must pass an explicit-vs-fine-step parity test before any accuracy or default-promotion claims.
- **Quality**: every change keeps the test suite green (`pytest` via `dev` extra) and follows the repo conventions (frozen dataclasses, kw-only flux fns, `*_clipping_*` conservation diagnostics, no silent `max(0.0, …)` guards).
- **Process**: commits end with the project's `Co-Authored-By` trailer.

## Technology Stack

## Languages

- Python 3.10+ (`requires-python = ">=3.10"` in `pyproject.toml`) - All core simulator, CLI, analysis and project code under `src/greenflux/`. Classified for 3.10–3.13.
- Modelica text tables (`CombiTimeTable` format) - Not executed; consumed as numeric data resources. Parser: `src/greenflux/data.py` (`load_modelica_table`). Bundled examples in `src/greenflux/resources/modelica_examples/*.txt`.
- JSON - Project definitions and calibration profiles (e.g. `projects/*/project.json`).
- TOML / YAML - Scenario input files (consumed by the `greenflux run` CLI command).

## Runtime

- CPython 3.10–3.13. Pure-Python package, no compiled extensions in core (numba is optional JIT).
- Local virtualenv present at `.venv/`.
- `uv` (project hint). Lockfile `uv.lock` is present (committed).
- Build backend: `setuptools>=64.0` + `wheel` (`[build-system]` in `pyproject.toml`).
- Packages discovered via `[tool.setuptools.packages.find] where = ["src"]` (src layout).

## Frameworks

- No web/application framework. This is an offline scientific simulator.
- `numpy>=1.24` - The only mandatory runtime dependency; numeric state, vectorised flows, ODE state vectors.
- `pytest>=7` (optional extra `dev`). Tests under `tests/`. Cache present at `.pytest_cache/`.
- `setuptools` build backend.
- `ruff` used for linting (cache present at `.ruff_cache/0.15.17`; not declared in `pyproject.toml` extras — run via `uvx`/external tooling).

## Key Dependencies

- `numpy>=1.24` - Sole hard dependency; core numerics.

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

## Configuration

- Project definitions: `projects/<project_id>/project.json` (geometry, equipment, crop, empirical coefficients, calibration profiles, simulation cases, site).
- Scenario files: TOML or YAML, passed to `greenflux run <scenario>`; parsed and validated in `src/greenflux/config.py` (pydantic `BaseModel` settings classes when available).
- Project schema/validation: `src/greenflux/projects/schema.py`, `projects/store.py`, `projects/paths.py`.
- `pyproject.toml` - Single source of build, dependency and metadata config.
- `[tool.setuptools.package-data]` ships `greenflux/resources/modelica_examples/*.txt`.

## Platform Requirements

- Python 3.10–3.13, `uv` for environment/dependency management.
- `uv sync` / install extras as needed (e.g. `uv pip install -e ".[all]"`).
- Run tests with `pytest`.
- Not a deployed service. Distributed as a wheel/CLI (`greenflux` console script → `greenflux.cli:main`, `[project.scripts]`). Runs locally / on compute nodes for batch simulation and calibration.

## CLI Entry Point

- Console script `greenflux` → `src/greenflux/cli.py:main` (argparse).
- Subcommands: `run` (TOML/YAML scenario; flags `--staged`, `--plots`, `--xarray`) and `project-run` (`projects/<id>/project.json`; flags `--solver fixed|ivp`, `--ivp-method RK45`, `--data-root data/raw`, initial-condition and control overrides).

## Vendored Code

- `vendor/energydatamodel/` - Unrelated third-party code, gated behind the optional `edm` extra (py>=3.12). Out of scope for the core simulator.

## Conventions

## Naming Patterns

- `snake_case.py`, organized by physical domain package (`equations`, `flows`,
- Example: `src/greenflux/flows/heat_and_vapour.py`,
- `snake_case`. Pure scalar physics functions read as physical operations:
- Module-private helpers are prefixed with a leading underscore:
- Physical quantities carry an explicit unit suffix:
- This is the single most important naming rule: never introduce a bare
- `PascalCase`. Result/state containers describe the physical node:
- `UPPER_SNAKE_CASE` with unit suffix, in `src/greenflux/constants.py`:

## Code Style

- No `[tool.ruff]`, `[tool.black]`, `.ruff.toml`, or `.prettierrc` is committed
- Per the repo hint, ruff F-rules (pyflakes: unused imports `F401`, redefinition
- Long single-line statements are acceptable when readable (e.g. argparse
- Type hints are expected on public functions and dataclass fields.
- Every physics/dataclass module starts with `from __future__ import annotations`
- Functions declare return types, including `-> None` for validators and

## Dataclasses (core pattern)

- Use `@dataclass(frozen=True)` for results, parameters, and immutable states
- Fields carry unit-suffixed names and explicit types; defaults for optional
- Immutable updates use `dataclasses.replace(...)`, not mutation. See
- Each dataclass has a one-line docstring naming the physical node it represents.

## Function Design

- Use a leading `*,` so every physical argument must be passed by keyword. This
- Step functions return rich frozen-dataclass results exposing every flux, not
- Coupled wrappers in `src/greenflux/flows/heat_and_vapour.py` return
- Module docstrings explain the physical role and Modelica provenance (ports of
- Function docstrings state sign conventions and units explicitly, e.g.
- Inline comments justify physics/numerics choices (quasi-steady canopy,

## Error Handling

- Validate physical preconditions at the top of a function with these helpers;
- Examples raise `ValueError` for empty/invalid selections (e.g. "no

## Clipping / Conservation Policy (state integration)

- The same pattern applies to CO2: `unclipped_next_co2` → `next_co2 = max(0.0, ...)`
- Convention: compute the unclipped tendency, clip to the physical bound, then

## Imports

- Absolute imports rooted at `greenflux.` throughout; no relative imports in the
- Aliasing on import is used to namespace ported helpers, e.g.
- The internal import graph must stay acyclic — enforced by

## Examples / Diagnostic Scripts

- `main() -> int` returns a process exit code; entry guard uses
- `Path`-typed args with sensible defaults (`data/raw`, `outputs/...`).
- Outputs are written as JSON (`json.dumps(..., indent=2, sort_keys=True)`) plus
- Module helpers are underscore-prefixed (`_run_window`, `_metric`, `_summary`).

## Module Design

- One physical concern per module; assembly happens in `systems/` (e.g.
- Public API surface is the dataclasses + step/flux functions; helpers stay
- Respect existing package boundaries when adding code (`equations` for pure
- New heat/vapour/CO2 exchanges must document sign (source / sink / outward

## Architecture

## System Overview

```text

```

## Component Responsibilities

| Component | Responsibility | File |
|-----------|----------------|------|
| GreenhouseUnit | Explicit per-step assembly of climate + crop + equipment; returns full flux record | `src/greenflux/systems/greenhouse_unit.py` |
| Greenhouse unit ODE | Pack/unpack state vectors and compute derivatives for SciPy IVP | `src/greenflux/systems/greenhouse_unit_ode.py` |
| Greenhouse_1 | Traceable port of Modelica `Greenhouses.Examples.Greenhouse_1` | `src/greenflux/systems/greenhouse_1.py` |
| Fixed-step simulator | Deterministic explicit Euler driver over any `step`-shaped model | `src/greenflux/simulators/core.py` |
| SciPy IVP simulator | Adaptive integration wrapper around `scipy.integrate.solve_ivp` | `src/greenflux/simulators/scipy.py` |
| Equipment | Ventilation, CO2, humidity, envelope, heating, lighting, screens, irrigation | `src/greenflux/equipment/` |
| Flows | Coupled heat/vapour/mass transfer composing scalar equations | `src/greenflux/flows/` |
| Equations | Scalar physics primitives (psychrometrics, fluid flow/heat) | `src/greenflux/equations/` |
| Crop | Staged tomato growth, photosynthesis, partitioning, fruit development | `src/greenflux/crop/` |
| Projects | Declarative JSON model definitions, build, run, persist | `src/greenflux/projects/` |
| Analysis | GreenLight validation, multiperiod calibration, balance decomposition | `src/greenflux/analysis/` |
| IO | CSV / xarray / calibration-data readers and writers | `src/greenflux/io/` |

## Pattern Overview

- Immutable `frozen=True` dataclasses for Parameters / State / Inputs / Fluxes / StepResult at every layer.
- The model assembly (`GreenhouseUnit.step`) is intentionally explicit: every flux is a named field on `GreenhouseUnitFluxes`, so equation-level parity work can swap a single term without changing the public shape.
- Two interchangeable integration paths share the same physics: explicit fixed-step Euler (`simulate_fixed_step`) and SciPy adaptive IVP (`simulate_greenhouse_unit_ivp`).
- Declarative projects (`project.json`) are compiled into executable units by `projects/builder.py`.

## Layers

- Purpose: Scalar physics primitives ported one-to-one from `Greenhouses.Functions`.
- Contains: `psychrometrics.py`, `fluid_flow.py`, `fluid_heat_transfer.py`, `functions.py`.
- Depends on: stdlib `math`, `constants.py`.
- Used by: flows, equipment, systems.
- Purpose: Coupled transfer wrappers that compose scalar equations into vector results.
- Location: `heat_and_vapour.py`, `mass_transfer.py`, `canopy_transpiration.py`, `ventilation.py`, `heat_transfer.py`.
- Used by: `systems/greenhouse_unit.py` and `greenhouse_unit_ode.py`.
- Purpose: Actuator and passive-element models (ventilation, CO2, humidity, envelope, heating, lighting, screens, irrigation, sizing, heat pumps).
- Pattern: each element is a frozen-dataclass with an `output(...)` or `step(...)` method returning a result dataclass.
- Purpose: Assembly point binding components, equipment, flows, and crop into a single steppable model.
- Used by: simulators, projects, analysis.
- Purpose: Declarative model definitions and lifecycle. `schema.py` (validated dataclasses + JSON mapping), `builder.py` (build units + run helpers), `runs.py` (run-to-disk orchestration), `store.py` (load/save `project.json`), `paths.py` (result directory layout).
- Purpose: Validation, calibration, diagnostics on top of the simulators.
- Used by: examples and CLI-adjacent workflows.

## Data Flow

### Primary Project Run Path (CLI `project-run`)

### GreenLight Open-Loop Validation Path

### Fixed-step vs IVP

- Fixed-step: `GreenhouseUnit.step` advances state with explicit Euler internally and clips non-negative states/supersaturation each step (`greenhouse_unit.py:475-497`).
- IVP: `greenhouse_unit_ode.py` packs state into a flat vector (`pack_greenhouse_unit_state`), exposes `greenhouse_unit_state_derivatives`, and lets `scipy.integrate.solve_ivp` choose steps; clipping is applied on unpack.
- All state is explicit and immutable. Each step returns a new `GreenhouseUnitState`; integrators thread the new state forward. No module-level mutable state in the physics path.

## Key Abstractions

- Purpose: Uniform shape across every layer. A model exposes `step(state, inputs, *, dt_s, time_s)` returning a result with a `.state` attribute.
- Examples: `GreenhouseUnitParameters`, `GreenhouseUnitState`, `GreenhouseUnitInputs`, `GreenhouseUnitFluxes`, `GreenhouseUnitStep` (`src/greenflux/systems/greenhouse_unit.py:108-244`).
- Pattern: frozen dataclasses, `kw_only=True` for parameter/input bags.
- Purpose: Structural typing contract for any steppable model accepted by `simulate_fixed_step`.
- Location: `src/greenflux/simulators/core.py:17`.
- Purpose: Every physical term that contributes to a state tendency is surfaced as a named field on `GreenhouseUnitFluxes`, enabling balance decomposition and per-term calibration without changing the model shape.
- Purpose: Bridge between the dataclass world and the flat float vector required by SciPy.
- Location: `pack_greenhouse_unit_state` / `unpack_greenhouse_unit_state` (`src/greenflux/systems/greenhouse_unit_ode.py:264-334`).

## Entry Points

- Location: `src/greenflux/cli.py` (registered at `pyproject.toml [project.scripts]`).
- Subcommands: `run` (scenario file → `run_tomato_scenario`), `project-run` (project case → `run_project_greenhouse_unit_case`).
- Location: `src/greenflux/projects/runs.py`.
- Triggers: CLI `project-run` and programmatic callers.
- Responsibilities: load project, build unit, integrate, write results.
- Location: `src/greenflux/analysis/greenlight_validation.py:447`.
- Triggers: validation examples (`examples/validate_greenlight_*.py`).
- Location: `src/greenflux/systems/greenhouse_unit.py:266`.
- Triggers: every fixed-step iteration; the canonical physics assembly entry.
- Location: `simulate_greenhouse_1_full` in `src/greenflux/systems/greenhouse_1.py` (driven by `examples/greenhouse_1_full.py`).

## Architectural Constraints

- **Threading:** Single-threaded; no async or worker pools in the physics path. SciPy IVP is synchronous.
- **Global state:** None in the physics core. Constants and unit conversions live in `constants.py` as module-level functions/values.
- **Circular imports:** Avoided by strict layering (equations → flows → equipment/components → systems → projects/analysis). `systems` must not import from `projects` or `analysis`.
- **State immutability:** All Parameters/State/Inputs/Fluxes are `frozen=True`; never mutate in place.
- **Crop coupling in IVP:** Climate-only IVP treats the crop as a slowly-varying external state; full-state IVP packs crop states explicitly (`greenhouse_unit_ode.py` docstrings).

## Anti-Patterns

### Mutating a State dataclass in place

### Adding a tendency term without surfacing a flux

### Diverging fixed-step and IVP physics

## Error Handling

- Argument guards: `dt_s <= 0`, `crop_water_stress` outside `[0,1]` raise `ValueError` (`greenhouse_unit.py:274-277`).
- Non-negative clipping: vapour pressure, CO2, and crop pools are floored at 0; clipping magnitudes are recorded as diagnostics (`greenhouse_unit.py:483-497`).
- Supersaturation clipping: excess vapour above saturation is condensed out and reported as a flux.
- Project schema: `validate()` methods on schema dataclasses raise on malformed definitions before a run starts.

## Cross-Cutting Concerns


<!-- BEGIN BEADS INTEGRATION v:1 profile:minimal hash:6cd5cc61 -->
## Beads Issue Tracker

This project uses **bd (beads)** for issue tracking. Run `bd prime` to see full workflow context and commands.

### Quick Reference

```bash
bd ready              # Find available work
bd show <id>          # View issue details
bd update <id> --claim  # Claim work
bd close <id>         # Complete work
```

### Rules

- Use `bd` for ALL task tracking — do NOT use TodoWrite, TaskCreate, or markdown TODO lists
- Run `bd prime` for detailed command reference and session close protocol
- Use `bd remember` for persistent knowledge — do NOT use MEMORY.md files

**Architecture in one line:** issues live in a local Dolt DB; sync uses `refs/dolt/data` on your git remote; `.beads/issues.jsonl` is a passive export. See https://github.com/gastownhall/beads/blob/main/docs/SYNC_CONCEPTS.md for details and anti-patterns.

## Agent Context Profiles

The managed Beads block is task-tracking guidance, not permission to override repository, user, or orchestrator instructions.

- **Conservative (default)**: Use `bd` for task tracking. Do not run git commits, git pushes, or Dolt remote sync unless explicitly asked. At handoff, report changed files, validation, and suggested next commands.
- **Minimal**: Keep tool instruction files as pointers to `bd prime`; use the same conservative git policy unless active instructions say otherwise.
- **Team-maintainer**: Only when the repository explicitly opts in, agents may close beads, run quality gates, commit, and push as part of session close. A current "do not commit" or "do not push" instruction still wins.

## Session Completion

This protocol applies when ending a Beads implementation workflow. It is subordinate to explicit user, repository, and orchestrator instructions.

1. **File issues for remaining work** - Create beads for anything that needs follow-up
2. **Run quality gates** (if code changed) - Tests, linters, builds
3. **Update issue status** - Close finished work, update in-progress items
4. **Handle git/sync by active profile**:
   ```bash
   # Conservative/minimal/default: report status and proposed commands; wait for approval.
   git status

   # Team-maintainer opt-in only, unless current instructions forbid it:
   git pull --rebase
   git push
   git status
   ```
5. **Hand off** - Summarize changes, validation, issue status, and any blocked sync/commit/push step

**Critical rules:**
- Explicit user or orchestrator instructions override this Beads block.
- Do not commit or push without clear authority from the active profile or the current user request.
- If a required sync or push is blocked, stop and report the exact command and error.
<!-- END BEADS INTEGRATION -->
