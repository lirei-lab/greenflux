# Plan 04-03 Summary: Adaptive closed-loop mode

## Result

**Status**: Complete
**Wave**: 3
**Agent**: engineering-ai-engineer (executed in-session per the copilot-cli adapter)
**Completed**: 2026-08-07

## Agent Selection Rationale

| Candidate | Semantic | Heuristic | Memory | Total | Source |
|-----------|----------|-----------|--------|-------|--------|
| engineering-ai-engineer | strong | adaptive-control / harness fit | 0 | high | plan assignment |
| testing-qa-verification-specialist | strong | mode-divergence evidence gate | 0 | high | mandatory QA role |

- **Task type detected**: closed-loop mode wiring, integration, determinism
- **Confidence**: HIGH
- **Adapter**: copilot-cli (sequential, in-session execution)
- **Model tier**: execution

## Completed Tasks

- Task 1: `adaptive_mpc` in `MODES`; `monte_carlo_modes` runs four modes per path (mode-string
  passed to `make_plan_remaining(mode, path)`).
- Task 2: mode-based `make_plan_remaining` in `runners.py` (adaptive branch, replanning-mode
  guard, per-arm `effective` reporting) + the four-mode loops with `plan_configuration` surfaced
  in each summary; the same treatment in `mpc_physics_sweep.py` (with a mode-tolerant
  aggregator).
- Task 3: `_mode_divergence` adaptive coverage and the tests (four-mode Monte Carlo,
  same-harness scoring, mode-divergence reported / not hidden).

## Files Modified

- `src/greenflux/analysis/receding_horizon.py` — `MODES`, `monte_carlo_modes`, `MonteCarloResult`
  docstring.
- `src/greenflux/studies/runners.py` — `make_plan_remaining(mode, path)`, `_mode_divergence`,
  four-mode loops, per-arm `plan_configuration`.
- `src/greenflux/studies/mpc_physics_sweep.py` — the same treatment + mode-tolerant aggregator.
- `tests/test_receding_horizon.py` — updated stubs + the new adaptive mode tests.

## Verification Results

- `.venv/bin/python -m pytest tests/test_receding_horizon.py tests/test_physics_sweep.py tests/test_study_runner_dispatch.py tests/test_conditioned_ensemble.py tests/test_architecture.py tests/test_stochastic_planning.py -q`
  → 102 passed.
- Protected modules (`scenarios.py`, `weather_process.py`, `stochastic_planning.py`, `params.py`,
  `planning_common.py`) byte-identical; `git diff --check` clean.

## Measured Evidence

- `adaptive_mpc` is scored by the same harness (`run_closed_loop` / `monte_carlo_modes`) on the
  same paths and seeds.
- `_mode_divergence` reports `adaptive_vs_stochastic_mpc_differ` (true when different, surfaced
  when not — never hidden).
- The branch-selection rule is preserved: affine + disturbances apply only on `adaptive_mpc`.
- Per-arm `plan_configuration` (`conditioned` / `adaptive_effective`) is surfaced in each mode
  summary, so path=None arms are reported honestly.

## Key Decisions

- `make_plan_remaining` is now mode-string based; the incumbent branch logic is unchanged.
- `open_loop` maps to a never-invoked stochastic stand-in.
- The mode guard and `adaptive_effective` chain are closure-internal; they are exercised
  end-to-end by the 04-04 gate (which hard-gates `adaptive_vs_stochastic_mpc_differ`).

## Issues Encountered

None.

## Escalations

None.

## Handoff Context

- **Key outputs**: the `adaptive_mpc` mode scored by the harness, mode divergence reporting, and
  per-arm configuration surfacing.
- **Decisions made**: mode-string plumbing; affine confined to adaptive_mpc; open_loop mapped.
- **Open questions**: the 04-04 gate measures the real-instance `adaptive_vs_stochastic_mpc_differ`
  (a `false` there is a BLOCKED verdict) and records the adaptive mode's week-0 spread.
- **Conventions established**: the two-stage path stays the measuring stick (bit-for-bit asserted
  in 04-04 against the recorded reference).

## Requirements Covered

- R5: a new closed-loop mode (`adaptive_mpc`) scored by the existing harness on the same paths
  and seeds.
