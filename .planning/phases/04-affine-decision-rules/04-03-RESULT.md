# Plan 04-03 Result

**Status**: Complete

## Files

- `src/greenflux/analysis/receding_horizon.py` — `adaptive_mpc` in `MODES`; `monte_carlo_modes`
  runs all four modes per path, passing the mode string to `make_plan_remaining(mode, path)`
  (open_loop mapped to a stochastic stand-in that is never invoked); `MonteCarloResult`
  docstring notes adaptive_mpc is aggregated but not yet differenced.
- `src/greenflux/studies/runners.py` — `make_plan_remaining(mode, path)` with the adaptive
  branch (conditioned ensemble + affine LP), the replanning-mode guard, the per-arm `effective`
  reporting (`conditioned` / `adaptive_effective`), `_mode_divergence` with
  `adaptive_vs_stochastic_mpc_differ`, and the four-mode loops (single-physics, cross-season)
  with `plan_configuration` surfaced in each mode summary.
- `src/greenflux/studies/mpc_physics_sweep.py` — the same `make_plan_remaining(mode, path)`
  treatment and the four-mode loop; `aggregate_physics_results` tolerates legacy 3-mode payloads.
- `tests/test_receding_horizon.py` — updated mode-string stubs, the four-mode
  `monte_carlo_modes` test, and the new `AdaptiveModeReportingTest` (same-harness scoring, mode
  divergence reported / not hidden).

## Verification

- `.venv/bin/python -m pytest tests/test_receding_horizon.py tests/test_physics_sweep.py tests/test_study_runner_dispatch.py tests/test_conditioned_ensemble.py tests/test_architecture.py tests/test_stochastic_planning.py -q`
  → **102 passed**.
- `git diff --quiet -- src/greenflux/analysis/scenarios.py src/greenflux/analysis/weather_process.py src/greenflux/analysis/stochastic_planning.py src/greenflux/studies/params.py src/greenflux/studies/planning_common.py` → exit 0 (protected modules byte-identical).
- `git diff --check` → clean; all modified files parse.

## Exact Public API

- `receding_horizon.MODES` = `("open_loop", "stochastic_mpc", "deterministic_mpc", "adaptive_mpc")`.
- `monte_carlo_modes(..., make_plan_remaining, ...)` calls `make_plan_remaining(mode, path)` for
  the replanning modes (mode string, not a bool).
- `make_plan_remaining(mode: str, path=None)` (both `runners.py` and `mpc_physics_sweep.py`):
  accepts exactly `stochastic_mpc` / `deterministic_mpc` / `adaptive_mpc`; the adaptive branch
  uses the conditioned ensemble + affine LP; `plan_remaining.effective` records
  `{"conditioned": bool, "adaptive_effective": "full" | "plain_lp" | "incumbent_ensemble" | "n/a"}`.
- `_mode_divergence` adds `adaptive_vs_stochastic_mpc_differ` and the adaptive pairs.
- `aggregate_physics_results` aggregates only the modes present in the payload.

## Measured Evidence

- **Same-harness scoring**: `run_closed_loop(mode="adaptive_mpc", ...)` returns a
  `RecedingHorizonResult` with the same economics/delivery shape as the other modes.
- **Four-mode Monte Carlo**: `monte_carlo_modes` reports `per_mode_mean`/`per_mode_std` for all
  four modes on the same realized paths.
- **Mode divergence**: `_mode_divergence` reports `adaptive_vs_stochastic_mpc_differ` True when
  the modes commit different plans and False (surfaced, not hidden) when identical.
- **Branch-selection rule preserved**: affine + disturbances apply only on `adaptive_mpc`; the
  other modes use the conditioned ensemble (when configured) but never affine; the mean-collapse
  branch sets `scenario_disturbances=None`.
- **Per-arm configuration surfaced**: each mode's summary carries `plan_configuration`
  (`conditioned` / `adaptive_effective`), so the single-physics and cross-season arms (path=None)
  cannot be misreported as fully adaptive.

## Decisions

- The `make_plan_remaining` signature changed from `(stochastic: bool, path=None)` to
  `(mode: str, path=None)`; the incumbent modes' branch logic is unchanged, so the two-stage path
  stays byte-identical when the options are off (the 04-04 gate asserts this on the real instance
  against the recorded reference).
- `open_loop` is mapped to a `stochastic_mpc` plan_remaining stand-in (never invoked by
  `run_closed_loop`), per the plan-critique mode-guard resolution.
- The mode guard and the `adaptive_effective` chain live inside the runner closures and are not
  directly unit-testable; they are exercised end-to-end by the 04-04 parity gate, which asserts
  `adaptive_vs_stochastic_mpc_differ` on the real instance (a `false` there is a `BLOCKED` gate).

## Issues

None.

## Errors

None.
