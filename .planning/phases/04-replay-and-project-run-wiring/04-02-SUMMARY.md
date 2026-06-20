---
phase: 04-replay-and-project-run-wiring
plan: 02
subsystem: systems
tags: [ivp, solve_ivp, scipy, clipping-diagnostics, moisture-buffer, ode]

# Dependency graph
requires:
  - phase: 02-nine-state-derivative-extension
    provides: nine-state climate vector (index 8 moisture_buffer_vapour_pressure_pa) + post-hoc clip-count pattern
  - phase: 03-parity-harness
    provides: parity gate that must stay green (zero clip counts on smooth windows)
provides:
  - moisture_buffer_clipping_event_count field on GreenhouseUnitClimateIVPResult and GreenhouseUnitIVPResult
  - _climate_clip_event_counts now returns a 4-tuple (adds the index-8 moisture-buffer count)
  - unpack_greenhouse_unit_climate_state floors index 8 at the reported output point
affects: [04-04-project-run-wiring, WIRE-04, moisture_buffer_clipping_pa]

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "Post-hoc clip counting via np.count_nonzero(raw_states[i] < 0.0) — no derivative clamp, no mutable accumulator (DERIV-05)"
    - "Frozen-dataclass extension by adding a default-0 field (never mutate)"

key-files:
  created: []
  modified:
    - src/greenflux/systems/greenhouse_unit_ode.py
    - tests/test_greenhouse_unit_ode.py

key-decisions:
  - "Index 8 (a vapour pressure, physically non-negative) is floored at output and counted; index 7 (a temperature) stays unfloored and uncounted (D-04)"
  - "The new count is computed post-hoc from raw solve_ivp output, preserving unpack_* purity (no derivative clamp, no mutable accumulator — DERIV-05)"

patterns-established:
  - "WIRE-04 source field: moisture_buffer_clipping_event_count is the ODE-layer source Plan 04 routes into the moisture_buffer_clipping_pa summary key"

requirements-completed: [WIRE-04]

# Metrics
duration: ~12min
completed: 2026-06-20
---

# Phase 4 Plan 02: Moisture-Buffer (Index 8) IVP Clip Count Summary

**Added a post-hoc `moisture_buffer_clipping_event_count` to both IVP result dataclasses, floored state index 8 at output, and kept the Phase-3 parity gate green — supplying the ODE-layer source for WIRE-04's `moisture_buffer_clipping_pa` diagnostic.**

## Performance

- **Duration:** ~12 min
- **Completed:** 2026-06-20
- **Tasks:** 1 (TDD: RED + GREEN)
- **Files modified:** 2

## Accomplishments
- Extended `_climate_clip_event_counts` from a 3-tuple to a 4-tuple, appending `int(np.count_nonzero(raw_states[8] < 0.0))` for `moisture_buffer_vapour_pressure_pa` — matching the existing post-hoc form for indices 1–3.
- Floored index 8 to `max(0.0, values[8])` in `unpack_greenhouse_unit_climate_state` at the reported output point; index 7 (`thermal_mass_temperature_k`, a temperature) remains unfloored.
- Surfaced a default-0 `moisture_buffer_clipping_event_count` field on `GreenhouseUnitClimateIVPResult` and `GreenhouseUnitIVPResult`, threaded from both IVP entry points.
- Phase-3 parity gate stays green (clip counts remain zero on the smooth parity windows).

## Task Commits

TDD task (RED → GREEN; no refactor needed — implementation was minimal):

1. **Task 1 (RED): failing tests for moisture-buffer index-8 clip count** - `1a48cc2` (test)
2. **Task 1 (GREEN): moisture-buffer non-negativity clip count on IVP path** - `1fcbdda` (feat)

**Plan metadata:** (docs commit — this summary + STATE/ROADMAP)

## Files Created/Modified
- `src/greenflux/systems/greenhouse_unit_ode.py` - 4-tuple counter (index 8), index-8 floor at output, new field on both IVP result dataclasses, threaded from both `simulate_greenhouse_unit_*ivp` entry points.
- `tests/test_greenhouse_unit_ode.py` - smooth-window assertion extended for the new count on both full-state and climate-only results; focused unit tests for the 4-tuple counter and the index-8 output floor.

## Decisions Made
- None beyond the plan. Followed D-04 / DERIV-05 exactly: post-hoc count, output-only floor, no derivative clamp, no mutable accumulator.

## Deviations from Plan

None - plan executed exactly as written.

## Issues Encountered
None. The private helper `_climate_clip_event_counts` is not exported in `__all__`, so the focused test imports it directly from `greenflux.systems.greenhouse_unit_ode` (the defining module) — consistent with testing an internal post-hoc helper.

## User Setup Required
None - no external service configuration required.

## Next Phase Readiness
- WIRE-04 source field is in place. Plan 04-04 can now route `GreenhouseUnitIVPResult.moisture_buffer_clipping_event_count` from the per-interval IVP accumulator into the `moisture_buffer_clipping_pa` summary key (D-03/D-04).
- No blockers. Parity gate (`tests/test_ivp_parity.py -m "not slow"`) and the full `tests/test_greenhouse_unit_ode.py` are green.

## Self-Check: PASSED

- FOUND: src/greenflux/systems/greenhouse_unit_ode.py (moisture_buffer_clipping_event_count present)
- FOUND: tests/test_greenhouse_unit_ode.py (new tests present)
- FOUND commit: 1a48cc2 (test RED)
- FOUND commit: 1fcbdda (feat GREEN)

---
*Phase: 04-replay-and-project-run-wiring*
*Completed: 2026-06-20*
