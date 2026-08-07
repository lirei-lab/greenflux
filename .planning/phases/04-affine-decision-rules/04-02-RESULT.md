# Plan 04-02 Result

**Status**: Complete

## Files

- `src/greenflux/studies/params.py` — `use_weather_process: bool = False` and
  `affine_rule: bool = False` on `PlanningStudyParams` + `from_mapping` parsing (both default
  off).
- `src/greenflux/studies/planning_common.py` — `_weather_process(p, days)`,
  `conditioned_state_at_week(process, days, p, *, week, path)`, `scenario_disturbances(...)`,
  `sample_conditioned_ensemble(process, state, remaining_days, p, *, seed, path=None)`, and the
  `affine_rule`/`scenario_disturbances` passthroughs on `_planning_inputs` (affine active only
  when disturbances are present — the branch-selection rule).
- `src/greenflux/studies/runners.py` — the `use_weather_process` branch in `make_plan_remaining`
  (conditioned ensemble, `_forecast_center` double-count resolved, `path=None` explicit), the
  recorded `conditioned` outcome, and the `run_planning_study` guard that rejects the closed-loop
  options for the open-loop `stochastic_planning` study type.
- `tests/test_conditioned_ensemble.py` — 10-test wiring evidence suite.

## Verification

- `.venv/bin/python -m pytest tests/test_conditioned_ensemble.py tests/test_planning_scenarios.py tests/test_study_schema.py tests/test_study_runner_dispatch.py tests/test_weather_process.py tests/test_architecture.py tests/test_stochastic_planning.py -q`
  → **104 passed, 44 subtests passed**.
- `git diff --quiet -- src/greenflux/analysis/scenarios.py src/greenflux/analysis/weather_process.py src/greenflux/analysis/stochastic_planning.py` → exit 0 (protected modules byte-identical).
- `git diff --check -- src/greenflux/studies/ tests/test_conditioned_ensemble.py` → clean.
- All modified files parse.

## Exact Public API

- `PlanningStudyParams.use_weather_process`, `PlanningStudyParams.affine_rule` (both default
  False; parsed from study.json).
- `_weather_process(p, days)` — the Phase 3 process with the FULL study sampler config (gas/spot
  per `_sample_planning_scenarios`), sigmas from `estimate_weather_variability(days)` on the
  calibration season, computed once.
- `conditioned_state_at_week(process, days, p, *, week, path)` — recomputed state from the
  realized path (deterministic; `path=None` returns the prior state).
- `sample_conditioned_ensemble(process, state, remaining_days, p, *, seed, path=None)` →
  `(scenarios, disturbances, conditioned)`; `path=None` falls back to `_sample_planning_scenarios`
  with `conditioned=False`.
- `scenario_disturbances(scenarios, *, n_regimes, regime_length_days)` — per-scenario flattened
  vectors in the Plan 04-01 channel order (regime-major: temp/solar/gas per regime).
- `_planning_inputs(..., affine_rule=False, scenario_disturbances=None)` — forwards both;
  `affine_rule` is active only when `scenario_disturbances` is present.
- `run_planning_study` raises `ValueError` for the `stochastic_planning` study type when either
  option is set (applies only to the `stochastic_mpc` study).

## Measured Evidence

- **Double-count resolution**: after warm observations the conditioned ensemble's near-term mean
  shifts above the raw base without `blend_forecast_center` (design-resolution smoke).
- **path=None**: `conditioned=False`, `disturbances=None`, finite incumbent fallback.
- **Determinism**: same seed + state ⇒ identical `(scenarios, disturbances, conditioned)`.
- **Fresh-state special case**: at `n_observed=0` the conditioned ensemble matches
  `sample_scenarios` distributionally (within N=20 MC noise).
- **Branch-selection rule**: `affine_rule=True` with no disturbances is deactivated (no error);
  with disturbances it is active; the open-loop study type rejects both options loudly.

## Decisions

- `sample_conditioned_ensemble` takes the `process` explicitly (the plan's pseudo-signature
  referenced `process` without binding it): the same process object must govern both the state
  advance and the ensemble draw, and its sigmas come from the full calibration season.
- The mean-collapse (`deterministic_mpc`) branch sets `scenario_disturbances=None`, which
  deactivates `affine_rule` in `_planning_inputs` rather than raising — a one-scenario ensemble
  cannot carry an affine rule (the plan-critique branch-selection rule).
- The `stochastic_planning` study type rejects the closed-loop options loudly (no silent no-op).
- `tests/test_study_schema.py` was not extended: the params round-trip is covered by the
  dedicated `test_params_round_trip_default_off` in `tests/test_conditioned_ensemble.py`.

## Issues

None.

## Errors

None.
