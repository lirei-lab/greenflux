# Plan 04-02 Summary: Conditioned-ensemble wiring

## Result

**Status**: Complete
**Wave**: 2
**Agent**: engineering-senior-developer (executed in-session per the copilot-cli adapter)
**Completed**: 2026-08-07

## Agent Selection Rationale

| Candidate | Semantic | Heuristic | Memory | Total | Source |
|-----------|----------|-----------|--------|-------|--------|
| engineering-senior-developer | strong | integration/harness fit | 0 | high | plan assignment |
| testing-qa-verification-specialist | strong | double-count/path-None evidence gate | 0 | high | mandatory QA role |

- **Task type detected**: integration wiring, time-series conditioning, statistical verification
- **Confidence**: HIGH
- **Adapter**: copilot-cli (sequential, in-session execution)
- **Model tier**: execution

## Completed Tasks

- Task 1: `use_weather_process` / `affine_rule` study params (default off, parsed from study.json).
- Task 2: the `planning_common.py` builders — `_weather_process`, `conditioned_state_at_week`,
  `scenario_disturbances`, `sample_conditioned_ensemble`, and the `_planning_inputs` passthroughs.
- Task 3: the `runners.py` `use_weather_process` branch in `make_plan_remaining` (double-count
  resolved, `path=None` explicit, `conditioned` recorded), plus the `run_planning_study` guard.
- Task 4: the 10-test `tests/test_conditioned_ensemble.py` wiring evidence suite.

## Files Modified

- `src/greenflux/studies/params.py` — two new study params (default off).
- `src/greenflux/studies/planning_common.py` — the conditioned-ensemble builders.
- `src/greenflux/studies/runners.py` — the `use_weather_process` branch + study-type guard.
- `tests/test_conditioned_ensemble.py` — 10-test suite.

## Verification Results

- `.venv/bin/python -m pytest tests/test_conditioned_ensemble.py tests/test_planning_scenarios.py tests/test_study_schema.py tests/test_study_runner_dispatch.py tests/test_weather_process.py tests/test_architecture.py tests/test_stochastic_planning.py -q`
  → 104 passed, 44 subtests passed.
- `git diff --quiet -- src/greenflux/analysis/scenarios.py src/greenflux/analysis/weather_process.py src/greenflux/analysis/stochastic_planning.py` → exit 0 (protected).
- `git diff --check` → clean.

## Measured Evidence

- Conditioned ensemble re-centres on the realized season without `blend_forecast_center`
  (double-count resolution).
- `path=None` → explicit `conditioned=False` incumbent fallback.
- Same seed + state ⇒ identical ensemble (determinism).
- Fresh-state conditioned ≈ `sample_scenarios` distributionally.
- `affine_rule` active only when disturbances present (mean-collapse deactivates it, no error);
  the open-loop `stochastic_planning` study type rejects both options loudly.

## Key Decisions

- `sample_conditioned_ensemble` threads the `process` explicitly (same sigmas for advance + draw).
- `_weather_process` computes sigmas once on the calibration season (not per-replan), so the
  conditioned path is stable and the comparison is honest.
- The `stochastic_planning` study type rejects the closed-loop options (no silent no-op).
- The params round-trip is covered in the dedicated test file (not test_study_schema.py).

## Issues Encountered

None.

## Escalations

None.

## Handoff Context

- **Key outputs**: the conditioned-ensemble builders, the `use_weather_process` wiring, and the
  `conditioned` recording the adaptive mode (04-03) will surface in its summaries.
- **Decisions made**: process built once from the calibration season; mean-collapse deactivates
  affine; open-loop study type rejects the options.
- **Open questions**: 04-03 consumes the branch and surfaces the per-arm `conditioned`/effective
  configuration.
- **Conventions established**: `_forecast_center` is NOT applied on the conditioned path (the
  process conditions on observations); `path=None` degrades explicitly.

## Requirements Covered

- R4/R5 (ensemble half): the conditioned ensemble behind `use_weather_process` that the
  `adaptive_mpc` mode (04-03) consumes.
