# Phase 2: Nine-State Derivative Extension - Context

**Gathered:** 2026-06-16
**Status:** Ready for planning

<domain>
## Phase Boundary

Bring the **full greenhouse physics into the IVP/ODE derivative** — extending the climate
state vector from **7 → 9 states** atomically across all five `greenhouse_unit_ode.py`
locations, and removing the Phase-1 `NotImplementedError` guards in the same change:

1. **Thermal-mass node** (DERIV-01) — `thermal_mass_temperature_k` state (index 7) + the
   `thermal_mass_air_heat_w_m2` term in the air sensible tendency.
2. **Moisture-buffer node** (DERIV-02) — `moisture_buffer_vapour_pressure_pa` state (index 8)
   + the `moisture_buffer_air_flux_kg_m2_s` term in the vapour tendency.
3. **Smooth saturation-relaxation sink** (DERIV-03) — `max(0, (vp − svp(T)) / tau_sat_s)` in
   the vapour tendency, replacing the explicit path's hard `min(vp, svp)`. No C0 discontinuity
   inside the derivative (so the adaptive step controller does not stall).
4. **Clip accumulator** (DERIV-05) — the non-negativity floor is applied only in `unpack_*`
   at reported time points and accumulates a clip count; **no clamps inside the derivative**.

This is a **numerical port + small shared-primitive refactor**, not new physics — the explicit
fixed-step path already computes all of this (validated). The goal is parity-faithful reuse, so
the two solvers cannot drift. Parity *verification* itself is Phase 3; path wiring is Phase 4.

</domain>

<decisions>
## Implementation Decisions

### Physics sharing (explicit ↔ IVP) — the architectural spine
- **D-01:** **Hybrid — shared scalar primitives.** Extract the load-bearing flux *formulas*
  into pure functions that BOTH the explicit `.step` and the IVP derivative call. Do **not**
  re-implement the formulas independently in the derivative (rejected: reintroduces the named
  "diverging fixed-step/IVP physics" anti-pattern), and do **not** refactor the whole explicit
  `.step` node sub-step (rejected: regression risk to the validated calibration-baseline path).
  The explicit path's *assembly and its hard-`min()` clipping stay untouched* — only the inner
  formula calls become shared.
- **D-02:** **Flux-only primitives (per-second).** The shared exchange helper returns just the
  linear driving-force flux (W/m² for heat, kg/m²/s for vapour) — e.g. a `linear_exchange`-style
  fn computing `coef · (driver − local)`. Each path derives the rest itself: the explicit path
  does `next = cur + dt·(−flux/capacity)`; the derivative returns `−flux/capacity` directly; and
  **both** add `+flux` to the air sensible/vapour tendency. A per-second flux is unit-correct for
  both Euler (`×dt`) and `solve_ivp` (used directly). The capacity division stays in each path's
  assembly (kept out of the shared helper to keep it single-responsibility).
- **D-03:** **Smooth saturation sink is its own shared pure fn,** e.g.
  `saturation_relaxation_flux(vp, svp, tau_sat_s) -> max(0.0, (vp − svp) / tau_sat_s)`. It MUST
  call the **same** `saturated_vapour_pressure(kelvin_to_celsius(T))` the explicit path uses
  (`greenhouse_unit.py:481`) so both paths converge to the identical saturation line at steady
  state. Extracting it (vs inlining) lets Phase 3's **PAR-04** high-humidity stress audit
  unit-test the sink directly. Only the IVP path uses it now; the explicit path keeps `min()`.

### Placement (per the equations → flows → systems layering)
- **D-04:** Both shared primitives live in **`equations/`** (scalar physics primitives, the
  Greenhouses.Functions-port layer) — NOT `flows/` (those are coupled vector wrappers; these are
  scalar one-liners below that altitude). Linear-exchange flux → `equations/fluid_heat_transfer.py`
  (or `equations/functions.py` if a better analog lives there); saturation-relaxation sink →
  `equations/psychrometrics.py`, next to `saturated_vapour_pressure`. Planner picks the exact
  module/file by matching the closest existing analog. Keep `systems/` assembly thin; respect the
  acyclic dependency direction (equations must not import from systems).

### Claude's Discretion (recommended defaults — user said "you decide")
These were surfaced but not deep-dived; the planner/researcher may adjust with rationale.
- **`tau_sat_s` home:** make it a **calibratable field on `GreenhouseUnitParameters`** (default
  `60.0` s), so Phase 5 Optuna can tune it and it can differ HPS vs LED — preferred over a bare
  module constant or a `ScipyIVPOptions` knob (it is physics, not a solver setting). Confirm no
  frozen-dataclass/back-compat breakage when adding the field (default keeps existing callers
  unaffected).
- **Clip-count threading (DERIV-05):** accumulate via a **closure-captured accumulator** owned by
  the IVP solver wrapper (a small mutable carrier passed into / closed over by `unpack_*`), NOT
  module-level mutable state (CLAUDE.md bans it) and NOT a clamp inside the derivative. Surface the
  total in the IVP result so it can reach `numerical_diagnostics` with an explicit **zero** count
  on calibrated smooth windows. Alternative if cleaner: recompute clips post-hoc at output points.
- **Seeding states 7–8 at t0:** when nodes are enabled but the incoming `GreenhouseUnitState` has
  `thermal_mass_temperature_k` / `moisture_buffer_vapour_pressure_pa` as `None`, `pack_*` seeds
  index 7 from **air temperature** and index 8 from **air vapour pressure** — mirroring the
  explicit defaults (`greenhouse_unit.py:377`, `:460`). Guarantees parity at t0 and a well-defined
  non-zero tendency for SC-2.

### Atomicity (locked by REQUIREMENTS — restated for the planner)
- **D-05:** The 7→9 extension is **one atomic change** across all five locations
  (`GREENHOUSE_UNIT_CLIMATE_STATE_NAMES`, the `GreenhouseUnitClimateDerivatives` dataclass,
  `pack_greenhouse_unit_climate_state`, `unpack_greenhouse_unit_climate_state`,
  `_greenhouse_unit_derivative_context`), and the Phase-1 guard
  (`_reject_unsupported_ivp_nodes` + its two call sites) is **removed in the same change**.
  Partial extension would leave the vector length inconsistent with pack/unpack and crash.

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Requirements & roadmap
- `.planning/ROADMAP.md` §"Phase 2: Nine-State Derivative Extension" — goal + 5 success criteria.
- `.planning/REQUIREMENTS.md` — DERIV-01…DERIV-05 (lines 17–21); Out-of-Scope table (lines 57–63),
  esp. "no `max(0.0,…)`/hard cap inside the derivative" and "no CO2-dosing-as-constant".
- `.planning/PROJECT.md` — Core Value (parity-verified physics), Constraints, Anti-Patterns.

### Code to change (the five atomic ODE locations)
- `src/greenflux/systems/greenhouse_unit_ode.py` — `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES` (line 29,
  7 entries → 9); `GreenhouseUnitClimateDerivatives` dataclass (line 43); `GreenhouseUnitStateDerivatives`
  (line 84); `pack_greenhouse_unit_climate_state` (line 213); `unpack_greenhouse_unit_climate_state`
  (line 247, length check line 255); `_greenhouse_unit_derivative_context` (line 377), with the
  existing `canopy_node_enabled` branch (line 437) as the in-file analog for adding node branches;
  guard to REMOVE: `_reject_unsupported_ivp_nodes` (line 120) + call sites (lines 683, 719).
- `src/greenflux/systems/greenhouse_unit.py` — explicit physics to match: thermal-mass
  (lines 360–395; `thermal_mass_air_heat_exchange_w_m2_k`, `thermal_mass_heat_capacity_j_m2_k`),
  moisture-buffer (lines 445–470; `moisture_buffer_air_exchange_kg_m2_s_pa`,
  `moisture_buffer_capacity_kg_m2_pa`), supersaturation hard-`min()` + clip (lines 477–485),
  node flags (lines 121, 125), `None`-state defaults (lines 377, 460), the `saturated_vapour_pressure`
  / `kelvin_to_celsius` imports used at line 481.
- `tests/test_greenhouse_unit_ode.py` — the Phase-1 `NotImplementedError` guard tests live here
  and MUST be replaced by tests asserting the nodes contribute non-zero tendencies (SC-5).

### Conventions & prior context
- `.planning/codebase/CONVENTIONS.md` — frozen dataclasses, kw-only flux fns, unit-suffixed names,
  no silent `max(0.0,…)`, absolute `greenflux.` imports, acyclic layering.
- `.planning/phases/01-solver-api-foundation/01-CONTEXT.md` — Phase 1 decisions; the per-state atol
  vector (now lets indices 7–8 get their own tolerances) and the guards being removed here.

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- The explicit `.step` already computes every formula this phase needs (validated) — the flux math
  is a direct, line-level reference for the shared primitives.
- `saturated_vapour_pressure(kelvin_to_celsius(T))` (used at `greenhouse_unit.py:481`) is the single
  svp source both the explicit `min()` and the new smooth sink must share for parity.
- The `canopy_node_enabled` branch in `_greenhouse_unit_derivative_context` (`ode.py:437`) is the
  in-file template for how a node branch slots into the derivative.
- Phase-1's per-state `atol` vector (`ScipyIVPOptions.absolute_tolerance: float | NDArray`) means the
  two new states can carry their own tolerances when callers pass a 9-vector.

### Established Patterns
- Linear driving-force exchange (`coef · (driver − local)`) is the shape of both node fluxes — a
  natural pure scalar primitive.
- Explicit Euler assembly is `next = cur + dt·tendency`; the derivative returns `tendency` per
  second. A per-second flux primitive serves both.
- Conservation/clipping is surfaced as named `*_clipping_*` fields (explicit:
  `vapour_pressure_supersaturation_clipping_pa`); the IVP clip count follows this reporting spirit.

### Integration Points
- `pack_*`/`unpack_*` are the dataclass↔flat-vector bridge; both must agree on the 9-entry order and
  the index 7–8 meanings, or `solve_ivp` integrates garbage.
- The clip accumulator must reach the IVP result → `numerical_diagnostics` (WIRE-04 will consume it
  in Phase 4; this phase just needs to produce and expose the count).

</code_context>

<specifics>
## Specific Ideas

- The shared sink signature the user endorsed: `saturation_relaxation_flux(vp, svp, tau_sat_s)
  -> max(0.0, (vp − svp) / tau_sat_s)`, with `tau_sat_s` defaulting to 60 s and reusing the exact
  explicit svp call.
- The shared exchange primitive returns flux only (per-second); capacity division and the air-side
  `+flux` term stay in each path's assembly.

</specifics>

<deferred>
## Deferred Ideas

- Retrofitting the existing `canopy_node_enabled` branch to the same shared-primitive pattern —
  not required for DERIV-01…05; leave canopy as-is unless it falls out naturally.
- Parity verification (PAR-01…04), path wiring (WIRE-01…04), and recalibration (CAL-01…04) are
  later phases — do not pull them forward.

None of the above is a scope expansion of Phase 2 — they are explicitly later-phase work.

</deferred>

---

*Phase: 2-Nine-State Derivative Extension*
*Context gathered: 2026-06-16*
