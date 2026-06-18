---
phase: 2
slug: nine-state-derivative-extension
status: approved
nyquist_compliant: true
wave_0_complete: true
created: 2026-06-17
---

# Phase 2 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | pytest 7.x (`dev` extra), invoked as `.venv/bin/python -m pytest` |
| **Config file** | none — pytest discovers `tests/` |
| **Quick run command** | `.venv/bin/python -m pytest tests/test_greenhouse_unit_ode.py tests/test_equations_shared_primitives.py -q` |
| **Full suite command** | `.venv/bin/python -m pytest tests/ -q` |
| **Estimated runtime** | quick ~1 s · full ~21 s (baseline: 434 passed, 1 skipped in 20.9 s) |

---

## Sampling Rate

- **After every task commit:** Run the quick command (or the task's own `<automated>` verify)
- **After every plan wave:** Run `.venv/bin/python -m pytest tests/ -q`
- **Before `/gsd-verify-work`:** Full suite must be green
- **Max feedback latency:** ~22 s (full suite)

---

## Per-Task Verification Map

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 02-01-01 | 01 | 1 | DERIV-01/02/03 | T-02-01 / — | N/A | unit (TDD) | `pytest tests/test_equations_shared_primitives.py -q` | ❌ W0 — created test-first in this task | ⬜ pending |
| 02-02-01 | 02 | 2 | DERIV-01/02/03 | — | N/A | unit | `python -c "assert GreenhouseUnitParameters().tau_sat_s == 60.0 …"` | ✅ | ⬜ pending |
| 02-02-02 | 02 | 2 | DERIV-01/02/03 | T-02-01 / — | N/A | regression | `pytest tests/ -q` | ✅ | ⬜ pending |
| 02-03-01 | 03 | 3 | DERIV-05 | — | N/A | unit | `python -c "assert len(GREENHOUSE_UNIT_CLIMATE_STATE_NAMES)==9 …"` | ✅ | ⬜ pending |
| 02-03-02 | 03 | 3 | DERIV-01/02 | — | N/A | unit | `python -c "… d.thermal_mass_temperature_k_s != 0 and d.moisture_buffer_vapour_pressure_pa_s != 0"` | ✅ | ⬜ pending |
| 02-03-03 | 03 | 3 | DERIV-03/04 | T-02-01 / — | N/A | integration | `python -c "… r.vapour_pressure_clipping_event_count == 0 and r.co2_clipping_event_count == 0 and r.local_co2_clipping_event_count == 0"` | ✅ | ⬜ pending |
| 02-04-01 | 04 | 4 | DERIV-01..05 | — | N/A | unit | `pytest tests/test_greenhouse_unit_ode.py -q` | ✅ — guard tests replaced in this task | ⬜ pending |
| 02-04-02 | 04 | 4 | DERIV-01..05 | T-02-01 / — | N/A | regression | `pytest tests/ -q` | ✅ | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

*Sampling continuity: every task carries an `<automated>` verify — no run of 3 consecutive tasks lacks automated feedback. No watch-mode flags. No slow E2E (all unit/integration; full suite ~21 s).*

---

## Wave 0 Requirements

- [x] pytest framework present (`dev` extra, `.venv/`) — no install needed
- [x] `tests/test_equations_shared_primitives.py` — **created test-first inside 02-01-01** (TDD RED→GREEN), not a separate Wave 0 stub
- [x] `tests/test_greenhouse_unit_ode.py` — exists; the Phase-1 `NotImplementedError` guard tests are replaced in 02-04-01 (reuses existing `_unit_with_node`, `_schedule`, `cropless_state` helpers)

*Existing pytest infrastructure plus the test-first / test-replacement tasks cover all phase requirements — no standalone Wave 0 wave is required.*

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|

*None — all phase behaviors have automated verification (per-task `<automated>` python asserts / pytest).*

---

## Validation Sign-Off

- [x] All tasks have `<automated>` verify or Wave 0 dependencies
- [x] Sampling continuity: no 3 consecutive tasks without automated verify
- [x] Wave 0 covers all MISSING references (test files created test-first / replaced in-plan)
- [x] No watch-mode flags
- [x] Feedback latency < 22 s
- [x] `nyquist_compliant: true` set in frontmatter

**Approval:** approved 2026-06-18
