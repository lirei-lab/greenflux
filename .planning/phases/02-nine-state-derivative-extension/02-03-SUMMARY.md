---
phase: 02-nine-state-derivative-extension
plan: 03
subsystem: api
tags: [ivp, ode, solve_ivp, nine-state, saturation-sink, clip-count, guard-removal]

# Dependency graph
requires:
  - phase: 02-nine-state-derivative-extension
    provides: "linear_exchange + saturation_relaxation_flux (Plan 01), tau_sat_s field + explicit linear_exchange caller (Plan 02)"
provides:
  - "Nine-state climate vector across all five greenhouse_unit_ode.py locations (DERIV-04)"
  - "Thermal-mass + moisture-buffer node branches in the IVP derivative via shared linear_exchange (DERIV-01/02)"
  - "Smooth C0 saturation-relaxation sink in the vapour tendency, no hard min() in the derivative (DERIV-03)"
  - "Per-state clip-event counts (vapour/co2/local_co2) on both IVP result dataclasses (DERIV-05)"
  - "SOLV-02 NotImplementedError guard removed (function + both call sites)"
affects: [02-04, phase-3-parity, phase-4-wiring]

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "Atomic 7->9 state-vector extension (all five locations + guard removal in one commit, D-05)"
    - "Closure-free pure helper recomputes clip counts from raw solve_ivp output at reported points (no derivative clamp, no module state)"
    - "Shared-primitive node fluxes: IVP mirrors the explicit linear_exchange calls 1:1 so the solvers cannot drift"

key-files:
  created: []
  modified:
    - src/greenflux/systems/greenhouse_unit_ode.py

key-decisions:
  - "Clip counts recomputed post-hoc from raw ivp_result.states (RESEARCH open-q #2 cleaner alternative) via the pure _climate_clip_event_counts helper — keeps unpack_* pure"
  - "Per-state counts (vapour/co2/local_co2), not a vapour-only counter, mirroring the explicit *_clipping_* convention and pre-covering WIRE-04 (plan-check WARNING 1)"
  - "DEVIATION (Rule 2): unpack_greenhouse_unit_state now carries the two node states through the reconstructed full state — required or the full-state IVP derivative reads them as None and breaks DERIV-01/02"

patterns-established:
  - "Pattern: the adaptive IVP derivative is a true physics equal of the explicit path, sharing the same flux primitives"

requirements-completed: [DERIV-01, DERIV-02, DERIV-03, DERIV-04, DERIV-05]

# Metrics
duration: 22 min
completed: 2026-06-18
---

# Phase 2 Plan 3: Nine-State IVP Derivative Summary

**The adaptive IVP derivative now integrates the full greenhouse physics — nine climate states, thermal-mass and moisture-buffer node branches via the shared `linear_exchange`, a smooth C0 `saturation_relaxation_flux` sink (no in-derivative min/clamp), and per-state clip-event counts — with the SOLV-02 guard removed, all in one atomic single-file change (D-05).**

## Performance

- **Duration:** ~22 min
- **Started:** 2026-06-18T15:33:00Z
- **Completed:** 2026-06-18T15:55:00Z
- **Tasks:** 3 (landed as one atomic commit per D-05)
- **Files modified:** 1

## Accomplishments
- Extended `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES` 7→9, plus the derivatives struct/`.values`, pack (seeded), and unpack (read) — all in index order (DERIV-04).
- Added thermal-mass (DERIV-01) and moisture-buffer (DERIV-02) node branches computing flux via the shared `linear_exchange` (identical to the explicit path), with the thermal-mass solar-absorption source term carried for parity; `+flux` fed into the air sensible / vapour aggregates.
- Replaced the implicit/absent in-derivative supersaturation handling with the smooth `saturation_relaxation_flux` sink on `vapour_pressure_pa_s`, using the same `saturated_vapour_pressure` source as the explicit path; no hard `min()` / state clamp inside the derivative (DERIV-03).
- Added three per-state clip-event counts (vapour/co2/local_co2, default 0) on `GreenhouseUnitClimateIVPResult` and `GreenhouseUnitIVPResult`, recomputed from raw `solve_ivp` output via the pure `_climate_clip_event_counts` helper (DERIV-05); zero on smooth windows.
- Removed `_reject_unsupported_ivp_nodes` and both call sites — the IVP path no longer raises `NotImplementedError` on these nodes.

## Task Commits

Per D-05 the 7→9 extension, node branches, smooth sink, clip counts, and guard removal land as ONE atomic commit:

1. **Tasks 1–3 (atomic, D-05)** - `789a962` (feat) — single-file `greenhouse_unit_ode.py`

**Plan metadata:** committed with this SUMMARY (docs)

## Files Created/Modified
- `src/greenflux/systems/greenhouse_unit_ode.py` - nine-state vector, node branches, smooth sink, per-state clip counts, guard removed

## Decisions Made
- Clip counts recomputed post-hoc from raw `ivp_result.states` (cleaner alternative from RESEARCH open-q #2), via a pure helper — keeps `unpack_*` pure and introduces no module-level mutable state.
- Per-state counts chosen over a single total (plan-check WARNING 1), pre-covering Phase-4 WIRE-04.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 2 - Missing Critical] Full-state unpacker drops the two new node states**
- **Found during:** Task 1 (extend pack/unpack)
- **Issue:** `unpack_greenhouse_unit_state` rebuilds `GreenhouseUnitState` field-by-field and did not copy `thermal_mass_temperature_k` / `moisture_buffer_vapour_pressure_pa` from the unpacked climate state. The full-state IVP derivative closure unpacks the vector every step, so both would read as `None` and fall back to air values — silently breaking DERIV-01/02 for `simulate_greenhouse_unit_ivp` (the `project-run --solver ivp` path).
- **Fix:** Added `thermal_mass_temperature_k=climate_state.thermal_mass_temperature_k` and `moisture_buffer_vapour_pressure_pa=climate_state.moisture_buffer_vapour_pressure_pa` to the reconstructed full state.
- **Files modified:** src/greenflux/systems/greenhouse_unit_ode.py
- **Verification:** Task 2/3 verify commands pass; non-zero node tendencies confirmed; full-state IVP smooth-window run succeeds.
- **Committed in:** 789a962

---

**Total deviations:** 1 auto-fixed (1 missing critical)
**Impact on plan:** Necessary for full-state IVP correctness (DERIV-01/02 in the full-state path). No scope creep — still a single-file change.

## Issues Encountered
- One non-guard test (`test_full_state_derivatives_match_short_fixed_step_increment`) turns red at **index 7 only** (all real climate + crop states match exactly). Root cause: with the thermal-mass node **disabled**, the IVP derivative correctly returns a 0 tendency for the inert placeholder slot 7, but `pack()` re-seeds that slot from the live air temperature — which changed after the explicit step — so the explicit finite-difference shows air's tendency in slot 7. The IVP physics is correct; the finite-difference parity over a disabled placeholder slot is ill-defined. **Resolution:** updated in Plan 04 (Task 2 mechanical test update to the nine-state shape) — not here, because Plan 03 is a single-file atomic change (AC #5). The expected guard tests (4 + message) also turn red and are replaced in Plan 04.

## User Setup Required
None - no external service configuration required.

## Next Phase Readiness
- The nine-state IVP derivative is implemented and verified (non-zero node tendencies, smooth sink, zero clip counts on smooth windows). Ready for Plan 04 to replace the guard tests and update the one parity test.
- `simulators/scipy.py` and `projects/runs.py` are untouched (out-of-scope guard satisfied).

---
*Phase: 02-nine-state-derivative-extension*
*Completed: 2026-06-18*
