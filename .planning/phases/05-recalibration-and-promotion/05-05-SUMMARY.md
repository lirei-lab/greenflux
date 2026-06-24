---
phase: 05-recalibration-and-promotion
plan: 05
subsystem: cli
tags: [scipy, solve_ivp, cli, argparse, docs, calibration, import-cycle]

# Dependency graph
requires:
  - phase: 05-03
    provides: IVP recalibration artifacts (ivp_params_{hps,led}.json, ivp_explicit_degradation.json)
  - phase: 05-04
    provides: 14-window adaptive-accuracy audit (ivp_audit_14window.{json,md})
  - phase: 05-02
    provides: drift gate (ivp_drift_check.json, within_115pct true)
  - phase: 05-01
    provides: CLI default-is-ivp strict-xfail scaffold (test_cli_solver_default.py)
provides:
  - "CLI --solver default flipped fixed -> ivp (IVP is the recommended default)"
  - "--solver fixed retained, byte-stable, deterministic dataset generation unaffected"
  - "docs/numerical_solvers.md benchmark rewritten with final recalibrated drift/degradation/audit numbers + honest caveats"
  - "analysis-layer import cycle (greenlight_periods <-> greenlight_validation) broken"
affects: [milestone-close, future-solver-work]

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "Neutral dependency-light module to break a peer import cycle (greenlight_period_windows)"

key-files:
  created:
    - src/greenflux/analysis/greenlight_period_windows.py
  modified:
    - src/greenflux/cli.py
    - tests/test_cli_solver_default.py
    - docs/numerical_solvers.md
    - src/greenflux/analysis/greenlight_periods.py
    - src/greenflux/analysis/greenlight_validation.py

key-decisions:
  - "Promote IVP to CLI default with a one-line argparse change; run_project_greenhouse_unit_case takes solver explicitly so dataset-generation call sites are unaffected (Pitfall 5 / T-05-05-01)"
  - "Docs benchmark sourced strictly from committed Phase-5 artifacts (no hand-entered numbers); reliability caveat and diagnostic-ringing caveat preserved for honesty"
  - "Broke the 05-01-introduced analysis import cycle by extracting the pure split helper into greenlight_period_windows (test_architecture treats any greenflux import at any scope as an edge, so a lazy import alone does not satisfy it)"

patterns-established:
  - "Pattern: when two peer modules each need a symbol from the other, extract the dependency-light shared piece into a neutral module and re-export from its canonical home to preserve public import paths"

requirements-completed: [CAL-04]

# Metrics
duration: ~45min
completed: 2026-06-24
---

# Phase 5 Plan 05: CAL-04 IVP Promotion Summary

**IVP promoted to the `greenflux project-run` default (`--solver` default flipped fixed→ivp, `--solver fixed` retained byte-stable), with `docs/numerical_solvers.md` rewritten to the final recalibrated drift/degradation/audit benchmark — plus a Rule-1 fix of an analysis-layer import cycle introduced in 05-01.**

## Performance

- **Duration:** ~45 min (excluding two ~11 min full-suite runs + parity gate)
- **Started:** 2026-06-24
- **Completed:** 2026-06-24
- **Tasks:** 2
- **Files modified:** 5 (1 created)

## Accomplishments
- `cli.py` `--solver` default flipped `"fixed"` → `"ivp"` (help text: "ivp recommended"); `choices` and `--ivp-method/--ivp-rtol/--ivp-atol` (RK45/1e-6/1e-9) unchanged.
- `tests/test_cli_solver_default.py`: removed the Plan-05-01 strict-xfail so default-is-ivp is now a real pass; fixed-determinism case retained.
- `docs/numerical_solvers.md`: replaced (not appended) the stale pre-recalibration benchmark with the final drift-gate table (IVP 0.994–1.003× OOS), the recalibration explicit-degradation table (≤15%; HPS improves all 4 vars 0.83–0.98×, LED worst +4.3%), and the 14-window audit (venting-needle HPS 22–60% / LED 4–42%; condensation-ringing HPS 68.4% / LED 39.3%). Recommended-default language, separate IVP param artifacts (A4), the reliability caveat, and the diagnostic-ringing caveat are all documented.
- Full suite green (482 passed, 1 skipped) and the Phase 3 parity gate green (6 passed).

## Task Commits

1. **Task 1: Flip CLI --solver default to ivp** - `4dc9eb2` (feat)
2. **Rule-1 fix: break analysis-layer import cycle** - `8ec55af` (fix)
3. **Task 2: Rewrite docs benchmark with final recalibrated numbers** - `d7d0583` (docs)

_Task 1 was TDD: the test was flipped to RED (default-is-ivp failing on the old `"fixed"` default) before the cli.py GREEN change; both committed together as the test scaffold's RED state was never committed._

## Files Created/Modified
- `src/greenflux/cli.py` - `--solver` default `"fixed"` → `"ivp"` + help text.
- `tests/test_cli_solver_default.py` - removed strict-xfail; default-is-ivp now a real pass; dropped now-unused `pytest` import.
- `docs/numerical_solvers.md` - Project Runner Path, benchmark section, Remaining Gap and Acceptance Rule rewritten for the promoted IVP default with final recalibrated numbers + caveats.
- `src/greenflux/analysis/greenlight_period_windows.py` (new) - holds the pure `split_greenlight_records_into_periods` (depends only on `CalibrationClimateRecord`).
- `src/greenflux/analysis/greenlight_periods.py` - imports/re-exports the split helper from the neutral module (public path unchanged).
- `src/greenflux/analysis/greenlight_validation.py` - drift check imports the split helper from the neutral module, removing the back-edge.

## Decisions Made
- IVP promotion is a CLI-default change only; the explicit path stays selectable and byte-stable for deterministic dataset generation (mitigates T-05-05-01).
- Docs numbers sourced strictly from committed artifacts; reliability and diagnostic-ringing caveats kept to avoid over-claiming (mitigates T-05-05-02/03).

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Broke analysis-layer import cycle introduced in 05-01**
- **Found during:** Task 2 (full-suite verification)
- **Issue:** `tests/test_architecture.py::test_internal_import_graph_has_no_cycles` failed: Plan 05-01 added a top-level `greenlight_periods → greenlight_validation` import while `greenlight_validation` already lazy-imported `greenlight_periods` (`split_greenlight_records_into_periods`), forming a cycle. The architecture test does pure static AST analysis (any `from greenflux…` at any scope counts as an edge), so a function-local lazy import does not satisfy it. The 05-01..05-04 verification gates ran only targeted test subsets and missed this full-suite regression. Confirmed pre-existing: the test passed at phase-04 end (`c9544ef`) and failed from `48db605` (05-01) onward.
- **Fix:** Extracted the pure, dependency-light `split_greenlight_records_into_periods` into a new module `greenflux.analysis.greenlight_period_windows`; `greenlight_periods` re-exports it (public path unchanged) and `greenlight_validation`'s drift check imports it from the neutral module — removing the back-edge and the cycle. No physics change; verified all three import paths (`greenlight_periods`, `greenlight_period_windows`, `greenflux.analysis`) resolve to the same object.
- **Files modified:** src/greenflux/analysis/greenlight_period_windows.py (new), greenlight_periods.py, greenlight_validation.py
- **Verification:** `tests/test_architecture.py` 3 passed; full suite 482 passed / 1 skipped; parity gate 6 passed; `git diff --stat projects/` empty; ruff clean.
- **Committed in:** `8ec55af`

---

**Total deviations:** 1 auto-fixed (1 Rule-1 bug).
**Impact on plan:** Necessary to satisfy the plan's "full suite green" acceptance criterion and the CLAUDE.md acyclic-imports invariant. No scope creep — surgical extraction with public API preserved.

## Issues Encountered
- The architecture test counts imports at every scope, so the existing lazy-import comment in `greenlight_validation` was insufficient once 05-01 added the reverse edge. Resolved by the neutral-module extraction above rather than by more lazy imports.

## User Setup Required
None - no external service configuration required.

## Next Phase Readiness
- CAL-04 complete: IVP is the recommended default, the explicit path remains for deterministic dataset generation, and the docs benchmark reflects the final recalibrated numbers with honest caveats. This closes the milestone's promotion criterion. Phase 5 is now 5/5.

---
*Phase: 05-recalibration-and-promotion*
*Completed: 2026-06-24*

## Self-Check: PASSED

- Files: `greenlight_period_windows.py`, `docs/numerical_solvers.md`, `05-05-SUMMARY.md` all FOUND.
- Commits: `4dc9eb2`, `8ec55af`, `d7d0583` all FOUND.
- `cli.py` `--solver` default is `"ivp"`.
