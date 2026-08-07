# Plan 04-01 Summary: Affine decision-rule LP formulation

## Result

**Status**: Complete
**Wave**: 1
**Agent**: engineering-ai-engineer (executed in-session per the copilot-cli adapter)
**Completed**: 2026-08-07

## Agent Selection Rationale

| Candidate | Semantic | Heuristic | Memory | Total | Source |
|-----------|----------|-----------|--------|-------|--------|
| engineering-ai-engineer | strong | direct LP/convex-optimisation fit | 0 | high | plan assignment |
| testing-qa-verification-specialist | strong | parity/causality evidence gate | 0 | high | mandatory QA role |

- **Task type detected**: LP/optimisation, affine decision rules, statistical parity testing
- **Confidence**: HIGH
- **Adapter**: copilot-cli (sequential, in-session execution)
- **Model tier**: execution

## Completed Tasks

- Task 0: Captured the pre-Phase-4 two-stage reference (`outputs/planning/two_stage_reference.json`)
  before the first edit to `stochastic_planning.py`; appended the `.gitignore` negation.
- Task 1: `PlanningInputs.affine_rule` / `scenario_disturbances` with validation, the
  `DISTURBANCE_CHANNELS` contract, and `_causal_mask`.
- Task 2: `_assemble_affine` (causal levers `u_{r,s} = a_r + B_r @ (causal_mask * w_s)`), bounded
  intercepts, `_Assembled.affine` B handles, WS/EEV guards, `fixed_plan` pins `a` and zeroes `B`.
- Task 3: 9-test `AffineDecisionRuleTest` — zero-disturbance parity, validation errors, causal
  mask shape, applied regime-0 lever scenario-independence, LP + determinism, mechanism on an
  asymmetric 95/19 off-take instance, single-regime inert, off-path-ignored disturbances, and
  WS/EEV raise under affine.
- Task 4: Full verification green (101 passed, 44 subtests).

## Files Modified

- `src/greenflux/analysis/stochastic_planning.py` — +342 lines (additions only; the two-stage
  branch is byte-identical).
- `tests/test_stochastic_planning.py` — 9-test affine suite.
- `outputs/planning/two_stage_reference.json` — the recorded pre-Phase-4 two-stage baseline.
- `.gitignore` — append-only negation for the reference.

## Verification Results

- `.venv/bin/python -m pytest tests/test_stochastic_planning.py tests/test_cost_to_go.py tests/test_planning_scenarios.py tests/test_architecture.py tests/test_weather_process.py -q`
  → 101 passed, 44 subtests passed.
- `git diff --quiet -- src/greenflux/analysis/scenarios.py` → exit 0 (protected baseline).
- `git diff --check` → clean. Affine suite: 9 passed.

## Measured Evidence

- **Bit-for-bit**: affine-on with zero disturbances ≡ two-stage solve (margin and levers within
  1e-6) — the strong B=0 ⇒ baseline guarantee.
- **Causality**: `_causal_mask(4,3)` row 0 all-zero; the applied regime-0 lever is
  scenario-independent at the solution (regime 0 cannot see future disturbances).
- **Mechanism**: on an asymmetric 95/19 cumulative-off-take instance with active light, future
  adaptivity drops the total committed light from 4 regimes at max to 1 (later regimes react to
  what is observed), while the applied regime-0 lever can sit at a bound — the declared
  non-anticipativity limit. The real-instance measurement is the 04-04 gate's controlled arm.

## Key Decisions

- Affine rule is a separate assembly with bounded intercepts (keeps the LP bounded when
  disturbances are nonzero).
- WS/EEV raise under affine (a collapsed ensemble cannot carry affine disturbances).
- Real-instance `a_0` movement is measured in the 04-04 gate; the unit suite pins the mechanism.

## Issues Encountered

None.

## Escalations

None.

## Handoff Context

- **Key outputs**: the affine LP branch, the disturbance contract, the causal mask, and the
  recorded pre-Phase-4 two-stage reference.
- **Decisions made**: causal levers (regime r reacts only to j < r); reported plan is the
  intercept vector; WS/EEV guarded.
- **Open questions**: the real-instance `a_0` movement is measured by Plan 04-04's
  `affine_on_vs_off_same_ensemble` arm (needs simulator-calibrated coefficients).
- **Conventions established**: affine-off is bit-for-bit by construction (additions only);
  causality tested as applied-lever scenario-independence, not `a_0`-invariance.

## Requirements Covered

- R4: affine decision rules in the planning LP behind an explicit option (defaults off).
- R5: the formulation half — the closed-loop mode that consumes it is Plan 04-03.
