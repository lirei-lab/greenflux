---
phase: 02-nine-state-derivative-extension
plan: 04
subsystem: testing
tags: [tests, acceptance, nine-state, smooth-sink, clip-count, parity]

# Dependency graph
requires:
  - phase: 02-nine-state-derivative-extension
    provides: "nine-state IVP derivative + clip counts (Plan 03); shared primitives + tau_sat_s (Plans 01-02)"
provides:
  - "Phase-2 acceptance tests proving nine-state names, node tendencies, smooth sink, and zero clip counts"
  - "Guard tests removed; parity test updated to the nine-state contract"
  - "Full suite green (SC-5 phase gate)"
affects: [phase-3-parity]

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "Isolate the saturation sink in tests via a tau_sat_s difference so non-sink terms cancel"
    - "Verify C0 continuity behaviorally (linear-in-excess), not by source-grepping"

key-files:
  created: []
  modified:
    - tests/test_greenhouse_unit_ode.py

key-decisions:
  - "Smooth-sink tests isolate the sink with two units differing only in tau_sat_s, so the vp-dependent ventilation/condensation terms cancel and the difference is purely the sink"
  - "The parity test (test_full_state_derivatives_match_short_fixed_step_increment) was updated to enable both nodes with differing node-state values, strengthening it to cover full nine-state parity rather than skipping the placeholder slots"

patterns-established:
  - "Pattern: the test suite is the executable specification of the nine-state physics (SC-1..SC-5)"

requirements-completed: [DERIV-01, DERIV-02, DERIV-03, DERIV-04, DERIV-05]

# Metrics
duration: 12 min
completed: 2026-06-18
---

# Phase 2 Plan 4: Nine-State Acceptance Tests Summary

**Replaced the Phase-1 `NotImplementedError` guard tests with Phase-2 acceptance tests (nine-state names + pack/unpack round-trip, non-zero node tendencies, smooth-sink magnitude/continuity, zero clip counts) and updated the explicit-vs-IVP parity test to the nine-state contract — leaving the full suite green (441 passed, 1 skipped), the SC-5 phase gate.**

## Performance

- **Duration:** ~12 min
- **Started:** 2026-06-18T15:56:00Z
- **Completed:** 2026-06-18T16:08:00Z
- **Tasks:** 2
- **Files modified:** 1 (test-only)

## Accomplishments
- Removed the four `NotImplementedError` guard tests + the message test; renamed the default-flags test to `test_default_flags_run_proceeds`.
- Added seven acceptance tests mapping to the phase success criteria:
  - SC-1: `test_climate_state_names_has_nine_entries`, `test_climate_pack_unpack_round_trips_node_states`
  - SC-2: `test_thermal_mass_node_contributes_non_zero_tendency`, `test_moisture_buffer_node_contributes_non_zero_tendency`
  - SC-3: `test_vapour_tendency_includes_smooth_saturation_sink`, `test_no_hard_min_in_derivative_for_supersaturation`
  - SC-4: `test_ivp_result_exposes_clip_count_zero_on_smooth_window`
- Updated the parity test `test_full_state_derivatives_match_short_fixed_step_increment` to the nine-state contract (both nodes enabled, node states differing from air) — confirmed all nine indices match.
- Full suite green: 441 passed, 1 skipped. No `NotImplementedError` expectation remains; no production code touched.

## Task Commits

1. **Task 1: replace guard tests with nine-state acceptance tests** - `bfa43b5` (test)
2. **Task 2: confirm full suite green** - verification step (no separate commit; covered by `bfa43b5`)

**Plan metadata:** committed with this SUMMARY (docs)

## Files Created/Modified
- `tests/test_greenhouse_unit_ode.py` - guard tests removed; seven acceptance tests added; parity test updated to nine states; smooth-sink imports added

## Decisions Made
- Isolated the saturation sink in tests using two units differing only in `tau_sat_s`, so vp-dependent ventilation/condensation terms cancel and the measured difference is purely the sink — a robust alternative to subtracting two different-vp states (whose non-sink terms would also differ).
- Strengthened the parity test to enable both nodes (rather than skipping the placeholder slots), so explicit↔IVP parity now covers all nine states.

## Deviations from Plan

None - plan executed as written. (The parity-test update in Task 2 was explicitly anticipated by the plan: "apply only the minimal mechanical test update needed to reflect the new nine-state contract"; the only diverging index after Plan 03 was the disabled-node placeholder slot, resolved by enabling the nodes.)

## Issues Encountered
None. The single non-guard test that turned red after Plan 03 (`test_full_state_derivatives_match_short_fixed_step_increment`, index-7 placeholder artifact, documented in 02-03-SUMMARY) was resolved here as planned.

## User Setup Required
None - no external service configuration required.

## Next Phase Readiness
- All five Phase-2 success criteria (SC-1..SC-5) are backed by passing automated tests.
- The adaptive IVP path now integrates the full greenhouse physics and is ready for Phase 3 parity verification (PAR-01..04).

---
*Phase: 02-nine-state-derivative-extension*
*Completed: 2026-06-18*
