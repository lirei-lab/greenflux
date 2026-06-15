# Coding Conventions

**Analysis Date:** 2026-06-15

GreenFlux is a modular physical greenhouse simulator. The code is written to be
"physically traceable": every flux is explicit, every state-balance is
auditable, and clipping is recorded rather than silently applied. The
conventions below are extracted from the actual source under
`src/greenflux/**`, `examples/**` and `tests/**`.

## Naming Patterns

**Files / modules:**
- `snake_case.py`, organized by physical domain package (`equations`, `flows`,
  `equipment`, `crop`, `systems`, `projects`, `analysis`, `weather`,
  `simulators`, `controls`, `io`). See package boundaries in `CONTRIBUTING.md`.
- Example: `src/greenflux/flows/heat_and_vapour.py`,
  `src/greenflux/systems/greenhouse_unit.py`.

**Functions:**
- `snake_case`. Pure scalar physics functions read as physical operations:
  `air_through_screen_air_exchange_rate(...)`,
  `solve_canopy_equilibrium(...)`, `ventilation_heat_and_vapour(...)`.
- Module-private helpers are prefixed with a leading underscore:
  `_require_positive`, `_dry_air_density_kg_m3`, `_infer_greenlight_installation`
  (`src/greenflux/flows/heat_and_vapour.py`,
  `examples/diagnose_project_clipping_stress.py`).

**Variables and parameters — units are part of the name (load-bearing):**
- Physical quantities carry an explicit unit suffix:
  `floor_area_m2`, `air_temperature_k`, `vapour_pressure_air_pa`,
  `canopy_radiation_w_m2`, `co2_mg_m3`, `heat_exchange_w_m2_k`,
  `dt_s`, `vapour_mass_flow_kg_s`, `co2_injection_mg_m2_s`.
- This is the single most important naming rule: never introduce a bare
  `temperature` or `flow` — encode the unit (`_k`, `_c`, `_pa`, `_w_m2`,
  `_kg_s`, `_mg_m3`, `_m3_m2_s`, `_s`).

**Types / dataclasses:**
- `PascalCase`. Result/state containers describe the physical node:
  `CanopyEnergyBalance`, `AirThroughScreenResult`, `VentilationResult`,
  `ConvectionCondensationResult` (`src/greenflux/flows/heat_and_vapour.py`).

**Constants:**
- `UPPER_SNAKE_CASE` with unit suffix, in `src/greenflux/constants.py`:
  `AIR_SPECIFIC_HEAT_J_KG_K`, `DRY_AIR_DENSITY_KG_M3`,
  `UNIVERSAL_GAS_CONSTANT_J_KMOL_K`. Module-local aliases are common
  (`AIR_CP_J_KG_K = AIR_SPECIFIC_HEAT_J_KG_K`).

## Code Style

**Formatting:**
- No `[tool.ruff]`, `[tool.black]`, `.ruff.toml`, or `.prettierrc` is committed
  in the repo. Style is enforced by convention and review (see `CONTRIBUTING.md`
  "Review Criteria"), not by a checked-in config.
- Per the repo hint, ruff F-rules (pyflakes: unused imports `F401`, redefinition
  `F811`, undefined names `F821`) are the linting baseline. Keep imports used and
  names defined; do not rely on auto-formatting to fix logic.
- Long single-line statements are acceptable when readable (e.g. argparse
  `add_argument` lines in examples). Multi-argument calls are split one
  keyword-per-line.

**Type hints:**
- Type hints are expected on public functions and dataclass fields.
- Every physics/dataclass module starts with `from __future__ import annotations`
  so annotations are lazy and PEP 604 unions (`Path | None`, `dict[str, Any]`,
  `str | None`) work on Python 3.10+. `requires-python = ">=3.10"`
  (`pyproject.toml`).
- Functions declare return types, including `-> None` for validators and
  `-> int` for example `main()` entry points.

## Dataclasses (core pattern)

**Frozen dataclasses for all value/result/state containers:**
```python
# src/greenflux/flows/heat_and_vapour.py
@dataclass(frozen=True)
class VentilationResult:
    """Coupled heat and vapour flow caused by natural plus forced ventilation."""
    heat_flow_w: float
    vapour_mass_flow_kg_s: float
    heat_exchange_coefficient_w_m2_k: float
    natural_air_exchange_rate_m3_m2_s: float
    forced_air_exchange_rate_m3_m2_s: float
    total_air_exchange_rate_m3_m2_s: float
    flow_reduction_factor: float = 1.0
    leakage_exchange_rate_m3_m2_s: float = 0.0
```
Rules:
- Use `@dataclass(frozen=True)` for results, parameters, and immutable states
  (`CanopyEnergyBalance`, `AirThroughScreenResult`, `GreenhouseAirParameters`).
- Fields carry unit-suffixed names and explicit types; defaults for optional
  fields go last.
- Immutable updates use `dataclasses.replace(...)`, not mutation. See
  `examples/diagnose_project_clipping_stress.py`
  (`replace(project, simulations=(case,))`) and many tests.
- Each dataclass has a one-line docstring naming the physical node it represents.

## Function Design

**Keyword-only parameters for physics/flux functions:**
```python
# src/greenflux/flows/heat_and_vapour.py
def air_through_screen_air_exchange_rate(
    *,
    screen_closure: float,
    screen_width_m: float,
    flow_coefficient_m3_m2_s_k066: float,
    temperature_a_k: float,
    temperature_b_k: float,
) -> float:
    """Return ``f_AirTop`` from ``HeatAndVapourTransfer.AirThroughScreen``."""
```
- Use a leading `*,` so every physical argument must be passed by keyword. This
  prevents accidental argument transposition (a real risk when many `float`
  parameters share the same type). `solve_canopy_equilibrium` in
  `src/greenflux/systems/greenhouse_unit.py` follows the same pattern.

**Explicit flux-returning step functions:**
- Step functions return rich frozen-dataclass results exposing every flux, not
  just an updated state. From `src/greenflux/systems/greenhouse_unit.py` module
  docstring: "every flux returned by `GreenhouseUnit.step` is visible, so future
  equation-level parity work can replace individual terms without changing the
  public shape of the model."
- Coupled wrappers in `src/greenflux/flows/heat_and_vapour.py` return
  `*Result` objects carrying heat flow, vapour flow, exchange coefficients and
  exchange rates together.

**Docstrings:**
- Module docstrings explain the physical role and Modelica provenance (ports of
  `Greenhouses.Flows.HeatAndVapourTransfer`, etc.).
- Function docstrings state sign conventions and units explicitly, e.g.
  `solve_canopy_equilibrium`: "The returned `canopy_air_heat_w_m2` is the
  sensible heat the canopy delivers to the air (`+` warms the air)".
- Inline comments justify physics/numerics choices (quasi-steady canopy,
  bisection bracket, supersaturation clipping rationale).

## Error Handling

**Guard helpers that raise `ValueError` with a named message:**
```python
# src/greenflux/flows/heat_and_vapour.py
def _require_positive(name: str, value: float) -> None:
    if value <= 0:
        raise ValueError(f"{name} must be positive")

def _require_non_negative(name: str, value: float) -> None:
    if value < 0:
        raise ValueError(f"{name} must be non-negative")

def _require_fraction(name: str, value: float) -> None:
    if not 0.0 <= value <= 1.0:
        raise ValueError(f"{name} must be in [0, 1]")
```
- Validate physical preconditions at the top of a function with these helpers;
  the error message names the offending parameter.
- Examples raise `ValueError` for empty/invalid selections (e.g. "no
  high-humidity windows were selected" in
  `examples/diagnose_project_clipping_stress.py`).

## Clipping / Conservation Policy (state integration)

State updates clip to physical bounds **and record the clipped amount** as a
diagnostic flux rather than discarding it silently. From
`src/greenflux/systems/greenhouse_unit.py` (`GreenhouseUnit.step`):
```python
unclipped_next_vapour_pressure = state.vapour_pressure_pa + dt_s * vapour_pressure_tendency_pa_s
floored_next_vapour_pressure = max(0.0, unclipped_next_vapour_pressure)
saturation_vapour_pressure_pa = saturated_vapour_pressure(kelvin_to_celsius(next_air_temperature_k))
next_vapour_pressure = min(floored_next_vapour_pressure, saturation_vapour_pressure_pa)
vapour_pressure_clipping_pa = max(0.0, -unclipped_next_vapour_pressure)
vapour_pressure_supersaturation_clipping_pa = max(
    0.0, floored_next_vapour_pressure - saturation_vapour_pressure_pa
)
```
- The same pattern applies to CO2: `unclipped_next_co2` → `next_co2 = max(0.0, ...)`
  → `co2_clipping_mg_m3 = max(0.0, -unclipped_next_co2)`.
- Convention: compute the unclipped tendency, clip to the physical bound, then
  expose the difference as a `*_clipping_*` field on the result. These
  diagnostics feed the clipping-stress analysis
  (`src/greenflux/analysis/clipping_stress.py`) and tests
  (`tests/test_clipping_stress.py`). Never clip without surfacing the residual.

## Imports

**Order (observed):**
1. `from __future__ import annotations`
2. Standard library (`argparse`, `json`, `dataclasses`, `pathlib`, `typing`,
   `math`).
3. Internal `greenflux.*` imports, grouped by domain package and often
   multi-line with explicit names.

- Absolute imports rooted at `greenflux.` throughout; no relative imports in the
  examples/flows reviewed.
- Aliasing on import is used to namespace ported helpers, e.g.
  `from greenflux.components.screen import air_through_screen as _screen_air_through_screen`.
- The internal import graph must stay acyclic — enforced by
  `tests/test_architecture.py::test_internal_import_graph_has_no_cycles`.

## Examples / Diagnostic Scripts

Scripts in `examples/` are runnable diagnostics with a standard preamble and
epilogue. Pattern (`examples/diagnose_project_clipping_stress.py`):
```python
"""One-line description of the diagnostic."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
from typing import Any
# ... greenflux imports ...

def _helper(...) -> ...: ...   # underscore-prefixed module helpers

def main() -> int:
    parser = argparse.ArgumentParser(description="...")
    parser.add_argument("project", type=Path, help="...")
    parser.add_argument("--installation", default=None, help="...")
    parser.add_argument("--data-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/..."))
    parser.add_argument("--plots", action="store_true")
    args = parser.parse_args()
    # ... run, write JSON + Markdown report under args.output_dir ...
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
```
Conventions:
- `main() -> int` returns a process exit code; entry guard uses
  `raise SystemExit(main())`.
- `Path`-typed args with sensible defaults (`data/raw`, `outputs/...`).
- Outputs are written as JSON (`json.dumps(..., indent=2, sort_keys=True)`) plus
  a Markdown report; paths are printed (`print(f"json={json_path}")`).
- Module helpers are underscore-prefixed (`_run_window`, `_metric`, `_summary`).

## Module Design

- One physical concern per module; assembly happens in `systems/` (e.g.
  `greenhouse_unit.py` composes equipment, flows, crop and equations).
- Public API surface is the dataclasses + step/flux functions; helpers stay
  module-private with `_` prefix.
- Respect existing package boundaries when adding code (`equations` for pure
  scalars, `flows` for transfer, `equipment` for objects, `crop`, `systems`,
  `projects`, `analysis`) per `CONTRIBUTING.md` "Modeling Standards".
- New heat/vapour/CO2 exchanges must document sign (source / sink / outward
  loss) and units, and ship a state-balance reconstruction test.

---

*Convention analysis: 2026-06-15*
