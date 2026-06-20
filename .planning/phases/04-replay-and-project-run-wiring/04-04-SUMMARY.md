---
phase: 04-replay-and-project-run-wiring
plan: 04
subsystem: projects
tags: [project-run, ivp, csv-writer, numerical-diagnostics, clipping, wire-03, wire-04]

# Dependency graph
requires:
  - phase: 04-replay-and-project-run-wiring
    plan: 02
    provides: moisture_buffer_clipping_event_count on GreenhouseUnitIVPResult (index-8 post-hoc clip count)
  - phase: 03-parity-harness
    provides: parity gate that must stay green (additive diagnostics/CSV changes do not perturb physics)
provides:
  - clip_event_counts sub-dict on the IVP SimulationResult.diagnostics (vapour_pressure/co2/local_co2/moisture_buffer)
  - two new shared timeseries CSV columns for both solvers (thermal_mass_temperature_k, moisture_buffer_vapour_pressure_pa)
  - four bare numerical_diagnostics keys (vapour_pressure_clipping_pa, vapour_pressure_supersaturation_clipping_pa, co2_clipping_mg_m3, moisture_buffer_clipping_pa) always present as integer event counts, sourced per solver
affects: [WIRE-03, WIRE-04, project-run-ivp, timeseries-csv-schema]

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "IVP clip counts routed from the per-interval accumulator into SimulationResult.diagnostics['clip_event_counts'] (D-03), not the recomputed diagnostic unit.step"
    - "Additive diagnostics keys: four bare WIRE-04 keys added alongside the existing *_event_count/*_total/*_max keys (back-compat)"
    - "Shared CSV writer -> both solvers get the same schema (D-06); None-guarded blank when a node is disabled"

key-files:
  created: []
  modified:
    - src/greenflux/projects/builder.py
    - src/greenflux/projects/runs.py
    - tests/test_projects.py

key-decisions:
  - "The four bare keys carry integer clip-event COUNTS, not magnitudes (A1: zero counts valid); the _pa/_mg_m3 suffix names the physical quantity whose clips are counted"
  - "Branch the aggregator on the presence of result.diagnostics['clip_event_counts'] (IVP path) vs deriving from record.step.fluxes (fixed path) -- no separate solver flag needed (D-03)"
  - "supersaturation bare key stays the honest hard-clip count (~0 on IVP) on both paths, never the relaxation-sink integral (D-05)"
  - "moisture_buffer_clipping_pa is explicit 0 on the fixed path (no fixed-path moisture-buffer clip source), never absent"

patterns-established:
  - "WIRE-04 contract: numerical_diagnostics always emits all four bare keys with explicit numeric values for BOTH solvers"

requirements-completed: [WIRE-03, WIRE-04]

# Metrics
duration: ~9min
completed: 2026-06-20
---

# Phase 4 Plan 04: Project-Run Wiring (CSV Buffer Columns + Four Bare Diagnostics Keys) Summary

**Wired the project-run path so `--solver ivp` writes the two buffer-state CSV columns (both solvers) and the summary always emits the four bare `numerical_diagnostics` keys as integer clip-event counts, sourced from the per-interval IVP accumulator on the IVP path (D-03) and from fluxes on the fixed path — completing WIRE-03/WIRE-04 with the Phase-3 parity gate still green.**

## Performance

- **Duration:** ~9 min
- **Completed:** 2026-06-20
- **Tasks:** 2 (both TDD: RED + GREEN)
- **Files modified:** 3

## Accomplishments

- **builder.py (D-03):** the IVP `SimulationResult.diagnostics` now carries a `clip_event_counts` sub-dict (`vapour_pressure`, `co2`, `local_co2`, `moisture_buffer`) threaded from the per-interval `GreenhouseUnitIVPResult` accumulator. Previously only `solver_diagnostics` was forwarded and the clip counts were dropped (Pitfall 2).
- **runs.py CSV writer (D-06):** the shared `_write_greenhouse_unit_timeseries` appends `thermal_mass_temperature_k` and `moisture_buffer_vapour_pressure_pa` to the header and each row for BOTH solvers, None-guarded blank when a node is disabled. The schema is stable regardless of `--solver`.
- **runs.py diagnostics aggregator (WIRE-04 / D-03 / D-05):** `_greenhouse_unit_numerical_diagnostics` now always emits the four bare keys `vapour_pressure_clipping_pa`, `vapour_pressure_supersaturation_clipping_pa`, `co2_clipping_mg_m3`, `moisture_buffer_clipping_pa` as integer event counts. On the IVP path the counts come from `result.diagnostics['clip_event_counts']`; on the fixed path they are derived from `record.step.fluxes` (with `moisture_buffer_clipping_pa = 0`). The supersaturation bare key is the honest hard-clip count, never the sink integral. All existing `*_event_count`/`*_total`/`*_max` keys are preserved.
- The Phase-3 IVP parity gate stays green — the changes are additive diagnostics/CSV wiring and do not touch the integrated physics.

## Task Commits

1. **Task 1 (RED):** failing tests for IVP `clip_event_counts` + two buffer CSV columns — `cb9d048` (test)
2. **Task 1 (GREEN):** thread IVP clip counts into diagnostics + add two buffer CSV columns — `1a4b7e2` (feat)
3. **Task 2 (RED):** failing tests for the four bare `numerical_diagnostics` keys — `45a154b` (test)
4. **Task 2 (GREEN):** emit the four bare keys sourced per solver — `1b9e357` (feat)

**Plan metadata:** docs commit — this summary + STATE/ROADMAP.

## Files Created/Modified

- `src/greenflux/projects/builder.py` — `_greenhouse_unit_ivp_to_simulation_result` call site now passes a `clip_event_counts` sub-dict in the IVP `diagnostics` (D-03).
- `src/greenflux/projects/runs.py` — two new shared CSV columns (header + None-guarded rows); `_greenhouse_unit_numerical_diagnostics` adds the four bare keys, branching IVP-accumulator vs fixed-path-fluxes on `clip_event_counts` presence.
- `tests/test_projects.py` — `_project_with_buffer_nodes` helper; tests for the IVP `clip_event_counts` sub-dict, both-solver buffer-column presence/population, the four bare keys on the IVP summary (with accumulator-equality check) and on the fixed summary.

## Decisions Made

- None beyond the plan. Followed D-03 (accumulator-sourced IVP counts), D-05 (supersaturation = hard-clip count, not sink integral), D-06 (shared writer, both solvers), and A1 (the four bare keys are integer event counts) exactly. The branch signal is the presence of the `clip_event_counts` sub-dict, so no separate solver flag was plumbed.

## Deviations from Plan

None - plan executed exactly as written.

## Issues Encountered

None. The `_project()` test fixture leaves both buffer nodes disabled by default; a `_project_with_buffer_nodes` helper enables `thermal_mass_node_enabled` / `moisture_buffer_node_enabled` via `CropDefinition` so the new columns and the moisture-buffer accumulator are exercised meaningfully under `--solver ivp` (resolving the 04-CONTEXT "Claude's Discretion" item on enabling the nodes for the acceptance run).

## Known Stubs

None. The four bare keys are always populated with explicit numeric counts (zero valid, absent never); no placeholder/empty data flows to the summary.

## User Setup Required

None - no external service configuration required.

## Next Phase Readiness

- WIRE-03 and WIRE-04 are complete; Phase 4 is finished. `project-run --solver ivp` writes a stable CSV schema (both buffer columns) and a complete, correctly-sourced `numerical_diagnostics` contract.
- The Phase-3 parity gate (`tests/test_ivp_parity.py -m "not slow"`) and the full `tests/test_projects.py` are green.
- Phase 5 (CAL-01…04, recalibration + IVP default-promotion) can begin — gated on the parity suite staying green. The optional D-05 sink-integral diagnostic remains the natural feeder for the Phase-5 accuracy audit (deferred, not required here).

## Self-Check: PASSED

- FOUND: src/greenflux/projects/builder.py (clip_event_counts threaded into IVP diagnostics)
- FOUND: src/greenflux/projects/runs.py (two CSV columns + four bare keys)
- FOUND: tests/test_projects.py (_project_with_buffer_nodes + new tests)
- FOUND commit: cb9d048 (Task 1 test RED)
- FOUND commit: 1a4b7e2 (Task 1 feat GREEN)
- FOUND commit: 45a154b (Task 2 test RED)
- FOUND commit: 1b9e357 (Task 2 feat GREEN)
- test_projects.py: 33 passed; test_ivp_parity.py -m "not slow": 6 passed

---
*Phase: 04-replay-and-project-run-wiring*
*Completed: 2026-06-20*
