# Phase 3: Parity Harness - Discussion Log

> **Audit trail only.** Do not use as input to planning, research, or execution agents.
> Decisions are captured in CONTEXT.md — this log preserves the alternatives considered.

**Date:** 2026-06-19
**Phase:** 3-Parity Harness
**Areas discussed:** Forcing source & sharing

---

## Area selection

| Option | Description | Selected |
|--------|-------------|----------|
| Forcing source & sharing | Window source + how both paths share forcing given IVP isn't wired into the replay yet (the architectural spine). | ✓ |
| Gold-standard trust | Trust substeps=300 vs add a substep-refinement convergence check. | |
| Test cost & determinism | Frozen golden fixture vs live double-run; default suite vs slow marker. | |
| PAR-04 audit form | Hard pytest assertion vs diagnostic example; the 5% clip-integral metric. | |

**User's choice:** Forcing source & sharing (only)
**Notes:** The other three areas were left to researcher/planner discretion with recommended defaults recorded in CONTEXT.md.

---

## Forcing source & sharing

### Q1 — Forcing source

| Option | Description | Selected |
|--------|-------------|----------|
| Real Bleiswijk slice | Slice a smooth, non-clipping window from the actual measured records. Most faithful; needs window-finding. | ✓ |
| Synthetic smooth forcing | Analytic deterministic forcing; self-contained, trivially non-clipping; doesn't exercise real dynamics. | |
| Real slice + synthetic stress | Real for smooth parity, synthetic fallback if no clean window exists. | |

**User's choice:** Real Bleiswijk slice
**Notes:** Parity should hold on the canonical validation forcing.

### Q2 — How both paths share forcing

| Option | Description | Selected |
|--------|-------------|----------|
| One shared forcing closure | Single per-interval closure fed to BOTH paths; bit-identical forcing; new harness helper; no changes to simulate_greenlight_open_loop (no Phase 4 leakage). | ✓ |
| Replay for gold, parallel IVP | Gold = simulate_greenlight_open_loop(substeps=300) as-is; IVP via separate closure from same records; two forcing code paths. | |
| Extract shared input helper now | Pull _inputs_from_record into a shared production helper (down-payment on WIRE-01); pulls Phase 4 forward. | |

**User's choice:** One shared forcing closure
**Notes:** Clarified the closure holds forcing constant per record interval and the explicit side sub-steps state at dt/300, matching SC-1's integration_substeps=300 semantics without calling the replay.

### Q3 — Dataset coverage

| Option | Description | Selected |
|--------|-------------|----------|
| Both HPS + LED | 24h + 72h on both installations (4 runs); most thorough; higher cost. | ✓ |
| HPS only | One representative regime; lighter and faster. | |
| One smooth, plus the other if clean | Pick cleanest installation; add second only if a clean window exists. | |

**User's choice:** Both HPS + LED
**Notes:** Accepts higher test cost for hard-gate confidence; different parameter regimes can have different stiffness.

### Q4 — Window selection & freezing

| Option | Description | Selected |
|--------|-------------|----------|
| Pinned start times + smoothness guard | Discover offline, hardcode with provenance, assert non-clipping at runtime; deterministic + fails loudly on drift. | ✓ |
| Pinned start times only | Hardcode offsets; trust them; silent drift risk. | |
| Auto-select at runtime | Scan each run for a clean window; self-maintaining but non-reproducible failures. | |

**User's choice:** Pinned start times + smoothness guard
**Notes:** SC-3's zero-clip assertion partly doubles as the guard; the explicit smoothness guard is at window-selection time.

---

## Claude's Discretion

- Gold-standard convergence proof (substep-refinement check) — recommended but not mandated.
- Test cost & determinism (frozen fixture vs live double-run; default suite vs slow marker) — recommended to keep at least 24h windows in default suite.
- PAR-04 audit form (pytest assertion vs example; exact 5% clip-integral metric) — recommended hard pytest assertion.

## Deferred Ideas

- Phase 4 (WIRE-01…04): IVP into simulate_greenlight_open_loop and project-run; CO2 setpoint dosing in the input schedule; numerical_diagnostics reporting. Out of this gate.
- Phase 5 (CAL-01…04): recalibration through the IVP path and promotion to default; gated on this parity suite passing.
