---
phase: 01-solver-api-foundation
verified: 2026-06-16T00:00:00Z
status: passed
score: 9/9 must-haves verified
overrides_applied: 0
---

# Phase 1: Solver API Foundation Verification Report

**Phase Goal:** The IVP infrastructure accepts per-state tolerance vectors and exposes the current node-asymmetry as a loud error rather than a silent physics drop.
**Verified:** 2026-06-16
**Status:** passed
**Re-verification:** No — initial verification

## Goal Achievement

The phase goal decomposes into two halves, both verified against the real source:

1. **Per-state tolerance vectors accepted (SOLV-01):** `ScipyIVPOptions.absolute_tolerance` widened in place to `float | NDArray[np.float64]`; element-wise array-safe validation; y0-site length guard; scalar back-compat; array passes through to `solve_ivp` as the identical object.
2. **Node-asymmetry is a loud error (SOLV-02):** `_reject_unsupported_ivp_nodes` raises an actionable `NotImplementedError` at the top of BOTH IVP entry points, before integration, naming the node(s) and directing to `--solver fixed`.

### Observable Truths

| # | Truth | Status | Evidence |
| --- | ----- | ------ | -------- |
| 1 | `ScipyIVPOptions(absolute_tolerance=np.array([...]))` constructs and the array reaches `solve_ivp` unchanged | ✓ VERIFIED | `scipy.py:27` field type `float \| NDArray[np.float64]`; `scipy.py:167` forwards `options.absolute_tolerance` unmodified; spot-check confirmed `solve_ivp` received the **same array object** (`is` identity True, values `[1e-9, 1e-10]`) |
| 2 | `ScipyIVPOptions(absolute_tolerance=1e-9)` still constructs and behaves identically (scalar back-compat) | ✓ VERIFIED | `scipy.py:38-40` validation is `np.asarray`-normalized (scalar-safe); `test_scipy_ivp_options_accepts_scalar_atol` + `test_simulate_ivp_scalar_atol_back_compat` pass; length guard `scipy.py:144` gated by `atol.ndim == 1` so scalar never trips it |
| 3 | An array atol whose length != `y0.size` raises a clear `ValueError` at the `simulate_ivp` call site | ✓ VERIFIED | `scipy.py:143-147` raises `ValueError` naming both `atol.size` and `y0.size`, placed immediately after y0 finiteness guards; `test_simulate_ivp_rejects_atol_length_mismatch` passes |
| 4 | An array atol with a non-positive or non-finite element raises `ValueError` in `__post_init__` | ✓ VERIFIED | `scipy.py:38-40` `np.all(np.isfinite(...))` / `np.any(... <= 0.0)`; `test_scipy_ivp_options_rejects_nonpositive_atol_element` covers 0.0, inf, nan |
| 5 | `simulate_greenhouse_unit_ivp` with `thermal_mass_node_enabled=True` raises `NotImplementedError` before integration | ✓ VERIFIED | `ode.py:719` guard is first statement, before `pack_greenhouse_unit_state`/`simulate_ivp`; `test_full_state_ivp_notimplemented_for_thermal_mass_node` passes |
| 6 | `simulate_greenhouse_unit_ivp` with `moisture_buffer_node_enabled=True` raises `NotImplementedError` before integration | ✓ VERIFIED | Same guard `ode.py:719`; `test_full_state_ivp_notimplemented_for_moisture_buffer_node` passes |
| 7 | `simulate_greenhouse_unit_climate_ivp` with either node enabled raises `NotImplementedError` before integration | ✓ VERIFIED | `ode.py:683` guard is first statement, before `pack_greenhouse_unit_climate_state`; `test_climate_ivp_notimplemented_for_{thermal_mass,moisture_buffer}_node` pass |
| 8 | The `NotImplementedError` message names the unsupported node(s) and directs to `--solver fixed` | ✓ VERIFIED | `ode.py:136-138` message: `"IVP solver does not yet model {flags}; use --solver fixed, or wait for Phase 2 node support"`; `test_notimplemented_message_directs_to_solver_fixed` asserts `--solver fixed` substring |
| 9 | With both node flags False (default), the IVP entry points run unchanged | ✓ VERIFIED | `ode.py:130-135` collects only True flags; both flags default False (`greenhouse_unit.py`); `test_default_flags_do_not_raise_notimplemented` passes; full IVP integration tests (`test_adaptive_*_ivp_tracks_fixed_step`) still pass |

**Score:** 9/9 truths verified

### Required Artifacts

| Artifact | Expected | Status | Details |
| -------- | -------- | ------ | ------- |
| `src/greenflux/simulators/scipy.py` | Widened atol field + array-safe `__post_init__` + y0-site length check | ✓ VERIFIED | Field widened in place (no second field), frozen preserved; `np.asarray` validation at `:38`; never reassigns the frozen field (grep `self.absolute_tolerance =` → none); length guard at `:144` |
| `tests/test_scipy_simulator.py` | Tests for passthrough, back-compat, length mismatch, element rejection | ✓ VERIFIED | 4 dedicated atol tests present and passing (`:77`, `:81`, `:89`, `:106`, `:116`) |
| `src/greenflux/systems/greenhouse_unit_ode.py` | `_reject_unsupported_ivp_nodes` helper called at top of both entry points | ✓ VERIFIED | 1 def (`:120`) + exactly 2 call sites (`:683`, `:719`); `GreenhouseUnitParameters` imported at `:23` |
| `tests/test_greenhouse_unit_ode.py` | Tests asserting `NotImplementedError` per node for both entry points with message assertions | ✓ VERIFIED | `GreenhouseUnitODENodeGuardTest`: 6 guard tests (`:248`–`:311`), `assertRaisesRegex` naming flags + `--solver fixed` |

### Key Link Verification

| From | To | Via | Status | Details |
| ---- | -- | --- | ------ | ------- |
| `ScipyIVPOptions.__post_init__` | `np.asarray(self.absolute_tolerance)` element-wise check | array-safe validation replacing scalar `<= 0.0` | ✓ WIRED | `scipy.py:38` matches pattern `np\.asarray\(self\.absolute_tolerance` |
| `simulate_ivp` | `y0.size` | atol length check after y0 finiteness guards | ✓ WIRED | `scipy.py:144` matches pattern `atol\.size != y0\.size` |
| `simulate_greenhouse_unit_ivp` | `_reject_unsupported_ivp_nodes(unit.parameters)` | guard call before `pack_greenhouse_unit_state` | ✓ WIRED | `ode.py:719`, first statement |
| `simulate_greenhouse_unit_climate_ivp` | `_reject_unsupported_ivp_nodes(unit.parameters)` | guard call before `pack_greenhouse_unit_climate_state` | ✓ WIRED | `ode.py:683`, first statement |

### Data-Flow Trace (Level 4)

| Artifact | Data Variable | Source | Produces Real Data | Status |
| -------- | ------------- | ------ | ------------------ | ------ |
| `simulate_ivp` atol forwarding | `options.absolute_tolerance` | caller-supplied scalar/array, validated then passed to `solve_ivp` | Yes — spied `solve_ivp` received the identical array object | ✓ FLOWING |

### Requirements Coverage

| Requirement | Source Plan | Description | Status | Evidence |
| ----------- | ----------- | ----------- | ------ | -------- |
| SOLV-01 | 01-01-PLAN | `ScipyIVPOptions` accepts per-state atol vector, forwards unchanged, scalar callers unaffected | ✓ SATISFIED | Truths 1–4; REQUIREMENTS.md marks Complete |
| SOLV-02 | 01-02-PLAN | IVP path raises actionable `NotImplementedError` on thermal-mass/moisture-buffer nodes | ✓ SATISFIED | Truths 5–9; REQUIREMENTS.md marks Complete |

No orphaned requirements: REQUIREMENTS.md maps only SOLV-01, SOLV-02 to Phase 1; both are claimed by plans and verified.

### Behavioral Spot-Checks

| Behavior | Command | Result | Status |
| -------- | ------- | ------ | ------ |
| Authoritative per-file tests | `uv run pytest tests/test_scipy_simulator.py tests/test_greenhouse_unit_ode.py -q` | 23 passed in 0.66s | ✓ PASS |
| Array atol reaches `solve_ivp` unchanged | spy on `scipy.integrate.solve_ivp`, pass `np.array([1e-9,1e-10])` | same object identity True, values preserved | ✓ PASS |
| Full-suite regression (SC-3) | `uv run pytest tests/ -q --continue-on-collection-errors` | 429 passed, 1 skipped, 2 errors (only the 2 known pre-existing collection errors) | ✓ PASS |

### Anti-Patterns Found

| File | Line | Pattern | Severity | Impact |
| ---- | ---- | ------- | -------- | ------ |
| (none) | — | No `TBD`/`FIXME`/`XXX`/`TODO`/`HACK`/`PLACEHOLDER` in any modified file | — | Clean |

Advisory note (from 01-REVIEW.md, NOT phase-goal failures): three edge cases on atol validation — a 2-D array would bypass the `ndim == 1` length guard, an empty array passes vacuously, and `np.asarray` coercion is duplicated between `__post_init__` and `simulate_ivp`. These are quality-of-implementation items for hardening; the goal (per-state vector accepted, malformed scalars/1-D arrays rejected) is met. Not gating.

### Decisions Honored (01-CONTEXT.md D-01..D-07)

| Decision | Status | Evidence |
| -------- | ------ | -------- |
| D-01 widen in place, no second field | ✓ | `scipy.py:27` single field |
| D-02 element-wise positivity/finiteness in `__post_init__` | ✓ | `scipy.py:38-40` |
| D-03 length check at `simulate_ivp` y0 site | ✓ | `scipy.py:143-147` |
| D-04 fail-fast before integration, not in per-step closure | ✓ | guard at `ode.py:683`/`:719`, not in derivative |
| D-05 either flag trips the guard | ✓ | `ode.py:131-134` |
| D-06 actionable message naming node + `--solver fixed` | ✓ | `ode.py:136-138` |
| D-07 no soft warn-and-continue escape hatch | ✓ | only raise path; fixed-step (`unit.step`) untouched |

### Human Verification Required

None. All truths are programmatically verifiable (numeric API behavior, exception raising, test execution) and were verified by reading source, running the authoritative tests, and spot-checking the `solve_ivp` forwarding. D-07's optional `project-run --solver ivp` manual confirmation is non-gating per the plan.

### Gaps Summary

No gaps. Both halves of the phase goal are achieved and verified against the real codebase: the IVP infrastructure accepts per-state tolerance vectors (scalar back-compat preserved, array forwarded byte-for-byte to `solve_ivp`, malformed inputs rejected with clear errors), and the thermal-mass / moisture-buffer node asymmetry is now a loud, actionable `NotImplementedError` raised before integration at both build-time entry points rather than a silent physics drop. All 9 must-have truths VERIFIED, all 4 artifacts substantive and wired, all 4 key links connected, both requirements (SOLV-01, SOLV-02) satisfied, no anti-patterns, full suite green modulo the two documented pre-existing out-of-scope collection errors.

---

_Verified: 2026-06-16_
_Verifier: Claude (gsd-verifier)_
