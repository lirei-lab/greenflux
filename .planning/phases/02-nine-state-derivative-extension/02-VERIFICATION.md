---
phase: 02-nine-state-derivative-extension
verified: 2026-06-18T16:30:00Z
status: passed
score: 5/5 must-haves verified
overrides_applied: 0
---

# Phase 2: Nine-State Derivative Extension Verification Report

**Phase Goal:** The ODE derivative carries full greenhouse physics — thermal-mass node, moisture-buffer node, smooth saturation-relaxation sink, and clip accumulator — across all five code locations in one atomic commit.
**Verified:** 2026-06-18T16:30:00Z
**Status:** passed
**Re-verification:** No — initial verification

## Goal Achievement

### Observable Truths

| # | Truth | Status | Evidence |
|---|-------|--------|----------|
| 1 | `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES` has nine entries; pack/unpack handle idx 7–8 consistently with the derivatives struct (SC-1/DERIV-04) | ✓ VERIFIED | `greenhouse_unit_ode.py:34-44` lists 9 names with idx7=`thermal_mass_temperature_k`, idx8=`moisture_buffer_vapour_pressure_pa`. Struct has matching `thermal_mass_temperature_k_s`/`moisture_buffer_vapour_pressure_pa_s` fields + `.values` tuple in the same order (`:60-75`). pack seeds idx7/8 from air T/vp when None (`:246-251`); unpack reads `values[7]`/`values[8]` (`:277-278`); length check tracks `len(NAMES)` (`:263`). Full-state unpack carries both node states (`:361-362`). Test `test_climate_state_names_has_nine_entries` + `test_climate_pack_unpack_round_trips_node_states` pass. |
| 2 | IVP derivative with both nodes enabled produces non-zero `thermal_mass_temperature_k_s` and `moisture_buffer_vapour_pressure_pa_s` (no silent zero branches) (SC-2/DERIV-01/02) | ✓ VERIFIED | `_greenhouse_unit_derivative_context` thermal-mass branch (`:485-498`) computes flux via `linear_exchange` + solar source, divides by capacity → non-zero tendency; moisture-buffer branch (`:565-573`) likewise. Returned at `:648-649`. Tests `test_thermal_mass_node_contributes_non_zero_tendency` and `test_moisture_buffer_node_contributes_non_zero_tendency` assert `assertNotEqual(..., 0.0)` — both pass. |
| 3 | `vapour_pressure_pa_s` includes the smooth saturation-relaxation sink `max(0,(vp-svp)/tau)`; no hard `min(vp,svp)` inside derivative (SC-3/DERIV-03) | ✓ VERIFIED | `:593-594` computes svp via `saturated_vapour_pressure(kelvin_to_celsius(...))` then `vapour_pressure_pa_s -= saturation_relaxation_flux(vp, svp, p.tau_sat_s)`. The only `min(` in derivative scope is an equipment max-removal cap at `:208` (unrelated to state). No `min(vp, svp)` clamp present. Tests assert proportional, C0-continuous sink (`test_vapour_tendency_includes_smooth_saturation_sink`, `test_no_hard_min_in_derivative_for_supersaturation`: 2×/4× linear scaling) — pass. |
| 4 | `unpack_*` floor fires only at reported points; clip count exposed on IVP result, zero on smooth windows (SC-4/DERIV-05) | ✓ VERIFIED | Per-state fields `vapour_pressure_clipping_event_count`/`co2_*`/`local_co2_*` (default 0) on both `GreenhouseUnitClimateIVPResult` (`:87-89`) and `GreenhouseUnitIVPResult` (`:121-123`). Pure helper `_climate_clip_event_counts` (`:725-740`) recomputes counts from raw `solve_ivp` output (no module-level mutable state, no derivative clamp). Surfaced in both wrappers (`:775-781`, `:817-824`). Test `test_ivp_result_exposes_clip_count_zero_on_smooth_window` asserts all three counts == 0 on a real run — pass. |
| 5 | `pytest tests/` green; Phase-1 NotImplementedError guard tests replaced by node-tendency tests (SC-5) | ✓ VERIFIED | `pytest tests/` → 441 passed, 1 skipped (matches SUMMARY). Guard tests (`test_*_notimplemented_*`, message test) absent from `tests/test_greenhouse_unit_ode.py` (grep empty). 7 replacement acceptance tests + adapted `test_default_flags_run_proceeds` + strengthened parity test present and passing. |

**Score:** 5/5 truths verified

### Required Artifacts

| Artifact | Expected | Status | Details |
|----------|----------|--------|---------|
| `src/greenflux/equations/fluid_heat_transfer.py` | `linear_exchange(*, coefficient, driver, local)` primitive | ✓ VERIFIED | `def linear_exchange` at `:537`, kw-only, in `__all__`. WIRED — imported & called by both explicit path and IVP derivative. |
| `src/greenflux/equations/psychrometrics.py` | `saturation_relaxation_flux(vp, svp, tau_sat_s)` smooth sink | ✓ VERIFIED | `def saturation_relaxation_flux` at `:18`, `max(0.0, (vp-svp)/tau)` flux clamp (documented). WIRED — used in IVP derivative `:594`. |
| `src/greenflux/systems/greenhouse_unit.py` | Explicit fluxes routed through `linear_exchange`; `tau_sat_s` field | ✓ VERIFIED | Both inner fluxes via `linear_exchange` (`:371`, `:455`); `tau_sat_s: float = 60.0` (`:132`); explicit hard `min()` retained (`:483`) per D-01. |
| `src/greenflux/systems/greenhouse_unit_ode.py` | Nine-state vector, node branches, smooth sink, per-state clip counts, guard removed | ✓ VERIFIED | All present (see truths). `_reject_unsupported_ivp_nodes` grep returns nothing; no `NotImplementedError` in file. |
| `tests/test_equations_shared_primitives.py` | Unit tests for both primitives | ✓ VERIFIED | Created; 5 tests; part of green suite. |
| `tests/test_greenhouse_unit_ode.py` | Replacement node/nine-state/sink/clip tests | ✓ VERIFIED | 19 tests pass; guard tests removed. |

### Key Link Verification

| From | To | Via | Status | Details |
|------|----|----|--------|---------|
| IVP `_greenhouse_unit_derivative_context` | `equations.fluid_heat_transfer.linear_exchange` | thermal-mass + moisture-buffer flux | ✓ WIRED | `:492`, `:572` — identical call shape to explicit path |
| Explicit `GreenhouseUnit.step` | `linear_exchange` | both node fluxes | ✓ WIRED | `:371`, `:455` — D-01 shared primitive, both solvers call same formula |
| IVP derivative | `psychrometrics.saturation_relaxation_flux` | vapour sink, shared `saturated_vapour_pressure` svp source | ✓ WIRED | `:593-594` |
| pack | unpack | 9-entry agreement, idx7/8 seed/read | ✓ WIRED | `:246-251` / `:263,277-278` |

### Behavioral Spot-Checks

| Behavior | Command | Result | Status |
|----------|---------|--------|--------|
| Full suite green (SC-5) | `pytest tests/ -q` | 441 passed, 1 skipped | ✓ PASS |
| Phase acceptance tests | `pytest tests/test_greenhouse_unit_ode.py tests/test_equations_shared_primitives.py -q` | 19 passed | ✓ PASS |
| Guard removed | `grep _reject_unsupported_ivp_nodes ode.py` | (empty) | ✓ PASS |
| Atomic IVP commit (D-05) | `git show --stat 789a962` | 1 file (`greenhouse_unit_ode.py`), guard removed in same commit | ✓ PASS |
| Out-of-scope untouched | `git log b4809bb..HEAD -- scipy.py runs.py` | (empty) | ✓ PASS |

### Requirements Coverage

| Requirement | Source Plan | Description | Status | Evidence |
|-------------|-------------|-------------|--------|----------|
| DERIV-01 | 02-01/02/03/04 | Thermal-mass node in derivative | ✓ SATISFIED | Truth 2; `ode.py:485-498`; parity test |
| DERIV-02 | 02-01/02/03/04 | Moisture-buffer node in derivative | ✓ SATISFIED | Truth 2; `ode.py:565-573`; parity test |
| DERIV-03 | 02-01/02/03/04 | Smooth relaxation sink, no hard min | ✓ SATISFIED | Truth 3; `ode.py:593-594` |
| DERIV-04 | 02-03/04 | Atomic 7→9 extension, guards removed | ✓ SATISFIED | Truth 1, 5; single commit `789a962` |
| DERIV-05 | 02-03/04 | Clip count, no derivative clamp | ✓ SATISFIED | Truth 4; `ode.py:725-740` pure helper |

All five phase requirement IDs are accounted for in the plan frontmatter and marked Complete in `.planning/REQUIREMENTS.md` traceability (lines 73-77). No orphaned requirements.

### Anti-Patterns Found

| File | Line | Pattern | Severity | Impact |
|------|------|---------|----------|--------|
| (none) | — | No TODO/FIXME/XXX/TBD/HACK/PLACEHOLDER markers in any phase-modified production file | — | — |

No module-level mutable state for the clip accumulator (grep empty); the only `max(0.0,...)` in the derivative-adjacent code path is the documented FLUX clamp inside `saturation_relaxation_flux` (allowed), not a STATE clamp — CLAUDE.md convention upheld.

### Locked-Decision Verification

| Decision | Status | Evidence |
|----------|--------|----------|
| D-01/D-02: both node fluxes call shared `linear_exchange` in BOTH explicit and IVP paths | ✓ VERIFIED | Explicit `:371,:455`; IVP `:492,:572` — identical call shape; parity test asserts all 9 indices match at 1e-9 |
| D-05: 7→9 extension + guard removal atomic (single commit) | ✓ VERIFIED | `789a962` touches only `greenhouse_unit_ode.py`; `_reject_unsupported_ivp_nodes` grep empty |
| Out-of-scope: `scipy.py` and `runs.py` UNMODIFIED | ✓ VERIFIED | No phase-2 commit touches them; phase diff covers only 6 expected files |
| CLAUDE.md: no max(0.0,...) STATE clamp in derivative; no module-level mutable clip state | ✓ VERIFIED | Clip counts via pure post-hoc helper; floor only in `unpack_*` at output points |

### Human Verification Required

None. All success criteria are verifiable programmatically (state-name structure, derivative tendencies, sink magnitude, clip counts, suite green, git atomicity) and were verified against the codebase and git history.

### Gaps Summary

No gaps. All five observable truths are VERIFIED with codebase evidence (not SUMMARY claims): the nine-state vector is consistent across all five `greenhouse_unit_ode.py` locations; both node branches return non-zero tendencies via the shared `linear_exchange` primitive that the explicit path also calls (proven by a 9-index parity test at 1e-9); the smooth `saturation_relaxation_flux` sink replaces the hard min inside the derivative; per-state clip counts are surfaced via a pure helper with no module-level mutable state and read zero on smooth windows; the Phase-1 guard tests are removed and replaced; the SOLV-02 guard landed removed in the same atomic commit (`789a962`); out-of-scope files (`scipy.py`, `runs.py`) are untouched; and `pytest tests/` is fully green (441 passed, 1 skipped). The DERIV-01..05 requirement IDs are all accounted for in plan frontmatter and reflected Complete in REQUIREMENTS.md.

---

_Verified: 2026-06-18T16:30:00Z_
_Verifier: Claude (gsd-verifier)_
