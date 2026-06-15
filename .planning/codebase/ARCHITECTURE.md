<!-- refreshed: 2026-06-15 -->
# Architecture

**Analysis Date:** 2026-06-15

## System Overview

```text
┌─────────────────────────────────────────────────────────────────────┐
│  Entry points                                                        │
├──────────────────┬────────────────────────┬────────────────────────┤
│  CLI `greenflux` │  Examples / scenarios   │  Analysis / validation │
│  `cli.py`        │  `examples/`, `scenarios/` │ `analysis/`         │
└────────┬─────────┴───────────┬────────────┴───────────┬────────────┘
         │                     │                        │
         ▼                     ▼                        ▼
┌─────────────────────────────────────────────────────────────────────┐
│  Projects layer (declarative model definitions → executable units)  │
│  `projects/schema.py` · `projects/builder.py` · `projects/runs.py`  │
│  `projects/store.py` · `projects/paths.py`                          │
└───────────────────────────────┬────────────────────────────────────┘
                                 │ builds
                                 ▼
┌─────────────────────────────────────────────────────────────────────┐
│  Systems (physical model assembly)                                  │
│  `systems/greenhouse_unit.py`  — flux-returning explicit `step`     │
│  `systems/greenhouse_unit_ode.py` — pack/unpack + derivative vector │
│  `systems/greenhouse_1.py`     — traceable Modelica Greenhouse_1    │
└───┬──────────────┬───────────────┬───────────────┬─────────────────┘
    │              │               │               │
    ▼              ▼               ▼               ▼
┌────────┐  ┌────────────┐  ┌────────────┐  ┌────────────────────┐
│ crop/  │  │ equipment/ │  │ flows/     │  │ components/ solar  │
│ (model)│  │ vent,co2,  │  │ heat,vapour│  │ air, screen        │
│        │  │ humidity,  │  │ mass,vent  │  │                    │
│        │  │ envelope   │  │ transpir.  │  │                    │
└────────┘  └─────┬──────┘  └─────┬──────┘  └─────────┬──────────┘
                  │               │                   │
                  └───────────────┴───────────────────┘
                                  ▼
            ┌──────────────────────────────────────────┐
            │  equations/ (scalar physics primitives)  │
            │  psychrometrics, fluid_flow, heat, funcs │
            └──────────────────────────────────────────┘
                                  │
                                  ▼
            ┌──────────────────────────────────────────┐
            │  Integration drivers                     │
            │  `simulators/core.py` (fixed-step Euler) │
            │  `simulators/scipy.py` (SciPy solve_ivp) │
            └──────────────────────────────────────────┘
                                  │
                                  ▼
            ┌──────────────────────────────────────────┐
            │  IO / outputs                            │
            │  `io/` (csv, xarray), `projects/runs.py` │
            │  → `projects/<id>/results/<run>/`        │
            └──────────────────────────────────────────┘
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

**Overall:** Layered, dataclass-driven physical simulation. Modelica equations are ported as pure scalar functions, composed into flow wrappers, assembled into a flux-returning `step` model, and driven by interchangeable integrators.

**Key Characteristics:**
- Immutable `frozen=True` dataclasses for Parameters / State / Inputs / Fluxes / StepResult at every layer.
- The model assembly (`GreenhouseUnit.step`) is intentionally explicit: every flux is a named field on `GreenhouseUnitFluxes`, so equation-level parity work can swap a single term without changing the public shape.
- Two interchangeable integration paths share the same physics: explicit fixed-step Euler (`simulate_fixed_step`) and SciPy adaptive IVP (`simulate_greenhouse_unit_ivp`).
- Declarative projects (`project.json`) are compiled into executable units by `projects/builder.py`.

## Layers

**Equations (`src/greenflux/equations/`):**
- Purpose: Scalar physics primitives ported one-to-one from `Greenhouses.Functions`.
- Contains: `psychrometrics.py`, `fluid_flow.py`, `fluid_heat_transfer.py`, `functions.py`.
- Depends on: stdlib `math`, `constants.py`.
- Used by: flows, equipment, systems.

**Flows (`src/greenflux/flows/`):**
- Purpose: Coupled transfer wrappers that compose scalar equations into vector results.
- Location: `heat_and_vapour.py`, `mass_transfer.py`, `canopy_transpiration.py`, `ventilation.py`, `heat_transfer.py`.
- Used by: `systems/greenhouse_unit.py` and `greenhouse_unit_ode.py`.

**Equipment (`src/greenflux/equipment/`):**
- Purpose: Actuator and passive-element models (ventilation, CO2, humidity, envelope, heating, lighting, screens, irrigation, sizing, heat pumps).
- Pattern: each element is a frozen-dataclass with an `output(...)` or `step(...)` method returning a result dataclass.

**Systems (`src/greenflux/systems/`):**
- Purpose: Assembly point binding components, equipment, flows, and crop into a single steppable model.
- Used by: simulators, projects, analysis.

**Projects (`src/greenflux/projects/`):**
- Purpose: Declarative model definitions and lifecycle. `schema.py` (validated dataclasses + JSON mapping), `builder.py` (build units + run helpers), `runs.py` (run-to-disk orchestration), `store.py` (load/save `project.json`), `paths.py` (result directory layout).

**Analysis (`src/greenflux/analysis/`):**
- Purpose: Validation, calibration, diagnostics on top of the simulators.
- Used by: examples and CLI-adjacent workflows.

## Data Flow

### Primary Project Run Path (CLI `project-run`)

1. CLI parses args and constructs `GreenhouseUnitWeatherControls` (`src/greenflux/cli.py:77`).
2. `run_project_greenhouse_unit_case(...)` loads the project (`src/greenflux/projects/runs.py`, via `projects/store.py`).
3. `projects/builder.py` builds a `GreenhouseUnit` from `GreenhouseUnitParameters` and resolves the control/weather dataset.
4. Integration runs via either `simulate_fixed_step` (solver=`fixed`) or `simulate_greenhouse_unit_ivp` (solver=`ivp`).
5. Each step calls `GreenhouseUnit.step(state, inputs, dt_s, time_s)` returning `GreenhouseUnitStep(state, fluxes, air)` (`src/greenflux/systems/greenhouse_unit.py:266`).
6. `runs.py` writes timeseries CSV, summary JSON, resource statistics, and optional figures under `projects/<id>/results/<run_id>/`.

### GreenLight Open-Loop Validation Path

1. `simulate_greenlight_open_loop(...)` (`src/greenflux/analysis/greenlight_validation.py:447`) builds a unit from a GreenLight-derived project definition.
2. Drives the unit with measured weather/control records replayed as the input schedule.
3. Compares simulated climate against the LED/HPS Bleiswijk dataset, producing regression metrics.

### Fixed-step vs IVP

- Fixed-step: `GreenhouseUnit.step` advances state with explicit Euler internally and clips non-negative states/supersaturation each step (`greenhouse_unit.py:475-497`).
- IVP: `greenhouse_unit_ode.py` packs state into a flat vector (`pack_greenhouse_unit_state`), exposes `greenhouse_unit_state_derivatives`, and lets `scipy.integrate.solve_ivp` choose steps; clipping is applied on unpack.

**State Management:**
- All state is explicit and immutable. Each step returns a new `GreenhouseUnitState`; integrators thread the new state forward. No module-level mutable state in the physics path.

## Key Abstractions

**Parameters / State / Inputs / Fluxes / StepResult quintet:**
- Purpose: Uniform shape across every layer. A model exposes `step(state, inputs, *, dt_s, time_s)` returning a result with a `.state` attribute.
- Examples: `GreenhouseUnitParameters`, `GreenhouseUnitState`, `GreenhouseUnitInputs`, `GreenhouseUnitFluxes`, `GreenhouseUnitStep` (`src/greenflux/systems/greenhouse_unit.py:108-244`).
- Pattern: frozen dataclasses, `kw_only=True` for parameter/input bags.

**ModelProtocol:**
- Purpose: Structural typing contract for any steppable model accepted by `simulate_fixed_step`.
- Location: `src/greenflux/simulators/core.py:17`.

**Flux-returning step design:**
- Purpose: Every physical term that contributes to a state tendency is surfaced as a named field on `GreenhouseUnitFluxes`, enabling balance decomposition and per-term calibration without changing the model shape.

**State vector pack/unpack:**
- Purpose: Bridge between the dataclass world and the flat float vector required by SciPy.
- Location: `pack_greenhouse_unit_state` / `unpack_greenhouse_unit_state` (`src/greenflux/systems/greenhouse_unit_ode.py:264-334`).

## Entry Points

**CLI `greenflux`:**
- Location: `src/greenflux/cli.py` (registered at `pyproject.toml [project.scripts]`).
- Subcommands: `run` (scenario file → `run_tomato_scenario`), `project-run` (project case → `run_project_greenhouse_unit_case`).

**`run_project_greenhouse_unit_case`:**
- Location: `src/greenflux/projects/runs.py`.
- Triggers: CLI `project-run` and programmatic callers.
- Responsibilities: load project, build unit, integrate, write results.

**`simulate_greenlight_open_loop`:**
- Location: `src/greenflux/analysis/greenlight_validation.py:447`.
- Triggers: validation examples (`examples/validate_greenlight_*.py`).

**`GreenhouseUnit.step`:**
- Location: `src/greenflux/systems/greenhouse_unit.py:266`.
- Triggers: every fixed-step iteration; the canonical physics assembly entry.

**Greenhouse_1 full simulation:**
- Location: `simulate_greenhouse_1_full` in `src/greenflux/systems/greenhouse_1.py` (driven by `examples/greenhouse_1_full.py`).

## Architectural Constraints

- **Threading:** Single-threaded; no async or worker pools in the physics path. SciPy IVP is synchronous.
- **Global state:** None in the physics core. Constants and unit conversions live in `constants.py` as module-level functions/values.
- **Circular imports:** Avoided by strict layering (equations → flows → equipment/components → systems → projects/analysis). `systems` must not import from `projects` or `analysis`.
- **State immutability:** All Parameters/State/Inputs/Fluxes are `frozen=True`; never mutate in place.
- **Crop coupling in IVP:** Climate-only IVP treats the crop as a slowly-varying external state; full-state IVP packs crop states explicitly (`greenhouse_unit_ode.py` docstrings).

## Anti-Patterns

### Mutating a State dataclass in place

**What happens:** Attempting to assign to a field on a returned `GreenhouseUnitState`.
**Why it's wrong:** States are `frozen=True`; this raises and breaks the immutable-threading contract integrators rely on.
**Do this instead:** Build a new state via the constructor or `dataclasses.replace`, as `GreenhouseUnit.step` does at `greenhouse_unit.py:574`.

### Adding a tendency term without surfacing a flux

**What happens:** A new heat/vapour/CO2 contribution is folded into `sensible_w` / `vapour_net_kg_s` but not exposed on `GreenhouseUnitFluxes`.
**Why it's wrong:** Breaks balance decomposition (`analysis/balance_decomposition.py`) and per-term calibration, which read named flux fields.
**Do this instead:** Add a named field to `GreenhouseUnitFluxes` and populate it, mirroring the existing terms (`greenhouse_unit.py:181-237`).

### Diverging fixed-step and IVP physics

**What happens:** A physics change is made in `greenhouse_unit.py:step` but not mirrored in `greenhouse_unit_ode.py` derivatives (or vice versa).
**Why it's wrong:** The two solver paths must compute identical fluxes; divergence silently changes results by solver choice.
**Do this instead:** Update both the `step` assembly and `_greenhouse_unit_derivative_context` together.

## Error Handling

**Strategy:** Fail-fast validation with `ValueError` at boundaries; physical clipping for non-negativity rather than exceptions inside the loop.

**Patterns:**
- Argument guards: `dt_s <= 0`, `crop_water_stress` outside `[0,1]` raise `ValueError` (`greenhouse_unit.py:274-277`).
- Non-negative clipping: vapour pressure, CO2, and crop pools are floored at 0; clipping magnitudes are recorded as diagnostics (`greenhouse_unit.py:483-497`).
- Supersaturation clipping: excess vapour above saturation is condensed out and reported as a flux.
- Project schema: `validate()` methods on schema dataclasses raise on malformed definitions before a run starts.

## Cross-Cutting Concerns

**Logging:** Minimal; CLI prints summary lines to stdout. No logging framework in the physics core.
**Validation:** Schema `validate()` methods (`projects/schema.py`) and inline argument guards.
**Diagnostics:** Clipping magnitudes and per-term fluxes carried on result objects and `SimulationResult.diagnostics`.
**Units:** Centralized conversions in `constants.py` (e.g. `co2_mg_m3_to_ppm`, `kelvin_to_celsius`); field names carry explicit unit suffixes.

---

*Architecture analysis: 2026-06-15*
