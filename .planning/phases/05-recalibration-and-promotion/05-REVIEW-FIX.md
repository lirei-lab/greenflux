---
phase: 05-recalibration-and-promotion
fixed_at: 2026-06-25T00:00:00Z
review_path: .planning/phases/05-recalibration-and-promotion/05-REVIEW.md
iteration: 1
findings_in_scope: 7
fixed: 7
skipped: 0
status: all_fixed
---

# Phase 5: Code Review Fix Report

**Fixed at:** 2026-06-25T00:00:00Z
**Source review:** .planning/phases/05-recalibration-and-promotion/05-REVIEW.md
**Iteration:** 1

**Summary:**
- Findings in scope: 7 (CR-01 + WR-01..WR-06; the 4 Info findings are out of scope)
- Fixed: 7
- Skipped: 0

All work was performed in an isolated git worktree on branch `gsd-reviewfix/05-*`
and fast-forwarded onto `main`. After every code change, the touched-module fast
suites and the Phase 3 IVP parity gate (`tests/test_ivp_parity.py`) were run green
(parity cases are environment-skipped: "Bleiswijk data absent" — they collect
cleanly and are not affected by these edits). No committed result artifacts under
`outputs/calibration/*.json` and no files under `projects/` were modified. No new
`max(0.0, …)` clamp was introduced. scipy/optuna imports remain lazy/feature-gated.

## Fixed Issues

### CR-01: `optuna` (non-staged) branch drops `project=project` when re-evaluating the winner

**Files modified:** `src/greenflux/analysis/multiperiod_calibration.py`
**Commit:** 16cc989
**Applied fix:** Added the missing `project=project` kwarg to the non-staged optuna
branch's winner re-evaluation (`_evaluate_parameters`, ~:197-206), matching the initial
eval, the optuna-staged winner re-eval, the coordinate-search trials, and the optuna
objective closure. This is the real correctness win: previously the winner was
re-simulated against the default `build_greenlight_project(installation)` instead of
the caller's `project`, making `result.period_summary` / `score` / persisted provenance
describe a different model than Optuna optimized whenever a non-default project (e.g.
canopy-node-enabled) was supplied. The genuine bug-fix path is verified by re-running
`tests/test_multiperiod_calibration.py` (10 passed) and the parity gate (clean).

### WR-03: Broad `except Exception` silently drops periods in the audit driver

**Files modified:** `examples/audit_calibration_out_of_sample.py`
**Commit:** ee4179d
**Applied fix:** Narrowed both `_evaluate_period` and `_evaluate_period_dynamics`
catches from bare `Exception` to `(ValueError, ArithmeticError, RuntimeError)` — the
documented replay/solver failure modes — so a masked programming error (e.g. a renamed
metric `KeyError`) is no longer silently treated as a "bad window". Surfaced drop counts
into the JSON payload: `_audit_arm` now emits `window_count` + `dropped_window_count`,
and `_audit_delta_arm` emits `window_count`, `paired_window_count`,
`coarse_dropped_window_count`, `ivp_dropped_window_count`. These additions are purely
additive new keys — the set of *reported* (non-None / paired) windows is unchanged, so
the already-committed `ivp_audit_14window.json` artifact is not altered (and was not
touched). Verified by `tests/test_examples.py` (3 passed, 1 skipped).

### WR-01: `score_history` stores mutable-by-reference parameter objects

**Files modified:** `src/greenflux/analysis/multiperiod_calibration.py`
**Commit:** ba48d3f
**Applied fix:** Took the review's explicitly-offered lower-risk alternative — added a
comment at the `history` initialization asserting the frozen-dataclass invariant
(`GreenLightCalibrationParameters` is `frozen=True`, per-step values come from
`replace(...)`) that makes threading the live `current` into history alias-safe, with a
pointer to snapshot via `replace(current)` if the container is ever made mutable. Chose
the comment over inserting `replace()` at four append sites to avoid any chance of
perturbing `score_history` object identity / behavior. Comment-only; no behavior change.

### WR-05: Inclusive-on-both-ends window bounds double-count boundary records

**Files modified:** `src/greenflux/analysis/greenlight_period_windows.py`
**Commit:** d0f1530
**Applied fix:** Documented the inclusive-both-ends intent and its 1-sample
boundary-sharing consequence at the window filter (the review's accepted alternative to
changing the bound). The numeric semantics are deliberately left unchanged: this
splitter feeds committed/validated period and audit artifacts, and switching the upper
bound to exclusive `<` would change window membership and perturb those published
numbers — disallowed by the hard invariant. Comment-only.

### WR-06: `_percentile` uses nearest-rank rounding, not interpolation

**Files modified:** `src/greenflux/analysis/greenlight_periods.py`
**Commit:** 836dc6a
**Applied fix:** Added a docstring documenting the nearest-rank convention and its
directionally-unsafe (understating) bias on short windows, instructing callers to treat
the reported p95 as a nearest-rank lower estimate. The algorithm is deliberately left
unchanged: switching to interpolation / `ceil` would alter the committed/validated
period-sufficiency `*_p95_*` numbers, which the hard invariant forbids. (Confirmed the
committed `ivp_audit_14window.json` does not contain `required_capacity_p95` fields, but
`_percentile` does feed other validated period payloads, so the conservative no-numeric-
change choice stands.) Docstring-only.

### WR-04: float-equality time keying for humidity controls

**Files modified:** `src/greenflux/analysis/greenlight_validation.py`
**Commit:** dc292b0
**Applied fix:** Documented the exact-float `time_s` keying fragility at
`humidity_controls_by_time`, noting the existing safeguards that make it safe in this
codebase (schedule commands are deduped/validated — a duplicate command `time_s` raises;
replay record timestamps are unique per period). Keying is deliberately left on exact
time: a step-index / tolerance-matched lookup is in the core replay path that feeds every
committed validation number, so changing it risks perturbing those numbers. Comment-only.

### WR-02: `_size_trials` budget formula can project a wall-time exceeding the cap

**Files modified:** `examples/recalibrate_greenlight_ivp.py`
**Commit:** 4747acd
**Applied fix:** Extended the `_size_trials` docstring to state explicitly that the
return is a worst-case *estimate*, not a wall-time guarantee — the overhead model assumes
a winner re-eval at every stage while the staged loop only re-evaluates on improvement,
and the estimate is only valid when `seconds_per_trial` was measured at the same
`max_periods`/`period_days`/`stride_days` the run uses (aligned by convention, not
enforcement). Also documented that `--trials` bypasses sizing and is bounded only by the
post-hoc `budget_exceeded` gate. This matches the review's minimal recommended fix for a
finding flagged as possibly-intentional conservative sizing. Docstring-only.

## Skipped Issues

None — all in-scope findings were addressed.

Notes on judgment calls (per the finding-specific guidance): WR-02, WR-04, WR-05, and
WR-06 each had a tempting numeric/semantic change, but applying it would alter
committed/validated artifacts (`outputs/calibration/*`, period-sufficiency payloads,
replay validation numbers) — a violation of the hard invariants. For these the review
explicitly offered a documentation-only alternative, which was applied. CR-01, WR-03, and
WR-01 were unambiguously safe and were fixed at the code level. Only CR-01 and WR-03
change runtime behavior; both are verified by their test suites and the parity gate.

---

_Fixed: 2026-06-25T00:00:00Z_
_Fixer: Claude (gsd-code-fixer)_
_Iteration: 1_
