---
phase: 5
slug: recalibration-and-promotion
status: draft
nyquist_compliant: true
wave_0_complete: false
created: 2026-06-22
---

# Phase 5 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | pytest 7.x (via `dev` extra) |
| **Config file** | none committed — `pytest` discovers `tests/` |
| **Quick run command** | `uv run --extra dev --extra simulation --extra data --extra optimization python -m pytest tests/test_greenlight_periods.py tests/test_greenlight_drift.py tests/test_cli_solver_default.py tests/test_multiperiod_calibration.py -q` |
| **Full suite command** | `uv run --extra dev --extra simulation --extra data --extra optimization --extra config python -m pytest tests/ -q` |
| **Estimated runtime** | fast subset ≲ 60 s (passthrough/drift/CLI/staged-smoke unit tests on short synthetic `_record` fixtures); the Optuna recalibration (CAL-01) and 14-window audit (CAL-03) runs are out-of-band command-output verifications, NOT part of the latency-bounded unit subset |

---

## Sampling Rate

- **After every task commit:** Run the quick run command
- **After every plan wave:** Run `uv run --extra dev --extra simulation --extra data --extra optimization --extra config python -m pytest tests/ -q`
- **Before `/gsd-verify-work`:** Full suite must be green AND the Phase 3 parity gate must remain passing (`uv run --extra dev --extra simulation --extra data python -m pytest tests/test_ivp_parity.py -m "not slow" -q`)
- **Max feedback latency:** 60 seconds — bounds the fast unit subset (passthrough, drift, CLI-default, staged-Optuna-IVP smoke, audit-delta smoke) run after every task commit. The long recalibration/audit invocations (05-03 Task 1/2, 05-04 Task 2) are command-output verifications producing committed artifacts and are explicitly OUTSIDE this latency bound.

---

## Per-Task Verification Map

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 05-01-01 | 01 | 1 | CAL-01 | T-05-01 | Integrity: `ivp_options=None` keeps explicit replay byte-stable (passthrough-spy) | unit | `uv run --extra dev --extra simulation --extra data --extra optimization python -m pytest tests/test_greenlight_periods.py tests/test_multiperiod_calibration.py -x -q` | ❌ W0 (05-01 creates) | ⬜ pending |
| 05-01-02 | 01 | 1 | CAL-02 | T-05-01 | Integrity: comparator reads reported RMSE only, no new `max(0.0,…)` guard | unit | `uv run --extra dev --extra simulation --extra data python -m pytest tests/test_greenlight_drift.py -x -q` | ❌ W0 (05-01 creates) | ⬜ pending |
| 05-01-03 | 01 | 1 | CAL-04 | T-05-01 | Integrity: CLI default flip scaffolded as strict-xfail; `--solver fixed` determinism preserved | unit | `uv run --extra dev python -m pytest tests/test_cli_solver_default.py -q && uv run --extra dev python -c "import ast; ast.parse(open('examples/measure_ivp_trial_cost.py').read()); print('benchmark script parses')"` | ❌ W0 (05-01 creates) | ⬜ pending |
| 05-02-01 | 02 | 2 | CAL-02 | T-05-02-01 | Integrity: runner reads params immutably; explicit project profiles untouched | command-output (committed artifact) + unit | `uv run --extra simulation --extra data --extra optimization python examples/run_ivp_drift_check.py --data-root data/raw && uv run --extra dev python -m pytest tests/test_greenlight_drift.py -q` | ❌ W0 (05-01 creates test; 05-02 adds artifact assertion) | ⬜ pending |
| 05-02-02 | 02 | 2 | CAL-02 | T-05-02-01 | Integrity: blocking go/no-go reads committed ratio artifact before recalibration | checkpoint:human-verify | manual — inspect `outputs/calibration/ivp_drift_check.json` (`within_115pct` true for HPS+LED) | N/A (checkpoint) | ⬜ pending |
| 05-03-01 | 03 | 3 | CAL-01 | T-05-03-02 | Integrity: IVP params written to SEPARATE artifacts; `git diff --stat projects/` empty (A4) | command-output (committed artifact) + unit smoke | `uv run --extra dev --extra simulation --extra data --extra optimization python -m pytest tests/test_multiperiod_calibration.py -k "ivp" -q` | ❌ W0 (05-01 creates test file; 05-03 adds smoke case) | ⬜ pending |
| 05-03-02 | 03 | 3 | CAL-01 | T-05-03-01 | Integrity: explicit re-run uses `ivp_options=None`, `integration_substeps` unchanged (byte-stable) | command-output (committed artifact) | `uv run --extra simulation --extra data --extra optimization python examples/recalibrate_greenlight_ivp.py --data-root data/raw --skip-optuna-if-cached && uv run --extra dev python -c "import json; d=json.load(open('outputs/calibration/ivp_explicit_degradation.json')); assert {'HPS','LED'} <= set(d); print('degradation artifact present for both installations')"` | ❌ W0 (05-03 creates artifact) | ⬜ pending |
| 05-03-03 | 03 | 3 | CAL-01 | T-05-03-01 | Integrity: blocking accept gate reads degradation artifact before promotion | checkpoint:human-verify | manual — inspect `ivp_params_{hps,led}.json` + `ivp_explicit_degradation.json` (`within_15pct` true for both) | N/A (checkpoint) | ⬜ pending |
| 05-04-01 | 04 | 3 | CAL-03 | T-05-04-02 | Integrity: audit only READS `*_clipping_*` counts; no new `max(0.0,…)` clamp | unit (flips 05-01 strict-xfail) | `uv run --extra dev python -m pytest tests/test_examples.py -k "audit" -q` | ❌ W0 (05-01 creates test case; 05-04 flips it) | ⬜ pending |
| 05-04-02 | 04 | 3 | CAL-03 | T-05-04-01 | Integrity: deltas framed as relative reductions (no sink/clip equivalence claim, Pitfall 3) | command-output (committed artifact) | `uv run --extra simulation --extra data python examples/audit_calibration_out_of_sample.py --data-root data/raw --max-periods 14 --stride-days 8.0 --ivp && uv run --extra dev python -c "import json; d=json.load(open('outputs/calibration/ivp_audit_14window.json')); assert {'HPS','LED'} <= set(d); assert all('needle_reduction' in d[inst] and 'ringing_reduction' in d[inst] for inst in ('HPS','LED')); print('audit deltas present for both installations')"` | ❌ W0 (05-04 creates artifact) | ⬜ pending |
| 05-04-03 | 04 | 3 | CAL-03 | T-05-04-01 | Integrity: blocking gate validates metric semantics + sign vs docs before they are cited | checkpoint:human-verify | manual — inspect `outputs/calibration/ivp_audit_14window.md` (both needle + ringing reductions present, framed as IVP-vs-coarse) | N/A (checkpoint) | ⬜ pending |
| 05-05-01 | 05 | 4 | CAL-04 | T-05-05-01 | Integrity: only argparse default flips; `--solver fixed` stays byte-stable for dataset generation | unit (flips 05-01 strict-xfail) | `uv run --extra dev python -m pytest tests/test_cli_solver_default.py -q` | ✅ (05-01 created; flips here) | ⬜ pending |
| 05-05-02 | 05 | 4 | CAL-04 | T-05-05-03 | Integrity: stale docs table REPLACED (not appended); benchmark sourced from committed artifacts | command-output (full suite + parity gate) | `uv run --extra dev --extra simulation --extra data --extra optimization --extra config python -m pytest tests/ -q && uv run --extra dev --extra simulation --extra data python -m pytest tests/test_ivp_parity.py -m "not slow" -q` | ✅ (docs + full suite) | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

> Long recalibration/audit runs (CAL-01 → 05-03-02, CAL-03 → 05-04-02) are command-output
> verifications producing committed artifacts (param sets, degradation/audit JSON), not
> latency-bounded unit tests — each carries its concrete example invocation + artifact
> assertion. Every wave still keeps at least one fast unit/regression test: Wave 1 the
> passthrough/drift/CLI scaffolds, Wave 2 the drift artifact assertion, Wave 3 the
> staged-IVP smoke + audit-delta smoke, Wave 4 the CLI-default test.

---

## Wave 0 Requirements

Wave 0 = Plan 05-01 (the interface-first wave). The test stubs it creates:

- [ ] `tests/test_greenlight_drift.py` — drift comparator stub (CAL-02): asserts `greenlight_ivp_drift_check` computes the 115% gate boolean over the OOS split on a short synthetic fixture; skips cleanly without scipy
- [ ] `tests/test_cli_solver_default.py` — CLI default-is-`ivp` stub (CAL-04) marked `xfail(strict=True)` until 05-05 flips the default, PLUS the `--solver fixed` determinism case as a plain pass
- [ ] `tests/test_cli_solver_default.py` `--solver fixed` case — guards the explicit fixed-step path remains selectable/deterministic post-promotion
- [ ] Phase 3 parity gate (`tests/test_ivp_parity.py`) — kept green, not edited; the regression guard for every accuracy/promotion claim
- [ ] `tests/test_greenlight_periods.py` (new) + IVP-path case in `tests/test_multiperiod_calibration.py` — fixtures/markers for the staged-Optuna-IVP recalibration entry point (CAL-01), gated on `optuna` AND `scipy` `find_spec`
- [ ] `tests/test_examples.py` audit-delta-key smoke case (CAL-03) marked `xfail(strict=True)` until 05-04 adds the IVP arm — asserts the future `needle_reduction`/`ringing_reduction` keys
- [ ] `examples/measure_ivp_trial_cost.py` — trial-cost micro-benchmark (sizes the Optuna budget for 05-03; timed script, not in the pytest suite)

*Six test gaps from RESEARCH.md "Validation Architecture" are all scaffolded by 05-01 Tasks 1–3; the two strict-xfail scaffolds (audit-delta keys, CLI default-is-ivp) assert the not-yet-existing future state so they genuinely XFAIL until their flips in 05-04 / 05-05.*

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|
| Drift go/no-go for recalibration | CAL-02 | Blocking checkpoint reading the committed ratio artifact (Assumption A1 — empirical) | Open `outputs/calibration/ivp_drift_check.json`; confirm `within_115pct` true for HPS+LED; approve to unblock 05-03 |
| Optuna recalibration convergence + IVP-specific param set produced | CAL-01 | Long out-of-band run (~minutes–hours); not a unit test | Run `examples/recalibrate_greenlight_ivp.py` with ≥12 periods; confirm convergence + written `ivp_params_{hps,led}.json`; confirm `git diff --stat projects/` empty |
| Explicit-degradation ≤15% acceptance | CAL-01 | Blocking checkpoint reading the degradation artifact (Assumption A2 — empirical) | Open `outputs/calibration/ivp_explicit_degradation.json`; confirm `within_15pct` true for both installations |
| Adaptive-accuracy gain documented (venting-needle + condensation-ringing reduction) | CAL-03 | Requires the 14-window audit run and human reading of the documented deltas | Run the audit with the IVP arm; confirm venting-needle and supersaturation-ringing reductions are quantified in `ivp_audit_14window.md` and corroborate `docs/numerical_solvers.md` |

*Automated thresholds (115% drift gate, ≤15% explicit degradation) are empirical and only knowable by running — captured as assertions in the committed artifacts once measured.*

---

## Validation Sign-Off

- [x] All tasks have `<automated>` verify or Wave 0 dependencies
- [x] Sampling continuity: no 3 consecutive tasks without automated verify
- [x] Wave 0 covers all MISSING references
- [x] No watch-mode flags
- [x] Feedback latency < 60s (fast unit subset; long recalibration/audit runs are out-of-band command-output verifications by design)
- [x] `nyquist_compliant: true` set in frontmatter

**Approval:** validated (planner sign-off; `wave_0_complete` flips true once 05-01 executes)
