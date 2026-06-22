---
phase: 5
slug: recalibration-and-promotion
status: draft
nyquist_compliant: false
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
| **Quick run command** | `pytest tests/ -k "solver or parity or calibration" -q` |
| **Full suite command** | `pytest tests/` |
| **Estimated runtime** | ~TBD (planner to confirm; Optuna/IVP recalibration runs are out-of-band, not in the unit suite) |

---

## Sampling Rate

- **After every task commit:** Run the quick run command
- **After every plan wave:** Run `pytest tests/`
- **Before `/gsd-verify-work`:** Full suite must be green AND the Phase 3 parity gate must remain passing
- **Max feedback latency:** {N} seconds (planner to set once suite runtime is measured)

---

## Per-Task Verification Map

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| {N}-01-01 | 01 | 1 | CAL-{XX} | — | N/A (offline scientific simulator) | unit | `{command}` | ✅ / ❌ W0 | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

> Planner: populate one row per task. Long recalibration/audit runs (CAL-01, CAL-03) are
> command-output verifications producing committed artifacts (param sets, audit JSON), not
> fast unit tests — mark them with their concrete `greenflux`/example invocation and the
> artifact assertion, and keep at least one fast unit/regression test per wave so feedback
> latency stays bounded.

---

## Wave 0 Requirements

- [ ] Test stubs for the pre-recalibration drift check (CAL-02) — assert IVP-with-existing-params OOS RMSE ≤ 115% of explicit on HPS and LED
- [ ] Test stub asserting CLI `--solver` default is `ivp` after promotion (CAL-04)
- [ ] Test stub guarding the explicit fixed-step path remains functional/deterministic post-promotion
- [ ] Regression guard that the Phase 3 parity gate still passes
- [ ] Fixtures/markers for the staged-Optuna IVP recalibration entry point (CAL-01)
- [ ] Audit-arm coverage for the 14-window IVP vs coarse-300s comparison (CAL-03)

*Six test gaps identified in RESEARCH.md "Validation Architecture" — confirm against the planner's task list.*

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|
| Optuna recalibration convergence + IVP-specific param set produced | CAL-01 | Long out-of-band run (~minutes–hours); not a unit test | Run the staged-Optuna IVP recalibration entry point with ≥12 periods; confirm convergence and a written IVP parameter artifact |
| Adaptive-accuracy gain documented (venting-needle + condensation-ringing reduction) | CAL-03 | Requires the 14-window audit run and human reading of the documented deltas | Run the audit with the IVP arm; confirm venting-needle and supersaturation-ringing reductions are quantified in the audit output and in `docs/numerical_solvers.md` |

*Automated thresholds (115% drift gate, ≤15% explicit degradation) are empirical and only knowable by running — capture them as assertions once measured.*

---

## Validation Sign-Off

- [ ] All tasks have `<automated>` verify or Wave 0 dependencies
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify
- [ ] Wave 0 covers all MISSING references
- [ ] No watch-mode flags
- [ ] Feedback latency < {N}s
- [ ] `nyquist_compliant: true` set in frontmatter

**Approval:** pending
