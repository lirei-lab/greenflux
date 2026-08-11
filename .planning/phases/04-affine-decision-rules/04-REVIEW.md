# Phase 4: Affine decision rules — Review Summary

## Result: PASSED

- **Cycles used**: 3 of 3
- **Reviewers**: `testing-qa-verification-specialist` (evidence integrity), `engineering-ai-engineer`
  (LP formulation), `engineering-senior-developer` (harness integration), `data-analytics-engineer`
  (measurement & artifact validity) — a dynamic panel with non-overlapping domain rubrics
- **Completed**: 2026-08-11
- **Commits**: `a30da32` (cycle 2 fixes), `6196572` (cycle 3 fixes), `28fc63c` (artifact regenerated
  from a clean tree)

## Findings summary

| | Cycle 1 | Cycle 2 | Cycle 3 | Total |
|---|---|---|---|---|
| Blockers found | 8 | 3 | 0 | **11** |
| Blockers resolved | 8 | 3 | — | **11** |
| Warnings found | 15 | 12 | 2 | **29** |
| Warnings resolved | 15 | 12 | 0 | **27** |
| Suggestions | 9 | 6 | 15 | 30 |

Two warnings are open and recorded as Phase 5 carry-ins (see **Open items**).

## Success criteria — all met, verified independently

| # | Criterion | Evidence |
|---|---|---|
| 1 | Stays LP/conic and solves deterministically | `is_dcp() = True`, objective `is_pwl()` and not quadratic, **0 of 28 constraints non-affine** — checked structurally, not by solver status. Two independent full gate runs differ only inside `timing_s` and the git-provenance block. Scope stated honestly: same solver build, same host; `cross_solver_objective_spread_observed = 1.9e-06 > REFERENCE_TOLERANCE = 1e-06`, so **not backend-portable** |
| 2 | A new closed-loop mode scored by the existing harness on the same paths and seeds | `adaptive_mpc` in `MODES` (one definition); the gate calls the **shipped** `planning_common.make_mode_plan_remaining`, not a copy; both arms consume the same realized paths, planner seeds and ensemble, with `affine_rule` the only differing factor |
| 3 | The two-stage path is bit-for-bit unchanged when the option is off | QA loaded `stochastic_planning.py` **as it exists at `4cbd35f4`** (pre-Phase-4, sha256-verified) and re-solved: margin `-22.820502837750922`, and delta exactly `0.0` on the margin and all three 112-regime plan vectors. Corroborated at the canonicalized HiGHS problem-data level (`np.array_equal` on `c, A, b, G, h`) across 11 configurations |

## The finding that changed the phase

Cycle 1 established that the affine rule as originally formulated was **unidentifiable against the
scenario tree**: the masked regressor block reaches rank `n_scenarios − 1 = 19` by regime 15 of 112,
making `u_{r,s}` unrestricted per-scenario recourse for 87 % of the horizon. The solve consequently
captured **99.74 %** of the wait-and-see bound (`RP −22.8205`, `AFF −21.1472`, `WS −21.1428`).

The reported `+1.673` was therefore an in-sample relaxation gap, non-negative by construction, and
`04-CONTEXT.md`'s claim that the formulation "bounds the value of going multistage from below" was
false — it was a near-*upper* bound. Cycle 2 added out-of-sample evaluation and settled it: with
`(a, B)` pinned and scored on fresh ensembles, **the unrestricted rule loses to the two-stage plan**.

Two second-order lessons came out of the same thread and both are now encoded in the gate:

- **Rank saturation is sufficient for collapse, never a certificate against it.** `L = 7` saturates
  no regime yet carries an overfit gap of `1.06`; a 6-scenario probe with 0/4 saturated regimes still
  matched full perfect foresight to `1.8e-15`. The gate therefore selects on the **overfit gap**, not
  on saturation.
- **The value-mechanism test was measuring its own fixture.** At `S = 2` the affine class *is*
  perfect foresight (`S − 1 = 1`), so the test passed on a degenerate policy class and would have
  kept passing with the lookback machinery deleted. Rebuilt at `S = 8` with a binding lamp bound,
  asserting the sandwich `two_stage < affine_L < full_recourse_bound` — strict by `0.12` and `0.056`
  against `1.8e-15` solver noise, and failing on three independent assertions under a bypass.

**Outcome**: the rule is now restricted by `affine_lookback_regimes` (gate value **2**), which wins
out of sample by `+1.388` (95 % CI `[+1.200, +1.577]`, t = 16.18, p = 5.1e-09, n = 12) against a
two-stage control on the same fresh ensembles.

## Blockers by cycle

### Cycle 1 (8)

| # | Blocker | Resolution |
|---|---|---|
| B1 | Hazard 3 unresolved — `affine_rule` a no-op unless `use_weather_process=True`; Phase 5's (incumbent sampler × affine planner) cell unreachable | `ensemble_disturbances` computed on both sampler branches; all four cells verified reaching the LP |
| B2 | `adaptive_mpc` byte-identical to `stochastic_mpc` at every `path=None` site, so `adaptive_vs_stochastic_mpc_differ` was structurally always `false` in real study output | Root cause was B1; `_mode_divergence` now emits `null` + reason where the comparison cannot be true |
| B3 | The gate proved a *private copy* of the harness planner — which had already drifted (missing `_forecast_center`) — so the shipped adaptive branch executed in no test and no gate | One shared `make_mode_plan_remaining`; gate and both sweeps call it; tests drive the real builder |
| B4 | The rule is unidentifiable; `+1.673` is in-sample EVPI; "bounds from below" falsified | Lookback window, structurally-declared `B`, out-of-sample evaluation (see above) |
| B5 | The `w − w̄` centring contract unenforced; the tie-break priced the intercept, so the value-mechanism test measured an artifact | Probability-weighted zero-mean check; tie-break moved onto the realized levers; test rebuilt |
| B6 | Decomposition arms unsupported — ensemble arm below its own noise floor, floor was n=1, arm varied four factors | 12-replicate floor; seed-paired arm with a sampled path and swept depth |
| B7 | The substituted obligation (`cdd 140` vs `300`, one contract replacing nine) absent from the tracked artifact | Full `overrides`, `obligation_substitution`, `instance_selection` serialized; claim rescoped to structural existence |
| B8 | No Phase 5 handoff — no per-path margins, no pairing, no variance, no sigmas | `phase_5_handoff` with pairing schema, per-path outcomes, unit map, noise-floor replicates, sigmas |

### Cycle 2 (3)

| # | Blocker | Resolution |
|---|---|---|
| N1 | **Regression introduced by the cycle-1 fix**: the `options_off` skip desynchronised the macro and physics mode sets, so `surrogate_bias` raised `KeyError: 'adaptive_mpc'` for all three tracked physics-sweep studies — *after* the hour-long sweep completed. The 983-test suite was green | Skip reverted; key sets intersected with omissions named; `MODES` de-duplicated to one definition; 4 mutation-verified tests |
| N2 | The ensemble arm's SE replicated the ensemble seed while the effect is a property of the conditioning path — the reported "9.6 σ" understated the relevant SE by 2.5–3.8× and the sign flipped path to path | 12-path sweep; between-path statistic is the headline; within-path SE demoted to a labelled diagnostic |
| N3 | That effect was a level shift by the drawn path's season anomaly (`sample_ensemble` ignores `state.day_index`), labelled as horizon conditioning | Relabelled with `season_offset_shift_c` and its correlation (r = 0.79–0.89); mechanism stated |

## Recurring failure mode

Three of the four reviewers independently flagged that all four execution plans reported
**"Issues Encountered: None"** across 3,125 inserted lines, and each found real omissions the plans
had silently dropped. The same pattern recurred *inside* the fix cycles: a metric that could not
fire, a test that could not fail, an SE over the wrong replication unit — each time one level down
from where it was last fixed. Six such traps were found and closed:

- `adaptive_vs_stochastic_mpc_differ` structurally always `false` → then `plans_differ` reintroduced
  it one key over
- `n_degenerate_regimes` could not fire in any shipped configuration (the scenario-constant gas
  channel masked every dead weather regressor) → replaced with a per-column indicator
- the adaptive determinism test could not fail (saturated fixture) → rebuilt interior, with a guard
  that fails loudly on re-saturation
- the docstring self-check was tautological (`assert d['verdict'] in doc`, and both verdict strings
  are literals in the file) → re-reads the artifact, verified failing on 8 mutated scalars
- the value-mechanism test measured perfect foresight → rebuilt at `S = 8`
- the ensemble arm's SE → between-path replication

**Convention worth carrying forward**, extending the Phase 1/2 rule already in `STATE.md` ("every
verdict-deciding diagnostic carries a control arm"): *every verdict-deciding diagnostic must also be
shown capable of returning the other answer.* Mutation-testing became the standard of evidence in
cycles 2 and 3 and caught what assertion-reading did not.

## Reviewer verdicts

| Reviewer | Cycle 1 | Cycle 2 | Cycle 3 | Key observation |
|---|---|---|---|---|
| `testing-qa-verification-specialist` | NEEDS WORK | NEEDS WORK | **PASS** | Closed the one gap the gate structurally cannot: re-solved on the pre-Phase-4 module itself, delta `0.0` |
| `engineering-ai-engineer` | NEEDS WORK | NEEDS WORK | **PASS** | Found the identifiability collapse; verified the tie-break is one form/sign/basis at all three sites (residual `3.6e-15`) |
| `engineering-senior-developer` | NEEDS WORK | NEEDS WORK | **PASS** | Found the hazard-3 coupling and the `KeyError` regression; mutation-verified seven defects |
| `data-analytics-engineer` | NEEDS WORK | NEEDS WORK | **PASS** | Recomputed every shipped statistic from raw values to floating-point identity; upheld both fix-agent corrections to its own findings |

## Open items — carried to Phase 5

Two warnings survive review, both record-level. Neither affects the code, the gate's verdict, or any
reported number.

1. **The artifact claims reproducibility it cannot deliver.**
   `provenance.code_sha256_matches_commit_note` states that when all seven hashes match, "the
   artifact IS reproducible from that commit". The gate's instance —
   `studies/offtake_two_layer/study.json` — is **gitignored** (`.gitignore:66`), as is `data/raw`.
   The weather is hash-guarded (`days_sha256_ok`), but the study definition (seed 7,
   `n_scenarios=20`, `cdd_required=300`, the nine contracts, lever bounds, `tie_break_weight`) is
   neither tracked nor hashed. **Fix**: record `provenance.study_sha256 =
   34b735f3af4b705644cc72b830c2b57d791a932cf77ba6ccfb9defcc13fdeb59`, block on it as the days hash
   is blocked on, and reword the note to "reproducible from that commit **plus the untracked
   instance inputs**, whose hashes are recorded here."

2. **The artifact is not valid JSON.**
   18 bare `NaN` literals; `JSON.parse` rejects it. CPython's `json` accepts them, which is why the
   gate's own re-read and self-check pass. This is the Phase 5 handoff artifact, so any non-Python
   consumer will reject it. **Fix**: `json.dumps(..., allow_nan=False)`, emitting `null` for the
   degenerate `t`/`p`/`ci95_*`/`correlation` values already flagged `degenerate_sample: true`.

Also worth a look before Phase 5 leans on it: `lookback_effect_on_closed_loop.difference` pools two
`stochastic_mpc` rows that are lookback-invariant *by construction* into an n=4 paired t-test. The
conclusion is unchanged (adaptive-only gives the same t = 1.0, not significant), but it is the same
wrong-replication-unit class as blocker N2.

## Suggestions (recorded, not required)

- `_docstring_self_check` uses substring containment, so a value whose `repr` is a **prefix** of the
  recorded one passes silently (demonstrated with a 6-ulp change). Match on a delimiter.
- The `affine_stays_lp` block records no LP-ness evidence — only solver status. Success criterion 1
  is currently evidenced by a key name. Record `is_dcp()`, `is_pwl()`, `is_quadratic()` and the
  non-affine constraint count, and block on them.
- Nothing in the 1020-test suite pins the two-stage margin; the only protection is a manually-run
  ~350 s gate. Add a fast test pinning a small two-stage instance so a future `_scenario_economics`
  edit is caught by the suite.
- `04-CONTEXT.md` says the off path is "byte-identical … by construction". It is not — `_assemble`
  was refactored and now shares `_scenario_economics` with the affine branch. The guarantee holds
  empirically, but the wording should say so.
- The gas channel is one horizon-wide scenario constant replicated into every regime, so the uniform
  `j < r` mask hands regime 1 the whole horizon's price. Documented as a declared limit; deciding
  between deterministic known-at-replan data and a per-regime price path is open.
- Offset-regression intercepts ship without uncertainty while every other estimate carries t/p/CI.
- Two stale quoted ranges ("~0.06" overfit headroom, "3-5x" SE understatement) predate the tie-break
  fix and the 12-path replication.
- Pre-existing and **out of scope**, confirmed present at `76504fa~1` and neither fixed nor grown:
  `run_anomaly_study` references an undefined `weather` (`F821` ×2, so any call raises `NameError`),
  and `runners.py` carries 11 unused imports.

## Post-review polish

Skipped deliberately. The phase already went through three fix cycles touching every file in scope,
including a ~250-line extraction from the assembly path, and the binding invariant is a bit-for-bit
two-stage margin protected only by a manually-run gate. A cosmetic pass here buys little and risks
the one thing the phase must not break. The polish-shaped items the reviewers did find are recorded
under **Suggestions** above.

## Test state at completion

`1020 passed, 1 skipped, 76 subtests` (`python -m pytest tests/`). Gate: `status: PASS`, exit 0,
no blockers, `total_s ≈ 341`. `analysis/scenarios.py` and `analysis/weather_process.py` byte-identical
to pre-Phase-4. Both tracked artifacts git-tracked and reproducible from `6196572` given the
untracked instance inputs.
