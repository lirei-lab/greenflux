---
phase: 4
slug: replay-and-project-run-wiring
status: approved
nyquist_compliant: true
wave_0_complete: false
created: 2026-06-20
---

# Phase 4 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.
> Detailed signal/observation mapping lives in `04-RESEARCH.md` § "Validation Architecture".
> Every task in the four plans carries an `<automated>` verify — Nyquist Dimension 8 is satisfied.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | pytest (>=7, `dev` extra) |
| **Config file** | `pyproject.toml` |
| **Quick run command** | `uv run --extra dev --extra simulation --extra data python -m pytest -q <scoped -k>` |
| **Full suite command** | `uv run --extra dev --extra simulation --extra data python -m pytest -q` |
| **Estimated runtime** | quick `-k` selections ~seconds; full suite dominated by parity + replay tests |

> IVP paths require the `simulation` extra (`scipy`) and replay/project-run tests need `data`. Use `--extra dev --extra simulation --extra data` (or `.[all]`) so IVP tests are collectable.

---

## Sampling Rate

- **After every task commit:** Run that task's scoped `<automated>` command (below)
- **After every plan wave:** Run the full suite `uv run --extra dev --extra simulation --extra data python -m pytest -q`
- **Before `/gsd-verify-work`:** Full suite green AND the Phase-3 parity gate (`tests/test_ivp_parity.py`) stays green — the milestone's core value
- **Max feedback latency:** scoped `-k` run < ~30 s per task; full suite per wave

---

## Per-Task Verification Map

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 4-01-01 | 01 | 1 | WIRE-02 | — | N/A | unit | `pytest tests/test_greenlight_validation.py -k "co2_setpoint or co2_dose"` | ✅ (extend) | ⬜ pending |
| 4-02-01 | 02 | 1 | WIRE-04 | T-04-04 | keys never absent | unit | `pytest tests/test_greenhouse_unit_ode.py -k "clip or moisture_buffer or unpack"` | ✅ (extend) | ⬜ pending |
| 4-03-01 | 03 | 2 | WIRE-01, WIRE-02 | — | N/A | integration | `pytest tests/test_greenlight_validation.py -k "ivp or co2_setpoint or open_loop"` | ✅ (extend) | ⬜ pending |
| 4-04-01 | 04 | 2 | WIRE-03 | — | N/A | integration | `pytest tests/test_projects.py -k "ivp or timeseries or writes_results or columns"` | ✅ (extend) | ⬜ pending |
| 4-04-02 | 04 | 2 | WIRE-04 | T-04-04 / T-04-05 | keys present + accumulator-sourced | integration | `pytest tests/test_projects.py -k "diagnostics or ivp_solver or summary"` | ✅ (extend) | ⬜ pending |

*All commands prefixed `uv run --extra dev --extra simulation --extra data python -m pytest -q`. Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

Tests are added inline by each TDD task (the test files already exist; tasks extend them), so there is no separate Wave-0 scaffolding plan. The observable signals each task must add:

- [ ] Metrics-format equality between fixed-step and IVP replay on HPS + LED (SC-1 / WIRE-01) — task 4-03-01
- [ ] Shared CO2 dose helper is the single source for both the explicit substep loop and the IVP closure (D-01 / WIRE-02) — task 4-01-01; no `status=-1` and bounded sub-300 s CO2 delta on dosing windows — task 4-03-01
- [ ] Moisture-buffer (state 8) non-negativity count on the IVP path (D-04 / WIRE-04) — task 4-02-01
- [ ] Two buffer columns present in the project-run timeseries CSV (SC-3 / WIRE-03) — task 4-04-01
- [ ] All four `numerical_diagnostics` keys present with numeric values, IVP-sourced from the accumulator (SC-4 / WIRE-04) — task 4-04-02

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|
| CO2 trajectory not oscillating at sub-300 s frequency on dosing windows | WIRE-02 / SC-2 | Frequency-domain qualitative check | Plan 04-03 converts this to an automated assertion (no `solve_ivp` `status=-1`; bounded step-to-step CO2 delta on dosing windows); visual inspection only if the automated signal is inconclusive |

*Target: no purely-manual verifications — SC-2 is automated in 04-03.*

---

## Validation Sign-Off

- [x] All tasks have `<automated>` verify (no Wave-0 gaps — test files exist, tasks extend them)
- [x] Sampling continuity: no 3 consecutive tasks without automated verify
- [x] Wave 0 covers all MISSING references (none — inline TDD tasks)
- [x] No watch-mode flags
- [x] Feedback latency target set (scoped `-k` < ~30 s/task)
- [x] `nyquist_compliant: true` set in frontmatter

**Approval:** approved 2026-06-20
