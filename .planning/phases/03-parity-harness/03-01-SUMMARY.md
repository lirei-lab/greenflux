---
phase: 03-parity-harness
plan: 01
subsystem: testing
tags: [parity, ivp, scipy, gold-standard, greenlight, pytest, numpy]

# Dependency graph
requires:
  - phase: 02-nine-state-derivative-extension
    provides: nine-state climate IVP derivative (simulate_greenhouse_unit_climate_ivp), clip-event counts, saturation_relaxation_flux
provides:
  - tests/_parity_harness.py — single (installation->records) loader, ONE shared forcing closure, crop-fixed fine-step gold standard, 9-state IVP runner, per-named-field comparison, non-clipping guard, PINNED_WINDOWS
  - pyproject.toml [tool.pytest.ini_options] registering the `slow` marker
affects: [03-02, 03-03]

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "One shared per-interval forcing closure fed to BOTH integration paths (D-02)"
    - "Crop-fixed climate stepper as the gold standard, matching the climate-only IVP"
    - "Offline-pinned windows + runtime non-clipping smoothness guard (D-06)"

key-files:
  created:
    - tests/_parity_harness.py
  modified:
    - pyproject.toml

key-decisions:
  - "Gold standard holds the crop fixed (climate-only) to match the climate-only IVP; the full unit.step evolves the crop and broke parity"
  - "Forcing uses no external condensation sink — the unit's internal dynamic condensation governs moisture (else over-dry, no PAR-04 supersaturation)"
  - "Pinned windows confirmed at dt=1 (coarse dt=300 over-reports supersaturation via Euler overshoot)"

patterns-established:
  - "Shared-closure dual-path parity harness with named-field comparison"
  - "First [tool.pytest.ini_options] block; slow marker never default-excluded"

requirements-completed: [PAR-01]

# Metrics
duration: ~3h
completed: 2026-06-19
---

# Phase 3 Plan 1: Parity Harness Machinery Summary

**Shared IVP-vs-explicit parity spine: single record loader, one shared forcing closure, a crop-fixed fine-step gold standard, the nine-state climate IVP runner, named-field comparison, the non-clipping guard, and offline-pinned smooth/high-humidity windows for HPS and LED.**

## Performance

- **Duration:** ~3h (most of it offline window discovery + diagnosing two harness correctness issues)
- **Completed:** 2026-06-19
- **Tasks:** 3
- **Files modified:** 2 (1 created, 1 modified)

## Accomplishments
- `tests/_parity_harness.py`: `_load_records` (single owner of installation→records, D-02), `_window_records` (records-in, asserts the 300 s grid), `_initial_state` (seeds the nine-state nodes), `_shared_schedule` (ONE piecewise-constant forcing closure fed to both paths, D-04), `_climate_stepper`/`_gold_standard` (crop-fixed fine-step explicit reference at dt = interval/300), `_run_ivp` (9-state climate IVP, rtol 1e-8, atol 1e-10 9-vector), `_gold_state_at` (O(1) grid accessor), `_max_state_deviations` (per-named-field, Landmine 3), `_assert_non_clipping` (D-06 guard / PAR-03 reader), `_dual_paths` (shared construction site for plans 02/03).
- `PINNED_WINDOWS` for HPS and LED — smooth 24 h / 72 h and high-humidity — discovered offline against the crop-fixed gold standard and confirmed at dt=1, each with provenance.
- `pyproject.toml`: first `[tool.pytest.ini_options]` block registering the `slow` marker (never default-excluded).
- Verified at dt=1: smooth windows are clip-free with IVP-vs-gold deviations far inside the locked tolerances (HPS 72 h: air 2.0e-3 K, vapour 0.39 Pa, CO2 0.39 mg/m3, thermal-mass 5.6e-5 K, moisture-buffer 0.02 Pa); high-humidity windows supersaturate (HPS ≈45 Pa, LED ≈5292 Pa) for PAR-04.

## Task Commits

1. **Task 1: Register the `slow` pytest marker** - `d55d342` (chore)
2. **Task 2: Shared-closure / dual-path harness helpers** - `9098421` (feat)
3. **Task 3: Pin windows + gold-standard / forcing corrections** - `35b0c72` (feat)

## Files Created/Modified
- `tests/_parity_harness.py` - The full parity harness spine + PINNED_WINDOWS.
- `pyproject.toml` - `[tool.pytest.ini_options]` markers (`slow`).

## Decisions Made
- **Crop-fixed gold standard.** The climate-only IVP holds the crop at the initial template; the gold standard must too, or crop drift diverges the crop-coupled states. Implemented via `_climate_stepper` (advance climate via `unit.step`, reset crop each step).
- **No external condensation sink in the forcing.** The committed project.json enables dynamic cover/screen/floor condensation as internal states; an external sink double-counts and over-dries the air, blocking PAR-04 supersaturation.
- **Confirm pins at dt=1.** Coarse dt=300 screening over-reports supersaturation (single-Euler-step overshoot), so each pin was re-confirmed at the gold-standard sub-step.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Gold standard evolved the crop, breaking parity on crop-coupled states**
- **Found during:** Task 3 (validating pinned windows at dt=1)
- **Issue:** The plan's `_gold_standard` used `simulate_fixed_step(unit, ...)`, i.e. `unit.step`, which advances the staged crop every step. The climate-only IVP (`simulate_greenhouse_unit_climate_ivp`) holds the crop fixed at the initial template. The evolving-crop photosynthesis/transpiration drifted CO2 (~285 mg/m3) and vapour (~29 Pa) at 24 h — far outside tolerance — even though the per-step climate tendencies match.
- **Fix:** Added `_climate_stepper(unit, fixed_crop)` (advance the nine climate states via `unit.step`, reset crop to the initial template each step) and routed `_gold_standard` through it. Both paths now integrate the same nine-state climate ODE.
- **Verification:** At 24 h on HPS the deviations collapsed from {co2 284, vapour 29, moisture 18} to {co2 0.36, vapour 0.19, moisture 0.02}; confirmed clip-free + in-tolerance on both installations at 24 h and 72 h.
- **Committed in:** `35b0c72`

**2. [Rule 1 - Bug] External condensation sink over-dried the air, preventing PAR-04 supersaturation**
- **Found during:** Task 3 (high-humidity window discovery)
- **Issue:** Mirroring the replay shape literally injected an external `vapour_sink_kg_m2_s` (cover condensation). With the unit's internal dynamic condensation already enabled, this double-counted moisture removal: the air over-dried (vapour pressure hit its non-negativity floor) and NO window supersaturated, so PAR-04 had no valid window.
- **Fix:** Dropped the external sink from `_interval_inputs` (and removed the now-dead `_cover_condensation_kg_m2_s` helper + imports); the unit's internal condensation governs moisture.
- **Verification:** Negative-vapour clips disappeared; high-humidity windows now supersaturate (HPS ≈45 Pa, LED ≈5292 Pa over 24 h) while smooth windows stay clip-free.
- **Committed in:** `35b0c72`

**3. [Rule 3 - Blocking] `_shared_schedule` needs the project, not just the unit**
- **Found during:** Task 2
- **Issue:** The documented signature `_shared_schedule(unit, records)` is insufficient: the per-interval forcing needs the equipment inventory (CO2 dose), installed lighting power, and envelope screen-loss reduction, which live on the project, not `unit.parameters`.
- **Fix:** `_shared_schedule(unit, project, records)`. `_load_unit` already returns `(unit, project)`, so the canonical flow has it to hand.
- **Verification:** Closure builds; the SAME instance reaches both paths.
- **Committed in:** `9098421`

**4. [Rule 2 - Missing Critical] `_initial_state` seeds the nine-state node fields**
- **Found during:** Task 2
- **Issue:** `initial_greenhouse_unit_state` leaves thermal-mass / moisture-buffer / local-CO2 as `None`; the IVP seeds them on pack, so the explicit path disagreed (None vs float) at t=0 on exactly the node states the gate compares.
- **Fix:** `_initial_state` seeds thermal-mass←air, moisture-buffer←vapour, local-CO2←CO2 so both paths start identical.
- **Verification:** t=0 deviation is exactly 0 on all parity fields.
- **Committed in:** `9098421`

---

**Total deviations:** 4 auto-fixed (2 bugs, 1 blocking, 1 missing-critical)
**Impact on plan:** Deviations #1 and #2 were essential correctness fixes the harness itself surfaced — without them the parity gate would be either falsely failing (crop drift) or unable to exercise PAR-04 (no supersaturation). #3/#4 are minor signature/seeding refinements. No scope creep; all changes stay within the harness module + pyproject.

## Issues Encountered
- Coarse dt=300 smoothness screening over-reports supersaturation (single-Euler-step overshoot near saturation), which initially hid the smooth LED 72 h window. Resolved by confirming candidates at the gold-standard sub-step (dt=1): LED `2073600` is clip-free over 72 h at dt=1.
- LED runs humid (maxRH ≈ 0.93), so smooth 72 h spans are rare; the least-humid 3-day span (`2073600`, day 24) was selected and confirmed.

## User Setup Required
None - offline scientific test harness; no external service configuration.

## Next Phase Readiness
- The harness spine and pinned windows are ready; plans 02 (24 h parity + zero-clip + convergence) and 03 (72 h slow gate + PAR-04) are thin assertion layers over these helpers.
- Full suite green (441 passed, 1 pre-existing skip).

---
*Phase: 03-parity-harness*
*Completed: 2026-06-19*
