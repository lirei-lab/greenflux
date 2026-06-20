---
phase: 04-replay-and-project-run-wiring
plan: 03
subsystem: analysis
tags: [ivp, solve_ivp, greenlight-replay, co2-controller, input-schedule-closure, metrics-parity, tdd]

# Dependency graph
requires:
  - phase: 04-replay-and-project-run-wiring
    provides: "Shared CO2 dose helper _co2_setpoint_dose_mg_m2_s (04-01) + moisture_buffer_clipping_event_count on GreenhouseUnitIVPResult (04-02)"
  - phase: 03-parity-harness
    provides: "Parity-verified full nine-state IVP derivative + per-interval solve_ivp gold-standard shape (D-02)"
provides:
  - "ivp_options: ScipyIVPOptions | None = None on simulate_greenlight_open_loop (per-interval IVP replay driver, WIRE-01)"
  - "CO2 setpoint controller wired into the (time_s, state) input-schedule closure via the shared dose helper (WIRE-02)"
  - "IVP per-interval solve statuses + accumulated clip-event counts surfaced on GreenLightValidationResult"
affects: [04-04-project-run-wiring, 05-recalibration]

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "Shared per-interval (time_s, state) input-schedule closure feeds BOTH the explicit substep loop and the IVP solver — single forcing+dose source so the paths cannot drift"
    - "Per-interval solve_ivp with max_step_s = dt_s (D-02 gold-standard shape); interval-end state recomputed through one diagnostic unit.step -> _sample_from_state -> _metrics for identical-format metrics (SC-1)"

key-files:
  created: []
  modified:
    - src/greenflux/analysis/greenlight_validation.py
    - tests/test_greenlight_validation.py

key-decisions:
  - "Extracted the per-interval forcing+dose into ONE local closure _interval_inputs(time_s, state); the explicit substep loop now calls it too — guarantees byte-for-byte explicit-path equivalence and a single dose call site"
  - "Scalar atol used on the full-state path (Pitfall 5); full-state simulate_greenhouse_unit_ivp, never the climate-only entry (Pitfall 4)"
  - "IVP diagnostics surfaced as default-valued fields appended to the frozen GreenLightValidationResult so all existing positional/keyword construction stays valid"

patterns-established:
  - "Replay IVP option: per-interval solve_ivp + shared input-schedule closure; ivp_options=None preserves the deterministic explicit dataset generator"

requirements-completed: [WIRE-01, WIRE-02]

# Metrics
duration: ~25 min
completed: 2026-06-20
---

# Phase 4 Plan 03: IVP Replay Option on simulate_greenlight_open_loop Summary

**Added an `ivp_options` parameter that integrates each GreenLight record interval through the full nine-state adaptive solver (one `solve_ivp` per interval, `max_step_s = dt_s`), with the CO2 setpoint controller running in a shared `(time_s, state)` input-schedule closure via the single-source dose helper, returning metrics in the IDENTICAL format as the fixed-step path while leaving the explicit dataset generator byte-for-byte unchanged (WIRE-01 / WIRE-02).**

## Performance

- **Duration:** ~25 min
- **Tasks:** 1 (TDD: RED + GREEN; no separate refactor commit needed)
- **Files modified:** 2

## Accomplishments
- Added `ivp_options: ScipyIVPOptions | None = None` to `simulate_greenlight_open_loop`. When `None` (default), the existing explicit substep loop runs unchanged (Pitfall 6 — the deterministic dataset generator is untouched).
- Extracted the per-interval forcing + CO2-dose computation into one local closure `_interval_inputs(time_s, current_state)` shared by BOTH paths. It calls the Plan-01 single-source helper `_co2_setpoint_dose_mg_m2_s` using the LIVE `state.co2_mg_m3` the integrator passes in — continuous and open-loop to the derivative, set in the input schedule, never inside `_greenhouse_unit_derivative_context` (WIRE-02 / D-01).
- When `ivp_options` is set, the per-record loop runs ONE `simulate_greenhouse_unit_ivp` (FULL state, Pitfall 4) per interval with `start_s=record.time_s, stop_s=next_record.time_s, t_eval_s=(next_record.time_s,), options=replace(ivp_options, max_step_s=dt_s)` (D-02), threading `state = ivp.final_state`.
- Reconstructed interval fluxes via one diagnostic `unit.step(prev_state, inputs, dt_s, time_s)` (builder.py pattern) so `_sample_from_state` is called unchanged and `_metrics` yields the identical `{air_temperature_c, relative_humidity_percent, vapour_pressure_pa, co2_ppm}` dict at one-sample-per-record cadence (SC-1).
- Accumulated the four `*_clipping_event_count` values (incl. the Plan-02 moisture-buffer count) and the per-interval `solve_ivp` statuses, surfaced as default-valued fields on `GreenLightValidationResult` so the SC-2 test can assert `status != -1`.
- Added five tests: metrics-format equality (HPS + LED, SC-1), `ivp_options=None` explicit-path equivalence (Pitfall 6), dosing-window `status != -1` + no sub-300 s CO2 oscillation (SC-2), the input-schedule-closure single-source-dose source assertion, and the full-state-entry (not climate-only) assertion.

## Task Commits

TDD task (RED -> GREEN):

1. **Task 1 (RED): failing tests for the IVP replay option** - `748994c` (test)
2. **Task 1 (GREEN): per-interval IVP driver + shared closure + diagnostics** - `82c0a8c` (feat)

**Plan metadata:** (docs commit — this summary + STATE/ROADMAP)

## Files Created/Modified
- `src/greenflux/analysis/greenlight_validation.py` - New module-level imports (`ScipyIVPOptions`, `simulate_greenhouse_unit_ivp`); five default-valued IVP-diagnostics fields on `GreenLightValidationResult`; `ivp_options` parameter; the shared `_interval_inputs` closure; the per-interval IVP branch + explicit branch; accumulators surfaced on the result.
- `tests/test_greenlight_validation.py` - New `GreenLightOpenLoopIVPTest` class (5 tests) covering SC-1, SC-2, Pitfall 4, Pitfall 6, and the input-schedule single-source-dose invariant.

## Decisions Made
- The forcing + dose logic is computed in ONE closure shared by both paths (rather than duplicating the dosing branch into the IVP path). This both guarantees explicit-path byte-for-byte equivalence and keeps the dose a single call site — directly serving the "diverging fixed-step/IVP physics" anti-pattern guard.
- Used scalar `atol` from `ivp_options` on the full-state path (Pitfall 5: a 9-length climate-only vector raises on the full state). The unused `greenhouse_unit_state_names` import the plan mentioned for vector sizing was therefore omitted (kept ruff F-rules clean).
- IVP diagnostics are appended as default-valued frozen-dataclass fields (`ivp_solve_statuses=()`, four `ivp_*_clipping_event_count=0`) so every existing `GreenLightValidationResult(...)` construction stays valid and the explicit path reports empty/zero.

## Deviations from Plan

**1. [Rule 1 - Test correctness] Adjusted the single-source-dose source assertion to match the shared-closure structure**
- **Found during:** Task 1 GREEN (the RED test split source on `"ivp_options is not None"` and expected the dose call to live textually after that branch).
- **Issue:** The chosen implementation defines the shared `_interval_inputs` closure (which contains the dose call) BEFORE the `if ivp_options is not None:` branch, so the original textual assertion was structurally wrong even though the invariant (dose in the input schedule used by the IVP solver) holds.
- **Fix:** The test now asserts the IVP branch passes `input_schedule=_interval_inputs` to `simulate_greenhouse_unit_ivp` and that the `_interval_inputs` closure body calls `_co2_setpoint_dose_mg_m2_s` — verifying the real invariant (controller in the input schedule, single source) without over-constraining code layout.
- **Files modified:** tests/test_greenlight_validation.py
- **Commit:** `82c0a8c`

## Issues Encountered
None blocking. The 72 h `slow` parity tests were deselected as designed; the non-slow parity gate (`tests/test_ivp_parity.py -m "not slow"`) stays green.

## Known Stubs
None — the IVP replay path is fully wired and exercised on HPS + LED.

## User Setup Required
None.

## Next Phase Readiness
- WIRE-01 / WIRE-02 are complete on the replay path. Plan 04-04 (project-run wiring) can proceed independently: the moisture-buffer clip field (04-02) and the per-interval clip accumulation pattern demonstrated here feed the `numerical_diagnostics` routing and CSV buffer columns.
- The Phase-3 parity gate (`tests/test_ivp_parity.py -m "not slow"`) and the architecture import-graph test remain green (45 passed).

## Threat Flags

None — no new network/auth/deserialization surface; `ivp_options` numeric validation is handled by `ScipyIVPOptions.__post_init__`, and the SC-2 `status != -1` assertion catches integration failures (T-04-03 mitigated as planned).

## Self-Check: PASSED
- `src/greenflux/analysis/greenlight_validation.py` contains `ivp_options` and `simulate_greenhouse_unit_ivp(` — FOUND
- `tests/test_greenlight_validation.py` contains `GreenLightOpenLoopIVPTest` — FOUND
- Commit `748994c` (RED test) — FOUND
- Commit `82c0a8c` (GREEN feat) — FOUND
- `tests/test_greenlight_validation.py tests/test_ivp_parity.py tests/test_architecture.py -m "not slow"` — 45 passed

---
*Phase: 04-replay-and-project-run-wiring*
*Completed: 2026-06-20*
