---
phase: 05-recalibration-and-promotion
reviewed: 2026-06-24T00:00:00Z
depth: standard
files_reviewed: 16
files_reviewed_list:
  - src/greenflux/analysis/greenlight_period_windows.py
  - src/greenflux/analysis/greenlight_periods.py
  - src/greenflux/analysis/greenlight_validation.py
  - src/greenflux/analysis/multiperiod_calibration.py
  - src/greenflux/cli.py
  - examples/recalibrate_greenlight_ivp.py
  - examples/run_ivp_drift_check.py
  - examples/audit_calibration_out_of_sample.py
  - examples/measure_ivp_trial_cost.py
  - tests/test_cli_solver_default.py
  - tests/test_greenlight_drift.py
  - tests/test_greenlight_periods.py
  - tests/test_multiperiod_calibration.py
  - tests/test_examples.py
  - docs/numerical_solvers.md
findings:
  critical: 1
  warning: 6
  info: 4
  total: 11
status: issues_found
---

# Phase 5: Code Review Report

**Reviewed:** 2026-06-24T00:00:00Z
**Depth:** standard
**Files Reviewed:** 16
**Status:** issues_found

## Summary

Phase 5 wires the full physics into the IVP path, recalibrates through it via staged
Optuna, audits adaptive accuracy, and flips the CLI `--solver` default to `ivp`. The
import-cycle break (`greenlight_period_windows`), the lazy/feature-gated scipy/optuna
imports, the no-new-`max(0.0,…)` discipline in the new audit/drift code, and the
`measured_replay`-profiles-untouched invariant all hold up well.

However there is **one BLOCKER** in `calibrate_greenlight_multi_period`: the non-staged
`optuna` branch re-evaluates the winning parameters against the *default* project
instead of the caller's `project`, so the reported summary/score/reliability for an
Optuna run that uses a structurally different project (e.g. canopy-node-enabled) is
silently computed on the wrong model. This directly undermines the milestone's
correctness bar (the recalibration summary must reflect the project that was scored).

Remaining findings are robustness/maintainability: an unguarded `score_history`
mutability footgun, a `_size_trials` budget formula that can overshoot the stated cap,
broad `except Exception` swallowing in the audit driver, and several smaller items.

## Critical Issues

### CR-01: `optuna` (non-staged) branch drops `project=project` when re-evaluating the winner

**File:** `src/greenflux/analysis/multiperiod_calibration.py:197-206`
**Issue:**
In `calibrate_greenlight_multi_period`, the non-staged `optuna` branch re-evaluates the
winning trial parameters to build the summary stored on the result, but omits
`project=project`:

```python
current = _parameters_from_trial(current, optimizer_result.parameters)
current_summary = _evaluate_parameters(
    records,
    current,
    installation=installation,
    period_days=period_days,
    stride_days=stride_days,
    max_periods=max_periods,
    required_regime_samples=required_regime_samples,
    ivp_options=ivp_options,           # <-- project=project is MISSING here
)
current_score = optimizer_result.score
```

Every other evaluation in this function passes `project` — the initial eval
(`:158-168`), the `optuna-staged` winner re-eval (`:242-252`), and the coordinate-search
trials (`:263-273`). The Optuna objective closure (`_optuna_objective` → `_evaluate_parameters`,
`:373-384`) also passes `project`. So the optimizer *scores* trials against the supplied
project, but the winner is re-simulated against `build_greenlight_project(installation)`
(the default, no canopy node / no structural overrides) because `_evaluate_parameters`
defaults `project=None` and forwards `None` into `simulate_greenlight_open_loop`, which
then builds its own default project (`greenlight_validation.py:526`).

Consequences when a non-default `project` is supplied (the documented primary use case —
"`project` drives every trial simulation (e.g. with the canopy node enabled)",
`:145-149`):
- `result.period_summary` (and everything derived: `as_dict`, the written report, the
  reliability assessment in `:285`) describes a *different model* than the one Optuna
  optimized.
- The `optimizer_result.score` assigned to `current_score` (`:207`) no longer matches the
  `current_summary` it is paired with, so `score` and `period_summary` are mutually
  inconsistent on the returned result.
- The persisted `ivp_params_*.json` provenance is wrong whenever a caller routes the
  non-staged `optuna` backend with a project override.

The staged backend (the one the Phase-5 recalibration driver actually invokes) is
correct, which is likely why this escaped the smoke tests — `test_optuna_backend_runs_when_installed`
(`tests/test_multiperiod_calibration.py:138-164`) calls the non-staged branch but passes
no `project`, so `None == None` masks the defect.

**Fix:**
```python
            current_summary = _evaluate_parameters(
                records,
                current,
                installation=installation,
                period_days=period_days,
                stride_days=stride_days,
                max_periods=max_periods,
                required_regime_samples=required_regime_samples,
                project=project,
                ivp_options=ivp_options,
            )
```
Add a regression test that drives `backend="optuna"` with a non-`None` `project` and
asserts the returned `period_summary` was evaluated against that project (e.g. spy on
`validate_greenlight_periods`/`simulate_greenlight_open_loop` and assert the forwarded
`project` is identity-equal to the supplied one on the winner re-eval).

## Warnings

### WR-01: `score_history` stores the same mutable-by-reference parameter objects later compared by score only

**File:** `src/greenflux/analysis/multiperiod_calibration.py:170,208,254,283`
**Issue:**
`history` accumulates `(label, score, parameters)` tuples, but in the coordinate branch
`current`/`selected` are re-bound across iterations and the *same* `current` object can be
appended for multiple steps if no strict improvement resets it. More importantly,
`as_dict` serializes `parameters.__dict__` (`:122-124`) for every history entry; because
`GreenLightCalibrationParameters` is frozen this is safe today, but the pattern of
threading the live `current` into history and also returning it as `result.parameters`
means any future change making the parameter container mutable would alias history and the
final result. Low-risk now, but it is a latent aliasing footgun worth a comment or an
explicit `replace(current)` snapshot at append time.
**Fix:** Snapshot at append (`history.append((label, score, replace(current)))`) or add a
comment asserting the frozen-dataclass invariant that makes aliasing safe.

### WR-02: `_size_trials` budget formula can project a wall-time that exceeds `_BUDGET_SECONDS`

**File:** `examples/recalibrate_greenlight_ivp.py:98-121`
**Issue:**
`_size_trials` solves `trials*stages*installations + overhead <= budget/seconds_per_trial`
using integer floor division, then `_project_total_seconds` recomputes the projection with
the same overhead model. The two are consistent, so a sized `trials` should pass the
`projected > _BUDGET_SECONDS` gate (`:310`). The hazard is the `--trials` override
(`:302`): a user-supplied `trials` bypasses `_size_trials` entirely and is only caught by
the post-hoc `budget_exceeded` gate — which is correct — but `_size_trials` itself can
return a value whose *actual* runtime exceeds the budget because the overhead model
("up to one winner re-eval per stage") is a worst-case that may under- or over-count
relative to the real staged loop (the staged loop only re-evaluates on improvement,
`:240-252`). The projection is therefore an upper bound that can still mis-size when
`seconds_per_trial` is measured on a different `max_periods` than the run uses
(`measure_ivp_trial_cost.py` defaults `--max-periods 12`, but the recalibration run also
defaults to 12, so they line up only by convention, not by enforcement).
**Fix:** Assert/validate that the `seconds_per_trial` measurement and the run share
`max_periods`/`period_days`/`stride_days`, or record the measurement's parameters in the
summary so a mismatch is visible. At minimum, document that `_size_trials` returns a
worst-case estimate, not a guarantee.

### WR-03: Broad `except Exception` silently drops periods in the audit driver

**File:** `examples/audit_calibration_out_of_sample.py:104-124,148-169`
**Issue:**
`_evaluate_period` and `_evaluate_period_dynamics` wrap the entire replay in
`except Exception: return None`. A dropped window silently disappears from both arms
(`:270` pairs only mutually-successful windows), so a systematic IVP solver failure on,
say, half the windows would quietly shrink the audit sample and could bias the reported
needle/ringing reductions without any signal to the operator. Catching bare `Exception`
also masks programming errors (e.g. a `KeyError` from a renamed metric) as "bad window".
**Fix:** Narrow the catch to the expected failure mode (the SciPy solver failure /
`ValueError` from `simulate_greenlight_open_loop`), and count/emit the number of dropped
windows into the JSON payload so a high drop rate is visible in the artifact.

### WR-04: `_humidity_controls_by_time` keyed on `next_record.time_s` can silently no-op on duplicate timestamps

**File:** `src/greenflux/analysis/greenlight_validation.py:559,622` (helper consumed here; defined later in file)
**Issue:**
Humidity-control commands are looked up by `humidity_controls_by_time.get(next_record.time_s)`.
If two records share a `time_s` (which `split_greenlight_records_into_periods` does not
dedupe — it uses inclusive `<=` bounds on both ends, `greenlight_period_windows.py:43`,
so a record landing exactly on a window boundary is included in two adjacent windows), or
if a command's `time_s` does not exactly match a record's float `time_s`, the command is
silently ignored. Float-equality keying on time is fragile.
**Fix:** Key humidity-control lookups on an integer step index or a tolerance-matched
time, and document/assert that record timestamps are unique within a period.

### WR-05: Inclusive-on-both-ends window bounds double-count boundary records across strided windows

**File:** `src/greenflux/analysis/greenlight_period_windows.py:41-48`
**Issue:**
The window filter uses `window_start <= record.time_s <= window_end` (both inclusive).
With `stride_days < period_days` (overlapping strided audits are an explicit use case —
`stride_days=8.0`, `period_days=1.0` happen not to overlap, but the API allows overlap and
`validate_greenlight_periods` defaults `stride = period`), a record at exactly
`window_end` is also the `window_start` of... no overlap in the default, but for any
`stride <= period` the boundary record appears in two windows. More concretely, even with
non-overlapping strides, the record at `window_end` is counted in window *k* and, because
the next window starts at `window_start + stride` which can be `<= window_end` only when
overlapping, this is benign for `stride == period` (next window starts exactly at the old
end, so the shared instant is in both). This produces a 1-sample overlap between adjacent
non-overlapping windows at `stride == period`. It is a minor double-count but affects
`sample_count`/sufficiency at the boundary.
**Fix:** Make the upper bound exclusive (`window_start <= t < window_end`) for
`stride == period` non-overlap semantics, or explicitly document the inclusive-both-ends
intent and its boundary-sharing consequence.

### WR-06: `_percentile` uses nearest-rank rounding, not interpolation — p95 understates on small windows

**File:** `src/greenflux/analysis/greenlight_periods.py:413-420`
**Issue:**
`_percentile` computes `int(round(fraction * (len(ordered) - 1)))` (nearest-rank). For the
p95 "required capacity" reported in the humidity payload, small windows (a few active
steps) collapse p95 onto one of the top samples, and the `round` can pick the *second*-from-top
index for n where `0.95*(n-1)` rounds down. For a sizing/capacity diagnostic this
systematically understates the required p95 on short windows. Since this feeds
`required_capacity_p95_kg_m2_s` reported as a capacity recommendation, the bias is
directionally unsafe (under-sizing).
**Fix:** Use linear interpolation between ranks (NumPy `np.percentile`-style) or at least
`ceil` for an upper-bound capacity estimate, and state the convention in the field name or
a comment.

## Info

### IN-01: `_candidate_grid` is dead for the Optuna backends

**File:** `src/greenflux/analysis/multiperiod_calibration.py:340-355`
**Issue:** `_candidate_grid` is only consumed by the coordinate branch (`:257`). It is
fine to keep for the coordinate path, but note it covers a *different, smaller* parameter
set than the Optuna search spaces (`_optuna_parameter_groups`), so "coordinate" and
"optuna" backends optimize materially different spaces — worth a docstring note so callers
do not assume backend parity.
**Fix:** Document that `coordinate` tunes a reduced 5-parameter grid while `optuna`/`optuna-staged`
tune the full staged space.

### IN-02: `co2_setpoint_gain` default differs between audit invocation paths

**File:** `examples/audit_calibration_out_of_sample.py:319,466-471`
**Issue:** `_run_installation` defaults `co2_setpoint_gain=0.0`, but the CLI defaults
`--co2-setpoint-gain 0.03`. The non-IVP audit path passes the CLI value through, but any
programmatic caller of `_run_installation` (e.g. `tests/test_examples.py:58`) gets `0.0`
(raw binary dosing — documented as "structurally inverted"). The test asserts only key
presence so it is unaffected, but the default skew is a latent inconsistency.
**Fix:** Make the function default match the documented-recommended `0.03`, or require the
argument explicitly.

### IN-03: `docs/numerical_solvers.md` references `simulate_ivp`/`simulate_greenhouse_unit_climate_ivp` not in this phase's scope

**File:** `docs/numerical_solvers.md:6-9,51`
**Issue:** The doc lists solver entry points and the SciPy adapter contract. The benchmark
tables (`:132-208`) are hand-transcribed from artifacts; CR/WR findings above show the
non-staged Optuna path can produce a project-mismatched summary, so if any committed
`ivp_params_*.json` was produced via the non-staged backend with a project override, the
doc's sourced numbers would inherit CR-01. The staged driver is unaffected. Worth a
cross-check that the committed artifacts came from `optuna-staged`.
**Fix:** Confirm provenance; optionally cite the backend used in the doc.

### IN-04: `from greenflux... import` inside function bodies for cycle-avoidance is inconsistent

**File:** `src/greenflux/analysis/greenlight_validation.py:798` and `examples/recalibrate_greenlight_ivp.py:187`
**Issue:** `greenlight_ivp_drift_check` does a function-local import of
`split_greenlight_records_into_periods` "to avoid the cycle", but the module that owns the
helper (`greenlight_period_windows`) was created precisely so this import can be top-level
and cycle-free (see that module's docstring, `greenlight_period_windows.py:1-11`). The
local import is now unnecessary indirection.
**Fix:** Hoist `from greenflux.analysis.greenlight_period_windows import split_greenlight_records_into_periods`
to module top in `greenlight_validation.py`; the dedicated module exists to allow it.

---

_Reviewed: 2026-06-24T00:00:00Z_
_Reviewer: Claude (gsd-code-reviewer)_
_Depth: standard_
