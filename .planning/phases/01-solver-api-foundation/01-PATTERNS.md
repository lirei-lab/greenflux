# Phase 1: Solver API Foundation - Pattern Map

**Mapped:** 2026-06-15
**Files analyzed:** 3 modified (scipy.py, greenhouse_unit_ode.py, test_greenhouse_unit_ode.py)
**Analogs found:** 3 / 3 (all in-codebase; no RESEARCH.md, CONTEXT.md is canonical)

This phase has NO new physics and creates NO new files. Every change is an
in-place modification to an existing symbol, each with a strong same-file analog.

## File Classification

| Modified File | Symbol | Role | Data Flow | Closest Analog | Match Quality |
|---------------|--------|------|-----------|----------------|---------------|
| `src/greenflux/simulators/scipy.py` | `ScipyIVPOptions.__post_init__` (atol broadening, SOLV-01) | config / validation | request-response (precondition guard) | the adjacent scalar `relative_tolerance`/`absolute_tolerance` checks in the **same** `__post_init__` (scipy.py:32-35) | exact (same function) |
| `src/greenflux/simulators/scipy.py` | `simulate_ivp` (atol length check, SOLV-01 D-03) | config / validation | request-response (precondition guard) | the existing `y0` shape/finiteness guards in the **same** function (scipy.py:131-137) | exact (same function) |
| `src/greenflux/systems/greenhouse_unit_ode.py` | fail-fast node guard (SOLV-02) | system / build-time precondition | request-response (raise-before-integrate) | the `crop_water_stress` precondition guard in `_greenhouse_unit_derivative_context` (greenhouse_unit_ode.py:361-362) | exact (same module, same guard idiom) |
| `tests/test_greenhouse_unit_ode.py` | `NotImplementedError` assertions per node (SC-3) | test | event-driven (assertRaises) | `test_simulate_ivp_rejects_invalid_solver_options` (test_scipy_simulator.py:67-73) + existing ODE-test fixtures (`isolated_unit`, `cropless_state`, test_greenhouse_unit_ode.py:25-43) | exact |

## Planner Questions — Answered

### (a) Does any caller rely on `ScipyIVPOptions` equality/hashing?

**No.** A repo-wide grep for `ScipyIVPOptions` shows it is only ever *constructed*
and *attribute-read* — never compared with `==`, never placed in a `set()`/`dict`
key, never `in`-tested, never `@lru_cache`d.

Complete usage inventory:
- `src/greenflux/simulators/scipy.py:113` — default arg `options: ScipyIVPOptions = ScipyIVPOptions()`
- `src/greenflux/systems/greenhouse_unit_ode.py:656, 691` — default args (construction only)
- `src/greenflux/projects/builder.py:222` — construction; later `.method`/`.relative_tolerance`/`.absolute_tolerance`/`.max_step_s` attribute reads only (builder.py:288-299)
- `tests/test_scipy_simulator.py:22,69,71,73`, `tests/test_greenhouse_unit_ode.py:144,188` — construction only

**Implication for the planner:** broadening `absolute_tolerance: float -> float | NDArray`
on a `frozen=True` dataclass *does* silently break the auto-generated `__eq__`
(numpy `==` returns an array, making `__eq__` ambiguous) and `__hash__` (arrays
are unhashable). **But no caller exercises either**, so the planner does NOT need
to hand-write `__eq__`/`__hash__` this phase. Recommend a one-line code comment at
the field noting the equality/hash caveat so a future caller is warned, rather than
adding dead `__eq__` machinery. (Default-immutability convention from CLAUDE.md is
preserved — `frozen=True` stays; only the *type* widens.)

### (b) Single build-time entry point for the SOLV-02 guard

**Answer: `_greenhouse_unit_derivative_context` (greenhouse_unit_ode.py:354).**

Call-path trace:
- `simulate_greenhouse_unit_ivp` (ode.py:683) → its inner `derivative` → `greenhouse_unit_state_derivatives` (ode.py:579) → `_greenhouse_unit_derivative_context` (ode.py:588)
- `simulate_greenhouse_unit_climate_ivp` (ode.py:648) → its inner `derivative` → `greenhouse_unit_climate_derivatives` (ode.py:337) → `_greenhouse_unit_derivative_context` (ode.py:351)
- `project-run --solver ivp` → `builder.py:228 simulate_greenhouse_unit_ivp` → (same path above)

**Important nuance for D-04 ("fail-fast BEFORE integration"):**
`_greenhouse_unit_derivative_context` is the single *shared* function, but it runs
**inside** the scipy per-step derivative closure — raising there surfaces
mid-integration wrapped by scipy, which D-04 explicitly rejects. The two
`simulate_*_ivp` functions (ode.py:683 and ode.py:648) are the true *build-time*
entry points that run before `solve_ivp`. The clean design satisfying D-04 + D-05
is a small shared helper, e.g. `_reject_unsupported_ivp_nodes(unit.parameters)`,
called at the **top of both** `simulate_greenhouse_unit_ivp` and
`simulate_greenhouse_unit_climate_ivp` (before `pack_*` / `simulate_ivp`). Place the
helper next to the existing private helpers (ode.py:119-187 cluster) so it is
reused by both public entry points without duplicating the message.

**Note on `simulate_greenlight_open_loop`:** it does NOT use the IVP path — it
integrates via `unit.step` fixed-step (greenlight_validation.py:583, integration_substeps).
So the replay path is unaffected by the guard; the *only* caller that newly raises
is `project-run --solver ivp` (matches D-07's accepted consequence). The
CONTEXT/code_context phrasing "shared by both replay and project-run" refers to the
generic IVP derivative builder; in this codebase the guard's live blast radius is
`project-run --solver ivp` only.

## Pattern Assignments

### SOLV-01a: `ScipyIVPOptions.__post_init__` array-safe atol validation

**File:** `src/greenflux/simulators/scipy.py`
**Analog:** the adjacent scalar guards in the same `__post_init__` (scipy.py:29-39).

**Field declaration to broaden** (scipy.py:23):
```python
absolute_tolerance: float = 1e-9        # -> float | NDArray[np.float64]
```
`NDArray` is already imported (scipy.py:10 `from numpy.typing import NDArray`), `numpy as np` already imported (scipy.py:9).

**Existing scalar-check pattern to replace** (scipy.py:32-35):
```python
if self.relative_tolerance <= 0.0:
    raise ValueError("relative_tolerance must be positive")
if self.absolute_tolerance <= 0.0:                  # D-02: breaks on arrays
    raise ValueError("absolute_tolerance must be positive")
```

**Array-safe rewrite shape (D-02)** — normalize then check element-wise, keeping the `ValueError`-at-top convention and scalar back-compat (SC-1). The `relative_tolerance` line stays scalar; only `absolute_tolerance` widens:
```python
atol = np.asarray(self.absolute_tolerance, dtype=float)
if not np.all(np.isfinite(atol)) or np.any(atol <= 0.0):
    raise ValueError("absolute_tolerance values must be positive and finite")
```
Do NOT reassign `self.absolute_tolerance` (frozen dataclass — pass the original
through to `solve_ivp` unchanged at scipy.py:157, which already forwards it natively).

### SOLV-01b: `simulate_ivp` atol length check at the y0 site (D-03)

**File:** `src/greenflux/simulators/scipy.py`
**Analog:** the existing `y0` precondition guards in the same function (scipy.py:131-137).

**Established guard cluster to extend** (scipy.py:131-137):
```python
y0 = np.asarray(tuple(initial_state), dtype=float)
if y0.ndim != 1:
    raise ValueError("initial_state must be one-dimensional")
if y0.size == 0:
    raise ValueError("initial_state must contain at least one value")
if not np.all(np.isfinite(y0)):
    raise ValueError("initial_state values must be finite")
```

**New length check to add immediately after** (D-03 — this is the guard that
catches the 7→9 off-by-one in Phase 2). Only fires when atol is array-shaped:
```python
atol = np.asarray(options.absolute_tolerance, dtype=float)
if atol.ndim == 1 and atol.size != y0.size:
    raise ValueError(
        f"absolute_tolerance vector length {atol.size} must match state size {y0.size}"
    )
```
This is the right home (CONTEXT code_context: "simulate_ivp already builds
`y0 = np.asarray(...)` ... the natural home for the array-length check").

### SOLV-02: fail-fast node guard

**File:** `src/greenflux/systems/greenhouse_unit_ode.py`
**Analog (idiom):** the precondition guard at the top of `_greenhouse_unit_derivative_context` (greenhouse_unit_ode.py:361-362):
```python
if not 0.0 <= inputs.crop_water_stress <= 1.0:
    raise ValueError("crop_water_stress must be in [0, 1]")
```

**Param flags that trip the guard** (greenhouse_unit.py:121,125 — both default `False`):
```python
thermal_mass_node_enabled: bool = False
moisture_buffer_node_enabled: bool = False
```

**Recommended new private helper** (place near ode.py:119-187 helper cluster),
called at the **top of both** `simulate_greenhouse_unit_ivp` (ode.py:683) and
`simulate_greenhouse_unit_climate_ivp` (ode.py:648), satisfying D-04 (before
`pack_*`/`solve_ivp`) and D-05/D-06 (names node(s), points at `--solver fixed`):
```python
def _reject_unsupported_ivp_nodes(parameters: GreenhouseUnitParameters) -> None:
    unsupported = []
    if parameters.thermal_mass_node_enabled:
        unsupported.append("thermal_mass_node_enabled")
    if parameters.moisture_buffer_node_enabled:
        unsupported.append("moisture_buffer_node_enabled")
    if unsupported:
        raise NotImplementedError(
            f"IVP solver does not yet model {', '.join(unsupported)}; "
            "use --solver fixed, or wait for Phase 2 node support"
        )
```
Note: `GreenhouseUnitParameters` is reachable via `unit.parameters` (already used
throughout ode.py as `p = unit.parameters`, e.g. ode.py:197, 363). Decide whether to
import the type for the annotation or annotate the helper with `GreenhouseUnit`.

### SC-3: NotImplementedError tests

**File:** `tests/test_greenhouse_unit_ode.py`
**Analog (assertRaises idiom):** `test_simulate_ivp_rejects_invalid_solver_options` (test_scipy_simulator.py:67-73):
```python
def test_simulate_ivp_rejects_invalid_solver_options(self):
    with self.assertRaises(ValueError):
        ScipyIVPOptions(method="Euler")
```
**Analog (fixtures, same file):** `isolated_unit()` and `cropless_state()` (test_greenhouse_unit_ode.py:36-43, 26-34), and the existing `from dataclasses import replace` import (line 2) for flipping a node flag on `GreenhouseUnitParameters`.

Test shape: build a unit with `thermal_mass_node_enabled=True` (then again
`moisture_buffer_node_enabled=True`), call `simulate_greenhouse_unit_ivp` /
`simulate_greenhouse_unit_climate_ivp`, assert `NotImplementedError`. Assert the
message names the node (D-06 actionability) via `assertRaisesRegex`.

## Shared Patterns

### Precondition guards raise at the top, before work
**Source:** scipy.py:129-137, greenhouse_unit_ode.py:361-362, schema `validate()` methods (CLAUDE.md).
**Apply to:** all three modified symbols. `ValueError` for argument/precondition
violations (atol checks); `NotImplementedError` only for the deliberately-unsupported
node path (SOLV-02, distinct from a malformed-argument error).

### Frozen dataclass immutability preserved
**Source:** scipy.py:19 `@dataclass(frozen=True)`; CLAUDE.md "never mutate in place".
**Apply to:** `ScipyIVPOptions` stays `frozen=True`; validation reads `self.*` and
raises, never reassigns. Array atol flows through `solve_ivp` unmodified (scipy.py:157).

### No silent `max(0.0, ...)` / no silent physics drop
**Source:** CLAUDE.md clipping policy; SOLV-02 exists *because* the missing nodes are
silently dropped today (D-07).
**Apply to:** SOLV-02 guard must raise loudly; do not add a soft warn-and-continue
escape hatch (explicitly rejected, CONTEXT deferred §).

### numpy already imported everywhere needed
**Source:** scipy.py:9-10 (`np`, `NDArray`), greenhouse_unit_ode.py:8 (`np`).
**Apply to:** no new imports required for `np.asarray`/`np.all`/`np.any`/`NDArray`.

## No Analog Found

None. All four changes have exact same-codebase analogs (three in the same file/function as the change itself).

## Metadata

**Analog search scope:** `src/greenflux/simulators/`, `src/greenflux/systems/`, `src/greenflux/projects/`, `src/greenflux/analysis/`, `tests/`
**Files scanned:** scipy.py, greenhouse_unit_ode.py, greenhouse_unit.py (params), builder.py, greenlight_validation.py, test_greenhouse_unit_ode.py, test_scipy_simulator.py
**Pattern extraction date:** 2026-06-15
