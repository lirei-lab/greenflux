# Phase 4: Replay and Project-Run Wiring - Discussion Log

> **Audit trail only.** Do not use as input to planning, research, or execution agents.
> Decisions are captured in CONTEXT.md — this log preserves the alternatives considered.

**Date:** 2026-06-20
**Phase:** 4-Replay and Project-Run Wiring
**Areas discussed:** CO2 controller sharing, Replay IVP integration shape, Diagnostics & CSV completeness, Dynamic condensation boundary

---

## CO2 controller sharing (WIRE-02)

| Option | Description | Selected |
|--------|-------------|----------|
| Extract shared helper | Pull the dose law into one pure helper both the explicit substep loop and the IVP closure call. Single source of truth; aligns with Phase-3 D-02. | ✓ |
| Reimplement in closure | Leave the explicit loop untouched; write the dose law again in the IVP closure. Two copies that can silently diverge. | |
| You decide | Defer to researcher/planner with shared-helper default. | |

**User's choice:** Extract shared helper
**Notes:** Parity is the milestone's core value; a single shared dose helper makes explicit/IVP divergence structurally impossible.

---

## Replay IVP integration shape (WIRE-01)

| Option | Description | Selected |
|--------|-------------|----------|
| Per-interval solve_ivp | One solve_ivp per record interval, forcing piecewise-constant, state threaded forward. Mirrors explicit substep semantics + Phase-3 gold standard. | ✓ |
| Single continuous solve | One solve_ivp over the whole horizon with a record-lookup closure. Fewer restarts but introduces boundary-discontinuity handling and diverges from the validated gold standard. | |
| You decide | Defer with per-interval default. | |

**User's choice:** Per-interval solve_ivp
**Notes:** Keeps the replay's IVP path consistent with the parity harness that gated Phase 3; max_step ≤ dt keeps the controller honest.

---

## Diagnostics & CSV completeness (WIRE-03/04) — supersaturation key

| Option | Description | Selected |
|--------|-------------|----------|
| Honest hard-clip count (~0) | Report the key as actual hard-clip events (≈0 on IVP since the smooth sink prevents the floor); stays comparable to the explicit path; optional separate sink-integral diagnostic. | ✓ |
| Report sink integral under the key | Repurpose the key to carry the smooth-sink-removed vapour integral; conflates two mechanisms (20–35% mismatch per Phase 3). | |
| You decide | Defer with honest-hard-clip default. | |

**User's choice:** Honest hard-clip count (~0)
**Notes:** Keeps explicit-vs-IVP diagnostics comparable; sink work can be surfaced under a separate diagnostic, never under the clip key.

---

## Diagnostics & CSV completeness (WIRE-03) — CSV column scope

| Option | Description | Selected |
|--------|-------------|----------|
| Both solvers, always | Add the two buffer columns to the shared writer for fixed AND ivp; stable schema regardless of --solver; blank when a node is disabled. | ✓ |
| IVP-only | Emit columns only under --solver ivp; keeps fixed CSV byte-identical but makes schema solver-dependent. | |
| You decide | Defer with both-solvers default. | |

**User's choice:** Both solvers, always
**Notes:** Stable timeseries schema avoids a footgun for any code parsing the CSV.

---

## Dynamic condensation boundary

| Option | Description | Selected |
|--------|-------------|----------|
| Out of Phase 4 (deferred) | Phase 4 wires only the parity-verified nine-state physics; replay runs with dynamic_condensation_enabled=False; enabling it on the ODE is a later phase. | ✓ |
| Include as IVP baseline | Bring dynamic cover-condensation states into the ODE within Phase 4; larger scope, unverified by the Phase-3 gate. | |
| You decide | Defer with out-of-Phase-4 default. | |

**User's choice:** Out of Phase 4 (deferred)
**Notes:** Preserves the milestone's "verified before wired" discipline; dynamic condensation would need its own parity check first.

---

## Claude's Discretion

- Module home for the shared CO2 dose helper (keep layering acyclic; importable by both replay and IVP closure).
- Whether the optional sink-integral diagnostic (D-05) is added in Phase 4 or deferred to Phase 5.
- Whether bundled `project.json` cases need explicit thermal-mass / moisture-buffer node-enable flags for `--solver ivp`, or already enable them via the shipped calibration profile — verify and enable if absent.

## Deferred Ideas

- Dynamic cover-condensation states in the ODE derivative — later phase/milestone; needs its own parity check.
- Phase 5 (CAL-01…04): recalibration through the IVP path, adaptive-accuracy-gain measurement, and promotion of IVP to recommended default. Gated on the parity suite staying green.
