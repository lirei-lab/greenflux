---
phase: 3
slug: parity-harness
status: draft
nyquist_compliant: false
wave_0_complete: false
created: 2026-06-19
---

# Phase 3 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | pytest 7.x (via `dev` extra) |
| **Config file** | `pyproject.toml` (Phase 3 adds the first `[tool.pytest.ini_options]` block + `slow` marker) |
| **Quick run command** | `uv run pytest tests/test_parity_harness.py -m "not slow"` |
| **Full suite command** | `uv run pytest` |
| **Estimated runtime** | ~30–90 s quick (24 h windows); minutes for `-m slow` (72 h × 300 substeps × HPS+LED) |

---

## Sampling Rate

- **After every task commit:** Run the quick run command
- **After every plan wave:** Run the full suite command (excluding `slow` only if cost demands; document the trade)
- **Before `/gsd-verify-work`:** Full suite (including the `slow` 72 h windows at least once) must be green
- **Max feedback latency:** ~90 seconds for the default (non-slow) suite

---

## Per-Task Verification Map

> Filled in after planning by `/gsd-validate-phase`. Each parity assertion maps to a locked Success Criterion:
> SC-1 → 24 h per-state tolerance test, SC-2 → 72 h ×3 test, SC-3 → zero clip/conservation-count assertions (both paths, both windows), SC-4 → PAR-04 saturation-sink audit.

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 3-01-01 | 01 | 1 | PAR-01 | — | N/A (offline scientific simulator, no attack surface) | unit | `uv run pytest tests/test_parity_harness.py -m "not slow"` | ❌ W0 | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

- [ ] `tests/test_parity_harness.py` — parity suite home (or sibling of `tests/test_greenhouse_unit_ode.py`)
- [ ] `pyproject.toml [tool.pytest.ini_options]` — register the `slow` marker (first marker config in the repo)
- [ ] Shared forcing-closure + dual-path driver helper (test-scoped or small `analysis`-level helper, per D-03)

*pytest itself is already available via the `dev` extra — no framework install needed.*

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|
| Offline pinned-window discovery | PAR-01/PAR-04 (D-06) | Window start times are discovered offline once, then hardcoded with a provenance comment; a runtime smoothness guard re-asserts non-clipping | Run `examples/diagnose_project_clipping_stress.py` / `select_high_humidity_windows`, record start/duration per installation, pin in test |

*All gating parity behaviors have automated verification; only the one-time window discovery is manual.*

---

## Validation Sign-Off

- [ ] All tasks have `<automated>` verify or Wave 0 dependencies
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify
- [ ] Wave 0 covers all MISSING references
- [ ] No watch-mode flags
- [ ] Feedback latency < 90s (default suite)
- [ ] `nyquist_compliant: true` set in frontmatter

**Approval:** pending
