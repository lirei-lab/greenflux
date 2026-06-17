# Phase 2: Nine-State Derivative Extension - Discussion Log

> **Audit trail only.** Do not use as input to planning, research, or execution agents.
> Decisions are captured in CONTEXT.md — this log preserves the alternatives considered.

**Date:** 2026-06-16
**Phase:** 2-Nine-State Derivative Extension
**Areas discussed:** Shared physics vs. parallel port (selected); tau_sat_s home, clip-count threading, seeding states 7–8 (deferred to Claude's discretion)

---

## Gray-area selection

| Option | Description | Selected |
|--------|-------------|----------|
| Shared physics vs. parallel port | How to share node physics between explicit `.step` and IVP derivative | ✓ |
| tau_sat_s home & calibratability | Constant vs param field vs solver option | (deferred) |
| Clip-count threading | How unpack_* accumulates clip count without module-level mutable state | (deferred) |
| Seeding states 7–8 at t0 | How pack_* seeds indices 7–8 when None | (deferred) |

**User's choice:** Discuss "Shared physics vs. parallel port" only; capture context with defaults for the rest.

---

## Shared physics vs. parallel port

### Q1 — Sharing approach

| Option | Description | Selected |
|--------|-------------|----------|
| Hybrid: shared scalar primitives | Extract just the flux formulas; both paths call them; explicit assembly untouched | ✓ |
| Full shared flux helpers | Extract the complete node sub-step; refactors validated explicit `.step` | |
| Parallel port into derivative | Re-implement independently; parity test guards drift | |
| You decide | Defer to planner | |

**User's choice:** Hybrid — shared scalar primitives.
**Notes:** Balances anti-pattern avoidance (single source of truth for the formula) against regression risk to the validated explicit calibration-baseline path.

### Q2 — Responsibility boundary

| Option | Description | Selected |
|--------|-------------|----------|
| Flux only (per-second) | Shared fn returns the driving-force flux; each path derives tendency; both add +flux to air term | ✓ |
| Flux + node tendency | Shared fn also returns −flux/capacity | |
| You decide | Defer to planner | |

**User's choice:** Flux only (per-second).
**Notes:** Per-second flux is unit-correct for both Euler (×dt) and solve_ivp; keeps the helper single-responsibility (capacity division stays in each path).

### Q3 — Saturation-relaxation sink

| Option | Description | Selected |
|--------|-------------|----------|
| Shared pure sink fn + same svp | `saturation_relaxation_flux(vp, svp, tau)`; reuses identical `saturated_vapour_pressure` | ✓ |
| Inline in derivative + same svp | Inline expression, still reuse svp | |
| You decide | Defer to planner | |

**User's choice:** Shared pure sink fn + same svp.
**Notes:** Independently unit-testable for Phase 3 PAR-04; identical svp guarantees steady-state parity with the explicit hard-`min()` path. Explicit path keeps `min()`; only IVP uses the smooth sink.

### Q4 — Placement (layering)

| Option | Description | Selected |
|--------|-------------|----------|
| equations/ (scalar primitives) | Linear-exchange → fluid_heat_transfer.py/functions.py; sink → psychrometrics.py | ✓ |
| flows/ (coupled wrappers) | Place as small flux helpers in flows/ | |
| You decide | Defer to planner | |

**User's choice:** equations/ (scalar primitives).
**Notes:** These are scalar one-liners below the flows/ (coupled-vector) altitude; respects the acyclic equations → flows → systems direction.

---

## Claude's Discretion

Recommended defaults recorded in CONTEXT.md `<decisions>` (user chose "Capture context now"):
- **tau_sat_s:** calibratable `GreenhouseUnitParameters` field, default 60 s.
- **Clip-count threading:** closure-captured accumulator owned by the IVP solver wrapper (no module-level mutable state; no clamp in the derivative); surfaced on the IVP result.
- **Seeding states 7–8:** seed from air temperature / air vapour pressure when the incoming state is None (mirrors explicit defaults at greenhouse_unit.py:377/460).

## Deferred Ideas

- Retrofitting the existing `canopy_node_enabled` branch to the shared-primitive pattern — not required for DERIV-01…05.
- Parity verification (PAR-01…04), path wiring (WIRE-01…04), recalibration (CAL-01…04) — later phases; not pulled forward.
