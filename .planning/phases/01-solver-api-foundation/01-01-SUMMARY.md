---
phase: 01-solver-api-foundation
plan: 01
subsystem: simulators
tags: [solver, ivp, scipy, atol, validation]
requires: []
provides:
  - "ScipyIVPOptions.absolute_tolerance accepts float | NDArray[np.float64]"
  - "simulate_ivp raises ValueError on array-atol length != y0.size"
affects:
  - src/greenflux/simulators/scipy.py
tech_stack:
  added: []
  patterns:
    - "Array-safe precondition validation via np.asarray + np.all/np.any"
    - "y0-site domain-level length guard (catches Phase 2 7->9 off-by-one)"
key_files:
  created: []
  modified:
    - src/greenflux/simulators/scipy.py
    - tests/test_scipy_simulator.py
decisions:
  - "D-01: widened absolute_tolerance in place (no second field)"
  - "D-02: element-wise positivity/finiteness check in __post_init__ (array-safe)"
  - "D-03: array length check at simulate_ivp y0 site, guarded by atol.ndim == 1"
  - "Left __eq__/__hash__ auto-generated (no caller compares/hashes ScipyIVPOptions); added warning comment"
metrics:
  duration_min: 2
  completed: 2026-06-16
  tasks: 2
  files: 2
requirements: [SOLV-01]
---

# Phase 1 Plan 01: Per-state atol API foundation Summary

Widened `ScipyIVPOptions.absolute_tolerance` from `float` to `float | NDArray[np.float64]` with array-safe element validation and a y0-site length guard, so the adaptive IVP path forwards a per-state tolerance vector to `solve_ivp` unchanged while scalar callers behave identically (SOLV-01).

## What Was Built

- **Task 1 (commit `6b9673a`):** Broadened the `absolute_tolerance` field type and made `__post_init__` array-safe. The scalar `self.absolute_tolerance <= 0.0` check (which throws on numpy arrays) was replaced with `np.asarray(self.absolute_tolerance, dtype=float)` followed by `np.all(np.isfinite(...))` / `np.any(... <= 0.0)`. The `relative_tolerance` check stays scalar. The frozen field is never reassigned, so the original value passes through to `solve_ivp` unchanged.
- **Task 2 (commit `37b6574`):** Added a length check in `simulate_ivp` immediately after the `y0` finiteness guard: when `atol.ndim == 1 and atol.size != y0.size` it raises a `ValueError` naming both sizes. Guarded by `atol.ndim == 1` so scalar callers are untouched; the `solve_kwargs["atol"]` forwarding is unchanged. Added four tests: scalar back-compat construction, non-positive/non-finite array element rejection, per-state vector passthrough integration, and length-mismatch rejection.

## Decisions Made

- Field widening is in place; no parallel second field (D-01).
- Element-wise validation lives in `__post_init__` (cannot know state count); length validation lives at the `simulate_ivp` call site where `y0.size` is known (D-02/D-03). This length guard is the intended catch for the Phase 2 7->9 state off-by-one.
- Per PATTERNS.md answer (a), no caller compares or hashes `ScipyIVPOptions`, so `__eq__`/`__hash__` were left auto-generated; a one-line comment at the field warns future callers that the NDArray type breaks default equality/hashing.

## Deviations from Plan

### Scope clarification (not a code change)

**1. Full-suite SC-3 gate scoped around two pre-existing collection errors**
- **Found during:** Task 2 verification.
- **Issue:** `uv run pytest tests/` fails at collection on `tests/test_download_calibration_data_script.py` and `tests/test_greenlight_project_export.py` because they import top-level `scripts`/`examples` packages and `pyproject.toml` has no `[tool.pytest.ini_options] pythonpath`. These errors pre-exist and are unrelated to this plan.
- **Action:** Treated `uv run pytest tests/test_scipy_simulator.py -q` (11 passed) as the authoritative gate. The full-suite regression was run as `uv run pytest tests/ -q --continue-on-collection-errors`: **423 passed, 1 skipped, 2 errors** — the 2 errors being only the two known unrelated collection failures. No other failures/errors. Did NOT edit `pyproject.toml` or the two unrelated modules (out of scope per orchestrator instructions).

No other deviations. Tasks 1 and 2 executed as written.

## Known Stubs

None.

## Verification

- `uv run pytest tests/test_scipy_simulator.py -q` -> 11 passed (authoritative gate).
- `uv run pytest tests/ -q --continue-on-collection-errors` -> 423 passed, 1 skipped, 2 errors (only the two known pre-existing collection errors).
- Scalar back-compat: `ScipyIVPOptions(absolute_tolerance=1e-9)` constructs and integrates identically.
- Array passthrough: length-matched array atol reaches `solve_ivp` unchanged (test integrates a 2-state decay successfully).
- Length guard: mismatched array atol raises a clear `ValueError`.
- `grep -n "np.asarray(self.absolute_tolerance" scipy.py` -> line 38.
- `grep -n "self.absolute_tolerance =" scipy.py` -> none (frozen, no reassignment).
- `grep -n "atol.size != y0.size" scipy.py` -> line 144 (inside simulate_ivp).
- `grep -n '"atol": options.absolute_tolerance' scipy.py` -> line 167 (forwarding unchanged).

## Self-Check: PASSED

- FOUND: src/greenflux/simulators/scipy.py
- FOUND: tests/test_scipy_simulator.py
- FOUND: .planning/phases/01-solver-api-foundation/01-01-SUMMARY.md
- FOUND commit: 6b9673a
- FOUND commit: 37b6574
