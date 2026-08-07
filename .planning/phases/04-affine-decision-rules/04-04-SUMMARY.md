# Plan 04-04 Summary — parity/determinism gate

## What this plan did

Wrote and ran the Phase 4 parity/determinism gate (`examples/run_affine_parity_gate.py`), which
closes Phase 4 by proving, on the REAL 112-day study instance (n_scenarios=20, seed=7):

1. **two_stage_off_stable** — the two-stage path reproduces the recorded pre-Phase-4 reference
   bit-for-bit (margin `-22.820502837750922`, deltas `0.0`) and is deterministic.
2. **affine_on_zero_equals_off** — the affine rule with zero disturbances equals the two-stage
   solve exactly (max deviation `0.0`).
3. **affine_stays_lp** — the affine-on solve is optimal and deterministic (margin
   `-21.14724282969794`); wall time (~92.5 s) and the causal rule-matrix norm (`803.93`) are
   recorded.
4. **controlled arms** — affine-on vs off (LP contribution `+1.673`), conditioned vs incumbent
   (ensemble contribution `+0.313`), and the stochastic-vs-stochastic RNG-noise baseline
   (`0.811`).
5. **adaptive_vs_stochastic_mpc_differ (HARD GATE)** — adaptive_mpc (affine + conditioned
   ensemble) commits different plans than stochastic_mpc on a reduced-horizon real closed loop
   (28-day/4-regime, 2 paths, `adaptive_effective="full"`).

Verdict: **PASS**.

## Key findings / decisions

- **Reference repair (the real "capture inconsistency")**: `two_stage_reference.json` recorded
  only 3 of 4 `MacroCoefficients` fields, missing `heating_offset_c_per_light_w`. Reconstructing
  it defaulted the offset to 0.0 and changed the solve (margin -29.88 vs true -22.82). Repaired
  by a deterministic full-pipeline re-capture (`heating_offset = 0.094`) recording all 4 fields;
  margin/plan bit-for-bit unchanged. The gate refuses any reference missing the 4th field.
- **Non-degenerate closed-loop config**: the reduced (28-day) closed loop uses a single
  obligation due at the horizon with cdd=140 (satisfiable at min temp), so the LP actually grows
  and the mode divergence is observable. (The study's own 300-cdd config on a short horizon is
  infeasible → all modes "do nothing" → false differ = degenerate, not a value verdict.)
- **Hard-gate semantics**: `adaptive_vs_stochastic_mpc_differ: false` would have been a BLOCKED
  verdict (the phase's value premise unverified) — it is now true.
- **Determinism**: all solver fields byte-identical across runs; only `wall_s` timing varies.

## Verification

- All six plan verification commands pass: gate exit 0 (PASS), artifact exists and is
  git-tracked (not ignored), JSON schema assertion PASS, `src/ tests/ studies/ docs/` clean,
  and `111 passed, 44 subtests passed` across
  `test_weather_process test_stochastic_planning test_receding_horizon test_planning_scenarios`.

## Handoff to Phase 5

- The gate is a correctness gate, NOT the Phase 5 (R6) value measurement: reduced horizon,
  n_realized_paths=2, linear surrogate plant. Phase 5 must measure the VALUE of the adaptive
  mode on the full configuration (the study's n_realized_paths=60, full 112-day closed loop,
  measured yield response).
- The divergence recorded here (two-stage commits more up-front light; affine commits moderate
  light and adapts week to week) is the mechanism Phase 5 quantifies in margin terms.
