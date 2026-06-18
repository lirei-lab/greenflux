---
phase: 02-nine-state-derivative-extension
plan: 02
subsystem: testing
tags: [explicit-path, linear_exchange, tau_sat_s, refactor, ivp-parity]

# Dependency graph
requires:
  - phase: 02-nine-state-derivative-extension
    provides: "linear_exchange primitive (Plan 01) consumed here by the explicit path"
provides:
  - "Explicit thermal-mass + moisture-buffer inner fluxes routed through shared linear_exchange"
  - "tau_sat_s: float = 60.0 field on GreenhouseUnitParameters for the IVP saturation sink (Plan 03)"
affects: [02-03, 02-04, phase-3-parity]

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "Validated explicit path is the proven caller of the shared primitive (so the IVP mirror in Plan 03 cannot drift)"

key-files:
  created: []
  modified:
    - src/greenflux/systems/greenhouse_unit.py

key-decisions:
  - "tau_sat_s placed on GreenhouseUnitParameters (kw_only, default 60.0) — physics, not a solver knob; back-compat preserved"
  - "Minimal refactor (D-01/D-02): only the two inner flux formulas became the shared call; capacity division, air-side aggregates, and the explicit hard min() clip left untouched"
  - "Single-line linear_exchange calls to match the plan artifact + acceptance grep exactly"

patterns-established:
  - "Pattern: rewire the validated path first with zero behaviour change, proven by the suite staying green, before mirroring the same call in the IVP derivative"

requirements-completed: [DERIV-01, DERIV-02, DERIV-03]

# Metrics
duration: 8 min
completed: 2026-06-18
---

# Phase 2 Plan 2: Explicit Path Shares linear_exchange Summary

**The explicit fixed-step path's thermal-mass and moisture-buffer inner fluxes now call the shared `linear_exchange` primitive (zero behaviour change, suite green), and `GreenhouseUnitParameters` carries the new calibratable `tau_sat_s` (60 s) field the IVP smooth sink will consume in Plan 03.**

## Performance

- **Duration:** ~8 min
- **Started:** 2026-06-18T15:24:00Z
- **Completed:** 2026-06-18T15:32:00Z
- **Tasks:** 2
- **Files modified:** 1

## Accomplishments
- Added `tau_sat_s: float = 60.0` to `GreenhouseUnitParameters` (kw_only, default keeps all callers back-compatible).
- Rewired `thermal_mass_air_heat_w_m2` and `moisture_buffer_air_flux_kg_m2_s` to `linear_exchange(coefficient=…, driver=…, local=…)` — numerically identical, kw-only prevents transposition.
- Added `from greenflux.equations.fluid_heat_transfer import linear_exchange` (systems → equations, allowed direction).
- Capacity divisions, air-side `+flux` aggregates, and the explicit hard `min()` supersaturation clip all left untouched; full suite green (439 passed, 1 skipped) → validated baseline preserved.

## Task Commits

Each task was committed atomically:

1. **Task 1: add tau_sat_s parameter field** - `e148445` (feat)
2. **Task 2: route explicit fluxes through linear_exchange** - `f9d90de` (feat)

**Plan metadata:** committed with this SUMMARY (docs)

## Files Created/Modified
- `src/greenflux/systems/greenhouse_unit.py` - tau_sat_s field; two inner fluxes routed through linear_exchange; new import

## Decisions Made
None beyond the locked decisions — followed the plan. (Single-line `linear_exchange` call formatting was chosen to match the plan artifact and the acceptance-criteria grep exactly.)

## Deviations from Plan

None - plan executed exactly as written.

## Issues Encountered
None.

## User Setup Required
None - no external service configuration required.

## Next Phase Readiness
- The explicit path is now the proven `linear_exchange` caller; Plan 03's IVP derivative can mirror the exact same call so the two solvers cannot drift.
- `tau_sat_s` is available on the parameters for Plan 03's `saturation_relaxation_flux` sink.

---
*Phase: 02-nine-state-derivative-extension*
*Completed: 2026-06-18*
