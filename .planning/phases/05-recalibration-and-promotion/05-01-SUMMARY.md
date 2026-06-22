---
phase: 05-recalibration-and-promotion
plan: 01
subsystem: testing
tags: [ivp, scipy, optuna, calibration, drift-check, greenlight, passthrough, xfail]

# Dependency graph
requires:
  - phase: 04-wiring
    provides: "simulate_greenlight_open_loop(..., ivp_options=ScipyIVPOptions) per-interval solve_ivp seam (WIRE-01..04)"
provides:
  - "ivp_options passthrough on validate_greenlight_periods and the staged-Optuna chain (calibrate_greenlight_multi_period / _evaluate_parameters / _optuna_objective)"
  - "greenlight_ivp_drift_check + GreenLightIVPDriftCheck OOS comparator with a computed within_115pct gate (CAL-02)"
  - "Six Wave-0 test scaffolds (periods passthrough, staged-Optuna-IVP, drift gate, CLI default strict-xfail, fixed determinism, audit delta-key strict-xfail)"
  - "examples/measure_ivp_trial_cost.py timed single-trial IVP cost micro-benchmark"
affects: [05-02, 05-03, 05-04, 05-05]

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "Single optional ivp_options knob (default None = explicit, byte-stable) threaded verbatim into the existing replay seam"
    - "Strict-xfail scaffolds asserting the FUTURE state so they stay genuine XFAILs until their later-wave flips"

key-files:
  created:
    - tests/test_greenlight_periods.py
    - tests/test_greenlight_drift.py
    - tests/test_cli_solver_default.py
    - examples/measure_ivp_trial_cost.py
  modified:
    - src/greenflux/analysis/greenlight_periods.py
    - src/greenflux/analysis/multiperiod_calibration.py
    - src/greenflux/analysis/greenlight_validation.py
    - tests/test_multiperiod_calibration.py
    - tests/test_examples.py

key-decisions:
  - "ivp_options defaults to None at every new seam, keeping the explicit dataset generator byte-for-byte unchanged (T-05-01 mitigation)"
  - "ScipyIVPOptions is a type-only import in the analysis modules; scipy/optuna stay lazy/feature-gated"
  - "Drift comparator uses a lazy split_greenlight_records_into_periods import to avoid the analysis-layer import cycle"
  - "within_115pct is computed (AND of per-variable ivp <= 1.15*explicit), never hardcoded; IVP_DRIFT_RMSE_REL_TOL=1.15 names the CAL-02 threshold"

patterns-established:
  - "Pattern: thread one ivp_options knob through intermediate functions and pass it straight to simulate_greenlight_open_loop (never fork the loop)"
  - "Pattern: strict-xfail (strict=True) scaffolds that assert the not-yet-existing future state, auto-converting to a real pass at the later-wave flip"

requirements-completed: [CAL-01, CAL-02, CAL-03, CAL-04]

# Metrics
duration: 35min
completed: 2026-06-22
---

# Phase 5 Plan 01: Shared Seam + Wave-0 Scaffolds Summary

**ivp_options threaded (default None, byte-stable) through the periods + staged-Optuna calibration chain, a computed-115%-gate greenlight_ivp_drift_check comparator, six Wave-0 test scaffolds, and a timed IVP trial-cost benchmark — all green with the Phase 3 parity gate untouched.**

## Performance

- **Duration:** ~35 min
- **Started:** 2026-06-22T20:34:07Z
- **Completed:** 2026-06-22
- **Tasks:** 3 (all `tdd="true"`)
- **Files modified:** 9 (4 created, 5 modified)

## Accomplishments
- Single `ivp_options: ScipyIVPOptions | None = None` knob threaded end-to-end from `calibrate_greenlight_multi_period` → `_optuna_objective`/`_evaluate_parameters` → `validate_greenlight_periods` → the `simulate_greenlight_open_loop` replay seam (8 call-site passes), with `None` keeping the explicit path byte-stable.
- `greenlight_ivp_drift_check` + frozen `GreenLightIVPDriftCheck` (CAL-02): two replay passes over the same OOS split (period[0] in-sample, period[1:] OOS), reading reported `metrics[var].rmse`, with a computed `within_115pct` gate and the `IVP_DRIFT_RMSE_REL_TOL = 1.15` constant. Both exported in `__all__`.
- Six Wave-0 scaffolds: periods passthrough spy, staged-Optuna-IVP calibration case, drift gate, CLI default strict-xfail, `--solver fixed` determinism, and the audit delta-key strict-xfail smoke case.
- `examples/measure_ivp_trial_cost.py` (`main() -> int`) times one IVP `validate_greenlight_periods` call and prints `seconds_per_trial` JSON; verified end-to-end on the real `data/raw` dataset.

## Task Commits

Each task was committed atomically:

1. **Task 1: Thread ivp_options through periods + staged-Optuna chain** - `48db605` (feat)
2. **Task 2: Drift comparator helper + drift test scaffold (CAL-02)** - `a397c6a` (feat)
3. **Task 3: CLI-default scaffold, audit delta-key smoke test, trial-cost benchmark** - `8eb490e` (feat)

_TDD note: the seam/helper changes were minimal passthroughs, so each task landed as a single test+impl `feat` commit (RED verified before the impl edit within each task)._

## Files Created/Modified
- `src/greenflux/analysis/greenlight_periods.py` - `ivp_options` param on `validate_greenlight_periods` + one passthrough line into the replay call; type-only `ScipyIVPOptions` import
- `src/greenflux/analysis/multiperiod_calibration.py` - `ivp_options` threaded through `calibrate_greenlight_multi_period`, `_evaluate_parameters`, `_optuna_objective` and all 8 call sites
- `src/greenflux/analysis/greenlight_validation.py` - new `greenlight_ivp_drift_check`, `GreenLightIVPDriftCheck`, `IVP_DRIFT_RMSE_REL_TOL`, helper passthroughs; `__all__` updated
- `tests/test_greenlight_periods.py` - passthrough inert-None + identity-equal spy + real-IVP cases
- `tests/test_multiperiod_calibration.py` - staged-Optuna-IVP case (skips without optuna+scipy)
- `tests/test_greenlight_drift.py` - drift comparator unit tests (computed gate, exactly-two-passes, real IVP arm)
- `tests/test_cli_solver_default.py` - strict-xfail default-is-ivp + plain `--solver fixed` determinism
- `tests/test_examples.py` - strict-xfail audit delta-key smoke case
- `examples/measure_ivp_trial_cost.py` - timed single-trial IVP cost micro-benchmark

## Decisions Made
- `ivp_options=None` default at every seam (explicit dataset generator stays byte-stable — T-05-01 mitigation).
- Type-only `ScipyIVPOptions` import in analysis modules; scipy/optuna remain lazy/feature-gated.
- Lazy `split_greenlight_records_into_periods` import inside the drift helper to avoid the analysis import cycle.
- Both optuna-branch winner re-evals (non-staged and staged builder call) also received `ivp_options`, and pre-existing missing `project=project` threads were aligned in the same passthrough edit (consistency with the documented seam).

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Corrected the drift "two passes" test assertion**
- **Found during:** Task 2 (drift comparator test scaffold)
- **Issue:** The initial test inferred explicit vs IVP arms from the spied `ivp_options` value, which is ambiguous when the drift check itself is called with `ivp_options=None` (both arms then pass `None`), producing a false `12 != 6` failure.
- **Fix:** Rewrote the assertion to compute the OOS period count directly via `split_greenlight_records_into_periods` and assert `call_count == 2 * oos_period_count`.
- **Files modified:** tests/test_greenlight_drift.py
- **Verification:** `tests/test_greenlight_drift.py` 4 passed.
- **Committed in:** `a397c6a` (Task 2 commit)

---

**Total deviations:** 1 auto-fixed (1 test-correctness bug).
**Impact on plan:** Test-only fix; the comparator behaviour matched the plan as written. No scope creep.

## Issues Encountered
None — the seam was already present from Phase 4, so threading was mechanical.

## User Setup Required
None - no external service configuration required.

## Next Phase Readiness
- The shared `ivp_options` seam and `greenlight_ivp_drift_check` are ready for Plan 05-02 (drift gate run) and Plan 05-03 (staged-Optuna recalibration).
- The two strict-xfail scaffolds will auto-convert to real passes when Plan 05-04 emits the audit `needle_reduction`/`ringing_reduction` keys and Plan 05-05 flips the CLI `--solver` default to `ivp`.
- `examples/measure_ivp_trial_cost.py` is ready to size the Optuna budget (a 600-record / 2-period smoke run measured ~4.3 s on this machine; a real ≥12-period trial should be measured before Plan 05-03's long run).

## Self-Check: PASSED

- Files FOUND: tests/test_greenlight_periods.py, tests/test_greenlight_drift.py, tests/test_cli_solver_default.py, examples/measure_ivp_trial_cost.py
- Commits FOUND: 48db605, a397c6a, 8eb490e
- Full plan suite: 18 passed, 1 xfailed
- Parity gate (`tests/test_ivp_parity.py -m "not slow"`): 6 passed, 5 deselected — unchanged

---
*Phase: 05-recalibration-and-promotion*
*Completed: 2026-06-22*
