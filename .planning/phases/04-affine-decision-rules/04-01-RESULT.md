# Plan 04-01 Result

**Status**: Complete

## Files

- `src/greenflux/analysis/stochastic_planning.py` — the causal affine decision-rule branch
  behind `affine_rule` (defaults off): `DISTURBANCE_CHANNELS` / `N_DISTURBANCE_CHANNELS`,
  `PlanningInputs.affine_rule` / `scenario_disturbances` with validation, `_causal_mask`,
  `_assemble_affine`, `_Assembled.affine` (B handles), and the WS/EEV guards.
- `tests/test_stochastic_planning.py` — 9-test `AffineDecisionRuleTest` (parity, validation,
  causality mask, applied-lever scenario-independence, LP/determinism, mechanism, single-regime
  inert, off-path-ignored, WS/EEV raise).
- `outputs/planning/two_stage_reference.json` — the pre-Phase-4 two-stage reference (Task 0),
  captured before the first edit to `stochastic_planning.py`.
- `.gitignore` — append-only negation for the reference artifact.

## Verification

- `.venv/bin/python -m pytest tests/test_stochastic_planning.py tests/test_cost_to_go.py tests/test_planning_scenarios.py tests/test_architecture.py tests/test_weather_process.py -q`
  → **101 passed, 44 subtests passed**.
- Affine suite alone: 9 passed.
- `git diff --quiet -- src/greenflux/analysis/scenarios.py` → exit 0 (protected baseline
  byte-identical).
- `git diff --check` → clean. `stochastic_planning.py` diff is additions-only (+342 lines, no
  deletions in the two-stage branch).
- Reference git-tracked via `!outputs/planning/two_stage_reference.json`; scratch probe ignored.

## Exact Public API

- `PlanningInputs.affine_rule: bool = False`, `PlanningInputs.scenario_disturbances:
  tuple[np.ndarray, ...] | None = None` (validated when `affine_rule=True`).
- `DISTURBANCE_CHANNELS = ("temperature_c", "solar_mol_m2_day", "gas_price_log")`,
  `N_DISTURBANCE_CHANNELS = 3`.
- `_causal_mask(n_regimes, n_channels=3) -> np.ndarray` — row r is 1 only for `j < r` columns.
- `_assemble_affine(cp, scenarios, inputs, *, fixed_plan=None)` — the affine assembly.
- `_Assembled.affine` — `(B_temperature, B_light, B_co2)` handles (None on the two-stage path).
- `solve_mean_value_plan` / `wait_and_see_value` / `stochastic_value_metrics` raise
  `ValueError` under `affine_rule=True`.

## Measured Evidence

- **Bit-for-bit (affine-on zero ≡ off)**: at zero disturbances the affine solve reproduces the
  two-stage margin and per-regime levers within 1e-6 on the 8-day/2-regime instance.
- **Causality**: `_causal_mask(4, 3)` row 0 all-zero; row r non-zero only for `j < r`; the
  applied (regime-0) lever is scenario-independent at the solution.
- **LP + determinism**: affine solves report `optimal` and are identical across two runs.
- **Mechanism (asymmetric 95/19 off-take, active light)**: with future-regime adaptivity the LP
  commits light only in the applied regime and leaves later regimes to react to what is observed
  (total committed light drops from 4 regimes at max to 1); the applied regime-0 lever itself can
  sit at a bound — the declared non-anticipativity limit (regime 0 is a constant `a_0`). The
  real-instance measurement with the simulator-calibrated coefficients is the 04-04 gate's
  `affine_on_vs_off_same_ensemble` arm.

## Decisions

- The affine rule is a separate assembly (`_assemble_affine`) with the intercepts bounded exactly
  as the two-stage levers, keeping the LP bounded when disturbances are nonzero.
- `fixed_plan` under affine pins `a` and zeroes `B` (evaluating the baseline/intercept part of
  the policy), so EEV-style evaluation stays honest.
- WS/EEV raise under affine (a collapsed ensemble cannot carry affine disturbances) — a loud
  refusal rather than a wrong-number silent read.
- Real-instance `a_0` movement is measured in the 04-04 gate (needs simulator-calibrated
  coefficients); the unit suite pins the mechanism's existence and direction synthetically.

## Issues

None.

## Errors

None.
