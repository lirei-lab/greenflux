---
phase: 05-recalibration-and-promotion
plan: 02
subsystem: testing
tags: [scipy, solve_ivp, greenlight, drift-gate, calibration, optuna-gate]

# Dependency graph
requires:
  - phase: 05-01
    provides: "greenlight_ivp_drift_check / GreenLightIVPDriftCheck comparator, IVP_DRIFT_RMSE_REL_TOL=1.15, ivp_options seam through validate_greenlight_periods"
provides:
  - "examples/run_ivp_drift_check.py — CAL-02 drift-gate runner over HPS + LED with existing explicit-calibrated params"
  - "outputs/calibration/ivp_drift_check.json — committed per-variable explicit-vs-IVP OOS RMSE ratios + within_115pct per installation"
  - "Real-data drift-gate assertion in tests/test_greenlight_drift.py (skips when artifact absent)"
  - "PASSED go/no-go gate (human-approved) that unblocks Plan 05-03 staged Optuna recalibration"
affects: [05-03, 05-04, recalibration, optuna, ivp-promotion]

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "Drift check structured as a HARD gate (committed artifact + blocking human-verify) before Optuna spends its budget"
    - "Runner reuses the Plan-05-01 comparator; no re-hand-rolled RMSE or replay (diverging-physics anti-pattern avoided)"

key-files:
  created:
    - examples/run_ivp_drift_check.py
    - outputs/calibration/ivp_drift_check.json
  modified:
    - tests/test_greenlight_drift.py
    - .gitignore

key-decisions:
  - "CAL-02 Assumption A1 (115% bound holds) CONFIRMED empirically: max IVP/explicit OOS RMSE ratio is 1.0027 — no systematic derivative bias on either installation"
  - "Drift gate is a go/no-go for 05-03; human approved 'approved' → recalibration unblocked"

patterns-established:
  - "Pattern: pre-recalibration drift gate = committed JSON artifact (within_115pct per installation) + non-zero runner exit on failure + blocking checkpoint reading per-variable ratios"

requirements-completed: [CAL-02]

# Metrics
duration: ~5min (finalization; Task 1 ran in the prior session)
completed: 2026-06-23
---

# Phase 5 Plan 02: CAL-02 Pre-Recalibration Drift Gate Summary

**IVP-with-existing-params OOS RMSE is within 115% of the explicit path on BOTH HPS and LED (max ratio 1.0027) — the drift gate PASSED and human-approved, unblocking staged Optuna recalibration (Plan 05-03).**

## Performance

- **Duration:** ~5 min (finalization; Task 1 executed and committed in the prior session)
- **Completed:** 2026-06-23
- **Tasks:** 2 (Task 1 auto; Task 2 blocking human-verify checkpoint — APPROVED)
- **Files modified:** 4

## Accomplishments

- **Ran the CAL-02 drift comparator over both Bleiswijk installations** with the existing explicit-calibrated `measured_replay` project params, driving the Plan-05-01 `greenlight_ivp_drift_check` (RK45, rtol 1e-6, atol 1e-9; period 1.0 d, stride 8.0 d, ≤14 periods) — no re-implemented RMSE or replay.
- **Committed the per-variable ratio artifact** `outputs/calibration/ivp_drift_check.json` with `explicit_oos_rmse`, `ivp_oos_rmse`, `ratio`, and `within_115pct` for HPS and LED.
- **Confirmed the gate PASSES on both installations** — every per-variable ratio sits between ~0.994 and ~1.003, far inside the 1.15 bound.
- **Human go/no-go checkpoint approved** ("approved") → Plan 05-03 staged Optuna recalibration is unblocked.

## Gate Result (measured)

`within_115pct: true` for BOTH installations. Per-variable IVP/explicit OOS RMSE ratios:

| Variable | HPS ratio | LED ratio |
|----------|-----------|-----------|
| air_temperature_c | 0.9952 | 0.9955 |
| co2_ppm | 0.9941 | 0.9983 |
| relative_humidity_percent | 0.9973 | 1.0027 |
| vapour_pressure_pa | 0.9975 | 0.9983 |

Max ratio across both installations: **1.0027** (LED relative humidity) — well under the 1.15 gate. No variable approaches the bound; there is **no systematic derivative bias** between the IVP and explicit paths with the existing parameters. Assumption A1 (CAL-02) is confirmed.

## Task Commits

1. **Task 1: Drift-check runner over both installations + committed artifact** — `5d39f79` (feat)
   - `examples/run_ivp_drift_check.py`, `outputs/calibration/ivp_drift_check.json`, `tests/test_greenlight_drift.py`, `.gitignore`
2. **Task 2: Drift-gate go/no-go for recalibration** — checkpoint (blocking human-verify), resolved by human response **"approved"** (no code; gate PASSED)

**Planning state (Task 1 pause):** `3b7ab26` (docs)
**Plan metadata (this finalization):** see final docs commit below.

## Files Created/Modified

- `examples/run_ivp_drift_check.py` — `main() -> int` runner: loads HPS + LED measured records, reads existing explicit-calibrated params via the `measured_replay` profile, calls `greenlight_ivp_drift_check` per installation, writes the JSON artifact, exits 0 iff both pass.
- `outputs/calibration/ivp_drift_check.json` — committed gate artifact (per-variable RMSE + ratios + `within_115pct` for HPS and LED).
- `tests/test_greenlight_drift.py` — added a real-data assertion that reads the artifact and asserts `within_115pct` for both installations; skips when the artifact is absent so the suite stays green pre-run.
- `.gitignore` — re-includes the committed drift artifact (deliverable, not transient output).

## Decisions Made

- **Assumption A1 confirmed empirically.** The 115% drift bound was an empirical unknown; the run shows the worst case is 1.0027, so the IVP derivative path carries no path bias the recalibration would need to correct.
- **Gate approved as a hard go/no-go.** Plan 05-03 (staged Optuna recalibration) is now unblocked. The explicit baseline project params were read immutably and remain untouched (threat T-05-02-02 mitigation intact).

## Deviations from Plan

None - plan executed exactly as written.

## Issues Encountered

- `gsd-tools` binary was not available on PATH in this environment, so STATE.md and ROADMAP.md were updated by direct edit instead of the `state.*` / `roadmap update-plan-progress` handlers. Content/structure preserved to match the existing files.

## User Setup Required

None - no external service configuration required.

## Next Phase Readiness

- **Plan 05-03 unblocked:** the drift gate PASSED and is human-approved; staged Optuna recalibration (≥12 periods) through the IVP seam may proceed.
- The committed artifact and `tests/test_greenlight_drift.py` assertion keep the gate result reproducible and regression-guarded.
- Before launching 05-03, still confirm the real ≥12-period IVP trial cost (carried-forward concern from 05-01) to size the Optuna budget.

## Self-Check: PASSED

- `examples/run_ivp_drift_check.py` — FOUND
- `outputs/calibration/ivp_drift_check.json` — FOUND (within_115pct: true for HPS and LED)
- `tests/test_greenlight_drift.py` — FOUND
- Commit `5d39f79` — FOUND
- Commit `3b7ab26` — FOUND

---
*Phase: 05-recalibration-and-promotion*
*Completed: 2026-06-23*
