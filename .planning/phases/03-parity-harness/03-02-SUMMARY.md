---
phase: 03-parity-harness
plan: 02
subsystem: testing
tags: [parity, ivp, pytest, unittest, gold-standard, greenlight]

# Dependency graph
requires:
  - phase: 03-parity-harness (plan 01)
    provides: parity-harness helpers (_dual_paths, _pinned_window, _max_state_deviations, _assert_non_clipping, _climate_stepper) + PINNED_WINDOWS
provides:
  - tests/test_ivp_parity.py — IVPParityTest with 24 h per-state parity (PAR-01), zero-clip/conservation (PAR-03), and a slow gold-standard convergence proof
affects: [03-03]

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "Thin assertion layer over the plan-01 harness; shared closure feeds both paths"
    - "Max-deviation-per-named-field assertion == every-point-within-tolerance"

key-files:
  created:
    - tests/test_ivp_parity.py
  modified: []

key-decisions:
  - "Assert the max per-field deviation <= tolerance (equivalent to every t_eval point within tolerance) for a clear failure message naming field + worst time"
  - "Convergence proof uses the crop-fixed gold standard at 150/300/600 substeps from the ONE shared closure"

patterns-established:
  - "24 h windows are the fast default gate; convergence proof is slow-marked"

requirements-completed: [PAR-01, PAR-03]

# Metrics
duration: ~20min
completed: 2026-06-19
---

# Phase 3 Plan 2: 24 h Parity Gate Summary

**`IVPParityTest`: 24 h nine-state IVP-vs-explicit parity within the locked per-state tolerances on HPS and LED, zero clip/conservation on both paths, and a slow gold-standard convergence proof.**

## Performance

- **Duration:** ~20 min
- **Completed:** 2026-06-19
- **Tasks:** 3
- **Files modified:** 1 (created)

## Accomplishments
- `test_parity_24h_hps` / `test_parity_24h_led` (PAR-01): per-named-field max-abs-deviation over the full 24 h trajectory within `TOL_24H` (air 0.05 K, vapour 5 Pa, CO2 5 mg/m3, thermal-mass 0.1 K, moisture-buffer 5 Pa). Actual worst deviations are far inside (e.g. HPS co2 0.22, vapour 0.39).
- `test_zero_clip_24h_hps` / `test_zero_clip_24h_led` (PAR-03): IVP clip-event counts and explicit `*_clipping_*` flux sums all zero on both paths.
- `test_gold_standard_is_converged` (`@pytest.mark.slow`): 150/300/600 substep refinement on the 24 h HPS window proves the 300-substep crop-fixed gold standard is on the converged plateau (`|600-300| <= 0.2*tol`, monotone refinement).
- Data guard skips only when `data/raw/greenlight_led_hps` is absent; the slow gate is never default-excluded.

## Task Commits

1. **Tasks 1-3: 24 h parity + zero-clip + convergence** - `fd65665` (test)

_The three tasks were authored as one cohesive new file and committed together; each task is an independent test method._

## Files Created/Modified
- `tests/test_ivp_parity.py` - `IVPParityTest` (24 h parity, zero-clip, convergence proof).

## Decisions Made
- Asserting the max per-field deviation `<= tol` is equivalent to asserting every t_eval point is within tol, and yields a clear message naming the field and worst time — so `_run_parity` uses `_max_state_deviations` rather than a redundant per-point loop.

## Deviations from Plan

None - plan executed as written. (The crop-fixed gold standard and no-external-sink forcing were established in plan 01; this plan consumes the harness as-is.)

## Issues Encountered
None.

## User Setup Required
None.

## Next Phase Readiness
- 24 h fast gate green on both installations; full fast suite green (445 passed, 1 pre-existing skip, 1 slow deselected).
- Ready for plan 03 (72 h slow gate + PAR-04 saturation-sink audit), which extends the same file.

---
*Phase: 03-parity-harness*
*Completed: 2026-06-19*
