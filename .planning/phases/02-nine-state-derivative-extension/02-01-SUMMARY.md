---
phase: 02-nine-state-derivative-extension
plan: 01
subsystem: equations
tags: [physics-primitives, flux, psychrometrics, tdd, ivp-parity]

# Dependency graph
requires:
  - phase: 01-solver-api-foundation
    provides: per-state atol IVP foundation + NotImplementedError guard the nine-state work builds on
provides:
  - "linear_exchange(*, coefficient, driver, local) shared flux primitive in equations/fluid_heat_transfer.py"
  - "saturation_relaxation_flux(vp, svp, tau_sat_s) smooth condensation sink in equations/psychrometrics.py"
  - "tests/test_equations_shared_primitives.py covering both primitives"
affects: [02-02, 02-03, 02-04, phase-3-parity, phase-4-wiring]

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "Shared scalar flux primitive (one formula, two callers) — D-01"
    - "Flux-only primitive: capacity division stays in each caller's assembly — D-02"
    - "Smooth C0-continuous saturation sink (max() clamps the flux, not the state) — D-03"

key-files:
  created:
    - tests/test_equations_shared_primitives.py
  modified:
    - src/greenflux/equations/fluid_heat_transfer.py
    - src/greenflux/equations/psychrometrics.py

key-decisions:
  - "linear_exchange lives in equations/fluid_heat_transfer.py beside the structurally identical heat_flow_per_area analog (D-04); kept kw-only to prevent driver/local transposition"
  - "saturation_relaxation_flux uses positional args to match psychrometrics.py local style; svp is passed in (never recomputed) so both solvers share one svp source (D-03)"
  - "The sink's max(0.0, ...) is documented as a FLUX/rate clamp (allowed), explicitly distinguished from the banned in-derivative STATE clamp"

patterns-established:
  - "Pattern: pure scalar physics primitives that both the explicit .step and the IVP derivative call, so the two solvers cannot drift"

requirements-completed: [DERIV-01, DERIV-02, DERIV-03]

# Metrics
duration: 10 min
completed: 2026-06-18
---

# Phase 2 Plan 1: Shared Flux Primitives Summary

**Two pure scalar primitives — `linear_exchange` (coef·(driver−local) flux) and `saturation_relaxation_flux` (smooth C0 condensation sink) — extracted into the `equations/` layer with TDD unit tests, so the explicit and IVP paths can share one formula each (D-01).**

## Performance

- **Duration:** ~10 min
- **Started:** 2026-06-18T15:14:00Z
- **Completed:** 2026-06-18T15:23:47Z
- **Tasks:** 1 (TDD: RED → GREEN)
- **Files modified:** 3 (1 created, 2 modified)

## Accomplishments
- `linear_exchange(*, coefficient, driver, local) -> float` added to `equations/fluid_heat_transfer.py` (and `__all__`) — flux-only, kw-only, generalizing `heat_flow_per_area`.
- `saturation_relaxation_flux(vp, svp, tau_sat_s) -> float` added to `equations/psychrometrics.py` beside `saturated_vapour_pressure` — non-negative, C0-continuous, one-directional sink.
- `tests/test_equations_shared_primitives.py` with 5 tests covering sign/units/zero-at-equal and zero-below-saturation/positive-rate/inverse-tau scaling.
- No caller rewired (deferred to Plans 02/03); full suite green (439 passed, 1 skipped).

## Task Commits

Each task was committed atomically (TDD):

1. **Task 1 (RED): failing tests for shared primitives** - `0e6f274` (test)
2. **Task 1 (GREEN): add both primitives** - `2cc88e8` (feat)

## Files Created/Modified
- `tests/test_equations_shared_primitives.py` - Unit tests for both primitives (created)
- `src/greenflux/equations/fluid_heat_transfer.py` - Added `linear_exchange` + `__all__` entry
- `src/greenflux/equations/psychrometrics.py` - Added `saturation_relaxation_flux` beside `saturated_vapour_pressure`

## Decisions Made
None beyond the locked D-01..D-04 decisions — followed the plan as specified.

## Deviations from Plan

None - plan executed exactly as written.

## Issues Encountered
None.

## User Setup Required
None - no external service configuration required.

## Next Phase Readiness
- `linear_exchange` and `saturation_relaxation_flux` are verified and ready for Plan 02 (explicit path rewire) and Plan 03 (IVP derivative).
- Acyclic layering preserved (equations imports nothing from systems).

---
*Phase: 02-nine-state-derivative-extension*
*Completed: 2026-06-18*
