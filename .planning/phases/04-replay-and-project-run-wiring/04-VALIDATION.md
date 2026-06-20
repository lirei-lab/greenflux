---
phase: 4
slug: replay-and-project-run-wiring
status: draft
nyquist_compliant: false
wave_0_complete: false
created: 2026-06-20
---

# Phase 4 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.
> Detailed signal/observation mapping lives in `04-RESEARCH.md` § "Validation Architecture".

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | pytest (>=7, `dev` extra) |
| **Config file** | `pyproject.toml` (`[tool.pytest]` if present) / none |
| **Quick run command** | `uv run pytest tests/ -x -q` |
| **Full suite command** | `uv run pytest` |
| **Estimated runtime** | ~ TBD by planner (parity + replay metrics tests dominate) |

> IVP paths require the `simulation` extra (`scipy`). Ensure `uv pip install -e ".[simulation,dev,data]"` (or `.[all]`) is available before running IVP replay / project-run tests.

---

## Sampling Rate

- **After every task commit:** Run `uv run pytest tests/ -x -q` (scoped to the touched module's tests where faster)
- **After every plan wave:** Run `uv run pytest`
- **Before `/gsd-verify-work`:** Full suite must be green AND the Phase-3 parity gate must stay green
- **Max feedback latency:** TBD (planner to set per the suite runtime)

---

## Per-Task Verification Map

> Populated by the executor as tasks are created. One row per task; every task must map to an automated command or a Wave 0 dependency.

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 4-01-01 | 01 | 1 | WIRE-02 | — | N/A | unit | `uv run pytest tests/ -k co2_dose` | ❌ W0 | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

- [ ] Tests asserting metrics-format equality between fixed-step and IVP replay on HPS + LED (SC-1 / WIRE-01)
- [ ] Test asserting the four `numerical_diagnostics` keys are present with numeric values on the IVP path (SC-4 / WIRE-04)
- [ ] Test asserting the two buffer columns appear in the project-run timeseries CSV (SC-3 / WIRE-03)
- [ ] Test/guard that the shared CO2 dose helper is the single source for both the explicit substep loop and the IVP closure (D-01 / WIRE-02)

*Final list resolved by the planner against `04-RESEARCH.md` § Validation Architecture and existing test coverage.*

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|
| CO2 trajectory not oscillating at sub-300 s frequency on dosing windows | WIRE-02 / SC-2 | Frequency-domain qualitative check on the IVP CO2 series | Prefer an automated assertion (no `status=-1`; bounded step-to-step CO2 delta on dosing windows); fall back to visual inspection if no clean automated signal exists |

*Planner should convert as much of SC-2 as possible into an automated assertion (no `solve_ivp` `status=-1`; sub-300 s oscillation bound) rather than leaving it manual.*

---

## Validation Sign-Off

- [ ] All tasks have `<automated>` verify or Wave 0 dependencies
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify
- [ ] Wave 0 covers all MISSING references
- [ ] No watch-mode flags
- [ ] Feedback latency target set
- [ ] `nyquist_compliant: true` set in frontmatter

**Approval:** pending
