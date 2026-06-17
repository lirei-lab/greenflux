---
phase: 01-solver-api-foundation
reviewed: 2026-06-16T19:59:57Z
depth: standard
files_reviewed: 4
files_reviewed_list:
  - src/greenflux/simulators/scipy.py
  - src/greenflux/systems/greenhouse_unit_ode.py
  - tests/test_scipy_simulator.py
  - tests/test_greenhouse_unit_ode.py
findings:
  critical: 0
  warning: 3
  info: 2
  total: 5
status: issues_found
---

# Phase 1: Code Review Report

**Reviewed:** 2026-06-16T19:59:57Z
**Depth:** standard
**Files Reviewed:** 4
**Status:** issues_found

## Summary

Reviewed the Phase-1 "Solver API Foundation" changes against `6b9673a^`:

- **SOLV-01** (`scipy.py`): widened `ScipyIVPOptions.absolute_tolerance` to `float | NDArray[np.float64]`, made `__post_init__` validate element-wise, and added a per-state atol length check in `simulate_ivp` against `y0.size`.
- **SOLV-02** (`greenhouse_unit_ode.py`): added `_reject_unsupported_ivp_nodes`, raising `NotImplementedError` for the thermal-mass and moisture-buffer nodes, wired into both IVP entry points.

The core intent is sound and well-tested. The node guard (SOLV-02) is correct, covers both flags, emits an actionable message, and has thorough tests including the negative path. The atol widening is functionally correct for scalar and 1-D vector inputs and is back-compat verified.

However, the atol validation has gaps in its rejection logic that allow physically meaningless tolerance configurations to pass `__post_init__` silently, and there is duplicated/divergent validation between the dataclass and `simulate_ivp`. None rise to BLOCKER — they cannot corrupt a valid run — but they undermine the "fail loud, fail early" precondition-guard convention this codebase relies on (the same convention SOLV-02 was written to honor). No security concerns: no injection surface, no secrets, no unsafe deserialization; numpy/scipy are the only external surfaces and inputs are numeric.

## Warnings

### WR-01: Multi-dimensional `absolute_tolerance` arrays bypass both validation layers

**File:** `src/greenflux/simulators/scipy.py:38-40, 143-147`
**Issue:** `__post_init__` coerces with `np.asarray(self.absolute_tolerance, dtype=float)` and checks only finiteness and positivity element-wise — it never constrains dimensionality. A caller passing a 2-D array (e.g. `np.array([[1e-9, 1e-9]])`) passes `__post_init__` cleanly. In `simulate_ivp`, the length guard is gated on `if atol.ndim == 1`, so a 2-D atol skips that check too and is forwarded raw to `solve_ivp`, where it produces an opaque scipy-internal failure (or silently broadcasts incorrectly) instead of the loud, actionable `ValueError` the codebase convention prescribes for malformed preconditions. scipy's `atol` contract is scalar or 1-D only.
**Fix:** Reject non-scalar, non-1-D atol at the dataclass boundary so the error is raised at construction:
```python
atol = np.asarray(self.absolute_tolerance, dtype=float)
if atol.ndim > 1:
    raise ValueError("absolute_tolerance must be a scalar or one-dimensional array")
if not np.all(np.isfinite(atol)) or np.any(atol <= 0.0):
    raise ValueError("absolute_tolerance values must be positive and finite")
```

### WR-02: Empty `absolute_tolerance` array passes `__post_init__` vacuously

**File:** `src/greenflux/simulators/scipy.py:38-40`
**Issue:** For an empty array (`np.array([])`), `np.all(np.isfinite(atol))` is `True` and `np.any(atol <= 0.0)` is `False` (both vacuous over zero elements), so `ScipyIVPOptions(absolute_tolerance=np.array([]))` constructs successfully — a tolerance vector with no entries is physically meaningless. It is only caught later in `simulate_ivp` (size mismatch against a non-empty `y0`), and never caught at all if the dataclass is constructed and inspected without ever being run. The guard is meant to validate the value itself, independent of any future `y0`.
**Fix:** Add an explicit emptiness check alongside the dimensionality check in WR-01:
```python
if atol.ndim == 1 and atol.size == 0:
    raise ValueError("absolute_tolerance vector must contain at least one value")
```

### WR-03: atol validation duplicated and divergent between dataclass and `simulate_ivp`

**File:** `src/greenflux/simulators/scipy.py:38, 143, 167`
**Issue:** `np.asarray(options.absolute_tolerance, dtype=float)` is recomputed in `simulate_ivp` (line 143) after already being computed in `__post_init__` (line 38), and the two sites enforce different invariants (positivity/finiteness in one, length in the other) with no single source of truth. Separately, `solve_kwargs["atol"]` (line 167) forwards the *raw* `options.absolute_tolerance` rather than the validated/coerced `atol` array; this happens to work because scipy re-coerces, but it means the value validated and the value passed are not guaranteed to be the same object/dtype. This is a maintainability hazard: a future change to one validation site can silently diverge from the other, exactly the "two paths drift apart" failure mode the project's anti-pattern guidance warns against.
**Fix:** Compute the coerced atol once and reuse it for both the length check and the `solve_ivp` call; consider a small shared helper (e.g. `_coerce_atol(value) -> NDArray`) invoked by both `__post_init__` and `simulate_ivp` so dimensionality/finiteness/positivity live in one place. Pass the coerced array into `solve_kwargs["atol"]`.

## Info

### IN-01: Length check uses `atol.size != y0.size` but message wording assumes "vector"

**File:** `src/greenflux/simulators/scipy.py:144-147`
**Issue:** The guard `if atol.ndim == 1 and atol.size != y0.size` correctly skips scalar (0-D) atol, and the message ("absolute_tolerance vector length ... must match state size ...") is accurate for the 1-D case it guards. This is fine as-is, but note the check is the *only* place state-size consistency is enforced, so it is load-bearing for per-state atol correctness — keep it covered by the existing `test_simulate_ivp_rejects_atol_length_mismatch` test if the validation is refactored per WR-03.
**Fix:** No change required; flagged so a WR-03 refactor preserves this exact behavior and its test.

### IN-02: `_reject_unsupported_ivp_nodes` builds list with implicit `list` type, minor style

**File:** `src/greenflux/systems/greenhouse_unit_ode.py:130`
**Issue:** `unsupported = []` lacks the explicit type annotation the repo convention expects on locals that feed a typed public contract; trivial. The helper itself is otherwise exemplary: clear docstring with provenance (SOLV-02, D-04/D-05/D-06), actionable error message, and an explicit note that the guards are removed atomically in Phase 2.
**Fix:** Optionally annotate `unsupported: list[str] = []` for clarity. Non-blocking.

---

_Reviewed: 2026-06-16T19:59:57Z_
_Reviewer: Claude (gsd-code-reviewer)_
_Depth: standard_
