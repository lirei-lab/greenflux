---
phase: 04-replay-and-project-run-wiring
plan: 01
subsystem: analysis
tags: [co2-controller, setpoint-dosing, greenlight-replay, single-source-of-truth, tdd]

# Dependency graph
requires:
  - phase: 03-parity-harness
    provides: "Validated nine-state IVP derivative + the 'one shared closure feeds both paths' principle (D-02)"
provides:
  - "Module-private pure helper _co2_setpoint_dose_mg_m2_s in analysis/greenlight_validation.py"
  - "Explicit replay substep loop routed through the shared helper (single source of truth for the CO2 dose law)"
affects: [04-03-replay-ivp-option, 04-04-project-run-wiring, 05-recalibration]

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "Single-source CO2 dose helper: one pure kw-only function both the explicit loop and (later) the IVP closure call"
    - "Controller-output floor on an INPUT (not a state-derivative clip) — does not violate the no-silent-max(0.0,…)-in-derivative rule"

key-files:
  created: []
  modified:
    - src/greenflux/analysis/greenlight_validation.py
    - tests/test_greenlight_validation.py

key-decisions:
  - "D-01: extract ONE shared dose helper; explicit loop calls it now, IVP closure (Plan 03) will call the same symbol — paths structurally cannot drift"
  - "Helper kept in-module (Claude's discretion per D-01) — no new import edge, graph stays acyclic"

patterns-established:
  - "CO2 dose single source of truth: _co2_setpoint_dose_mg_m2_s(*, gain, setpoint, current, capacity) -> float"

requirements-completed: [WIRE-02]

# Metrics
duration: ~10 min
completed: 2026-06-20
---

# Phase 4 Plan 01: Shared CO2 Setpoint-Dose Helper Summary

**Extracted the inline CO2 setpoint-dose law into one pure kw-only helper `_co2_setpoint_dose_mg_m2_s` and routed the explicit replay substep loop through it — the single source of truth the Wave-2 IVP closure will share so the two paths cannot drift (WIRE-02 / D-01).**

## Performance

- **Duration:** ~10 min
- **Tasks:** 1 (TDD: RED + GREEN, no REFACTOR needed)
- **Files modified:** 2

## Accomplishments
- Added module-private pure helper `_co2_setpoint_dose_mg_m2_s(*, gain_mg_m2_s_per_ppm, setpoint_co2_ppm, current_co2_mg_m3, capacity_mg_m2_s) -> float` implementing the verbatim dose law: proportional term → `max(0.0, …)` floor → optional capacity clamp.
- Routed the explicit replay substep loop (`greenlight_validation.py` dosing branch) through the helper — behaviour-preserving move (Pitfall 6); the deterministic explicit-path dataset generator is unchanged.
- Added unit tests pinning the dose law, the capacity clamp, the negative-term floor, and a source-level single-source-of-truth assertion (helper is called; the inline three-line law no longer present).

## Task Commits

Each task was committed atomically (TDD):

1. **Task 1 (RED): failing test for the shared helper** - `04f5827` (test)
2. **Task 1 (GREEN): extract helper + route explicit loop** - `8817eca` (feat)

**Plan metadata:** (this commit) (docs: complete plan)

## Files Created/Modified
- `src/greenflux/analysis/greenlight_validation.py` - New `_co2_setpoint_dose_mg_m2_s` pure helper above `simulate_greenlight_open_loop`; explicit dosing branch now calls it instead of the inline 3-line law.
- `tests/test_greenlight_validation.py` - Imports the helper + module; four new tests (law equivalence, capacity clamp, negative floor, single-source source assertion); added `inspect`/`re` imports and `co2_mg_m3_to_ppm` import.

## Decisions Made
- Helper kept **in-module** (per D-01 Claude's discretion) to keep the import graph acyclic with no new edge — confirmed by `tests/test_architecture.py` staying green.
- The `max(0.0, …)` in the helper is a controller-output floor on an INPUT (the injection rate), not a state-derivative clip, so it does not violate the repo's no-silent-`max(0.0,…)`-in-derivative rule. It is never placed inside `_greenhouse_unit_derivative_context` (WIRE-02 locked).

## Deviations from Plan

None - plan executed exactly as written.

## Issues Encountered
None.

## Known Stubs
None - the helper is fully implemented and wired into the explicit path. The second consumer (IVP input-schedule closure) is intentionally deferred to Plan 04-03 by design (D-01 / WIRE-02); the single-source helper exists precisely so that plan can import it with zero risk of a duplicate.

## User Setup Required
None - no external service configuration required.

## Next Phase Readiness
- The shared CO2 dose helper is the single source of truth ready for the Wave-2 IVP replay closure (Plan 04-03) to import and call.
- Explicit replay path metrics are byte-for-byte unchanged (full `tests/test_greenlight_validation.py` + `tests/test_architecture.py` green, 34 passed).
- Phase 3 parity gate untouched.

## Self-Check: PASSED
- `src/greenflux/analysis/greenlight_validation.py` contains `_co2_setpoint_dose_mg_m2_s` — FOUND
- Commit `04f5827` (RED test) — FOUND
- Commit `8817eca` (GREEN feat) — FOUND
- `tests/test_greenlight_validation.py` + `tests/test_architecture.py` — 34 passed

---
*Phase: 04-replay-and-project-run-wiring*
*Completed: 2026-06-20*
