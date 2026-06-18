# Phase 2: Nine-State Derivative Extension - Research

**Researched:** 2026-06-17
**Domain:** Numerical ODE port + shared scalar-primitive refactor (greenflux physics core)
**Confidence:** HIGH

## Summary

This phase is a **numerical port**, not new physics. Every formula the IVP derivative must
acquire already exists, validated, in the explicit fixed-step path (`GreenhouseUnit.step`,
`src/greenflux/systems/greenhouse_unit.py`). The work is (a) extracting the load-bearing flux
*formulas* into pure scalar primitives in `equations/` that BOTH paths call (so they cannot
drift — D-01), and (b) wiring those into the IVP derivative across five `greenhouse_unit_ode.py`
locations atomically, extending the climate state vector from 7 → 9 and removing the Phase-1
`NotImplementedError` guard in the same change (D-05).

All claims below were **verified by reading the actual source** in this session (file + line).
The CONTEXT.md canonical-ref line numbers are close but drifted by a few lines since they were
recorded; **this document supersedes them with the line numbers confirmed on 2026-06-17.** scipy
1.17.1 is installed in `.venv` and `solve_ivp` imports cleanly, so the simulation extra is
present for testing.

**Primary recommendation:** Add two pure primitives — a `linear_exchange`-style flux to
`equations/fluid_heat_transfer.py` and a `saturation_relaxation_flux` to
`equations/psychrometrics.py` — refactor only the inner formula calls of the explicit thermal-mass
/ moisture-buffer / (explicit keeps its `min()`) blocks to call them, then mirror the exact same
calls inside `_greenhouse_unit_derivative_context` behind `thermal_mass_node_enabled` /
`moisture_buffer_node_enabled` branches modeled on the existing `canopy_node_enabled` branch.
Extend the five ODE locations and the two `GreenhouseUnitState` index slots in one commit.

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Linear driving-force flux `coef·(driver−local)` | `equations/` (scalar primitive) | — | Pure scalar physics, no coupling; below `flows/` altitude (D-04) |
| Smooth saturation-relaxation sink | `equations/psychrometrics.py` | — | Must sit next to `saturated_vapour_pressure`; reuses it for parity (D-03) |
| Capacity division + air-side `+flux` assembly | `systems/` (each path) | — | Stays in each path's assembly so the shared helper is single-responsibility (D-02) |
| 7→9 state pack/unpack/derivative-context | `systems/greenhouse_unit_ode.py` | — | Dataclass↔vector bridge; the integration contract |
| Clip-count accumulation + surfacing | `systems/greenhouse_unit_ode.py` (closure) → IVP result | `simulators/scipy.py` (carrier) | Closure-captured carrier owned by the IVP wrapper; no module-level state |

## User Constraints (from CONTEXT.md)

### Locked Decisions
- **D-01: Hybrid — shared scalar primitives.** Extract load-bearing flux *formulas* into pure
  functions that BOTH the explicit `.step` and the IVP derivative call. Do NOT re-implement
  formulas independently in the derivative (re-introduces the "diverging fixed-step/IVP physics"
  anti-pattern). Do NOT refactor the whole explicit `.step` node sub-step (regression risk to the
  validated calibration baseline). The explicit path's assembly and its hard-`min()` clipping stay
  untouched — only the inner formula calls become shared.
- **D-02: Flux-only primitives (per-second).** The shared exchange helper returns just the linear
  driving-force flux (W/m² for heat, kg/m²/s for vapour): `coef·(driver − local)`. Each path
  derives the rest: explicit does `next = cur + dt·(−flux/capacity)`; derivative returns
  `−flux/capacity` directly; BOTH add `+flux` to the air sensible/vapour tendency. Capacity division
  stays in each path's assembly (kept out of the shared helper).
- **D-03: Smooth saturation sink is its own shared pure fn**:
  `saturation_relaxation_flux(vp, svp, tau_sat_s) -> max(0.0, (vp − svp) / tau_sat_s)`. It MUST call
  the same `saturated_vapour_pressure(kelvin_to_celsius(T))` the explicit path uses
  (`greenhouse_unit.py:481`) so both paths converge to the identical saturation line at steady
  state. Only the IVP path uses it now; the explicit path keeps `min()`.
- **D-04: Both shared primitives live in `equations/`** (the `Greenhouses.Functions`-port layer),
  NOT `flows/`. Linear-exchange flux → `equations/fluid_heat_transfer.py` (or `equations/functions.py`
  if a better analog lives there); saturation-relaxation sink → `equations/psychrometrics.py`. Keep
  `systems/` assembly thin; respect the acyclic direction (equations must NOT import from systems).
- **D-05: One atomic change** across all five `greenhouse_unit_ode.py` locations
  (`GREENHOUSE_UNIT_CLIMATE_STATE_NAMES`, `GreenhouseUnitClimateDerivatives` dataclass,
  `pack_greenhouse_unit_climate_state`, `unpack_greenhouse_unit_climate_state`,
  `_greenhouse_unit_derivative_context`); the Phase-1 guard (`_reject_unsupported_ivp_nodes` + its
  two call sites) is removed in the SAME change. Partial extension leaves the vector length
  inconsistent with pack/unpack and crashes.

### Claude's Discretion
- **`tau_sat_s` home:** make it a **calibratable field on `GreenhouseUnitParameters`** (default
  `60.0` s), so Phase 5 Optuna can tune it and it can differ HPS vs LED — preferred over a bare
  module constant or a `ScipyIVPOptions` knob (physics, not a solver setting). Confirm no
  frozen-dataclass / back-compat breakage.
- **Clip-count threading (DERIV-05):** accumulate via a **closure-captured accumulator** owned by
  the IVP solver wrapper (small mutable carrier passed into / closed over by `unpack_*`), NOT
  module-level mutable state, NOT a clamp inside the derivative. Surface the total in the IVP result
  so it reaches `numerical_diagnostics` with an explicit zero on smooth windows. Alternative if
  cleaner: recompute clips post-hoc at output points.
- **Seeding states 7–8 at t0:** when nodes are enabled but the incoming `GreenhouseUnitState` has
  `thermal_mass_temperature_k` / `moisture_buffer_vapour_pressure_pa` as `None`, `pack_*` seeds index
  7 from **air temperature** and index 8 from **air vapour pressure** — mirroring the explicit
  defaults (`greenhouse_unit.py:364`, `:449`). Guarantees parity at t0 and a non-zero tendency (SC-2).

### Deferred Ideas (OUT OF SCOPE)
- Retrofitting the existing `canopy_node_enabled` branch to the same shared-primitive pattern — not
  required for DERIV-01…05; leave canopy as-is unless it falls out naturally.
- Parity verification (PAR-01…04, Phase 3), path wiring (WIRE-01…04, Phase 4), recalibration
  (CAL-01…04, Phase 5) — do not pull forward.

## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| DERIV-01 | ODE derivative integrates thermal-mass node (`thermal_mass_temperature_k` state + `thermal_mass_air_heat_w_m2` in sensible tendency), matching explicit form | Explicit formula confirmed at `greenhouse_unit.py:360-375`; shared `linear_exchange` primitive (Pattern 1); branch template at `ode.py:437` |
| DERIV-02 | ODE derivative integrates moisture-buffer node (`moisture_buffer_vapour_pressure_pa` state + `moisture_buffer_air_flux_kg_m2_s` in vapour tendency), matching explicit form | Explicit formula confirmed at `greenhouse_unit.py:445-458`; same `linear_exchange` primitive (kg/m²/s/Pa coef) |
| DERIV-03 | Supersaturation capped via smooth relaxation sink `(vp−svp(T))/tau_sat_s`, default 60 s, NOT hard `min()`, so step controller does not stall | `saturation_relaxation_flux` primitive next to `saturated_vapour_pressure` (`psychrometrics.py:8`); scipy step-rejection rationale (Pitfall 1) |
| DERIV-04 | Climate vector extended to 9 states atomically across all five ODE locations; SOLV-02 guards removed in same change | Five locations + guard located with exact line numbers (Architecture Patterns / Code Examples) |
| DERIV-05 | `unpack_*` applies non-negativity floor only at reported time points + accumulates clip count; no clamps inside derivative | Existing floor at `ode.py:259-262`; closure-carrier pattern (Pattern 3); `numerical_diagnostics` consumer at `runs.py:803` (Phase 4 wires it) |

## Standard Stack

### Core
| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| numpy | 1.24+ (installed) | Vector packing, `np.maximum` floor on crop arrays | Sole hard dependency; already used throughout `ode.py` |
| scipy | 1.17.1 (installed, `simulation` extra) | `scipy.integrate.solve_ivp` adaptive integration | The IVP path's integrator; already lazy-imported in `simulators/scipy.py:130` |

No new dependencies are required. This phase touches only existing modules.

**Installation:** (already satisfied in `.venv`)
```bash
uv pip install -e ".[simulation,dev]"
```

**Version verification:** `scipy 1.17.1` confirmed importable via `.venv/bin/python -c "import scipy"`
on 2026-06-17 [VERIFIED: local .venv].

## Package Legitimacy Audit

> No external packages are installed or added in this phase. Both `numpy` and `scipy` are
> pre-existing project dependencies declared in `pyproject.toml`. Audit not applicable.

**Packages removed due to [SLOP] verdict:** none
**Packages flagged as suspicious [SUS]:** none

## Architecture Patterns

### System Architecture Diagram

```
                          GreenhouseUnitParameters (frozen, kw_only)
                          + tau_sat_s: float = 60.0   ◄── NEW field
                                   │
        ┌──────────────────────────┴───────────────────────────┐
        │ equations/ (pure scalar primitives — NO systems import)│
        │   linear_exchange(coef, driver, local) -> flux  ◄── NEW │
        │   saturation_relaxation_flux(vp, svp, tau) -> sink ◄NEW │
        │   saturated_vapour_pressure(T_c)  (existing, shared)    │
        └──────────────┬───────────────────────┬─────────────────┘
                       │ (both paths call)      │
        ┌──────────────▼─────────┐   ┌──────────▼──────────────────────────┐
        │ EXPLICIT PATH          │   │ IVP / ODE PATH                       │
        │ greenhouse_unit.py     │   │ greenhouse_unit_ode.py               │
        │ .step():               │   │ _greenhouse_unit_derivative_context: │
        │  flux = linear_exchange│   │  flux = linear_exchange(...)         │
        │  next = cur+dt·(−flux/C│   │  d/dt = −flux/C   (per-second)       │
        │  +flux → sensible      │   │  +flux → sensible/vapour tendency    │
        │  KEEPS min(vp,svp)     │   │  USES saturation_relaxation_flux     │
        └────────────────────────┘   │  pack/unpack: 7→9 states             │
                                      │  unpack floors + counts clips        │
                                      └──────────┬───────────────────────────┘
                                                 │ derivative(t, y)
                                      ┌──────────▼──────────┐
                                      │ simulate_ivp →       │
                                      │ scipy.solve_ivp(RK45)│
                                      │ closure carrier:     │
                                      │   clip_count ◄───────┤ unpack increments
                                      └──────────┬───────────┘
                                                 │
                                      GreenhouseUnit(Climate)IVPResult
                                      + clip_count → numerical_diagnostics (Phase 4)
```

### Recommended Project Structure
No structural changes. Files touched:
```
src/greenflux/
├── equations/
│   ├── fluid_heat_transfer.py   # + linear_exchange (or functions.py)
│   └── psychrometrics.py        # + saturation_relaxation_flux
├── systems/
│   ├── greenhouse_unit.py       # refactor inner thermal-mass/moisture-buffer formula calls only
│   └── greenhouse_unit_ode.py   # the five atomic locations + guard removal + clip carrier
└── simulators/
    └── scipy.py                 # (likely untouched; carrier lives in ode wrapper closures)
tests/
└── test_greenhouse_unit_ode.py  # replace guard tests with non-zero-tendency assertions
```

### Pattern 1: Linear driving-force flux primitive (D-02)
**What:** A pure scalar `coef·(driver − local)`. The explicit thermal-mass term is
`thermal_mass_air_heat_w_m2 = thermal_mass_air_heat_exchange_w_m2_k · (T_mass − T_air)`
(`greenhouse_unit.py:366-368`); the moisture-buffer term is
`moisture_buffer_air_flux_kg_m2_s = moisture_buffer_air_exchange_kg_m2_s_pa · (vp_buffer − vp_air)`
(`greenhouse_unit.py:452-454`). Both are the SAME shape.
**When to use:** Any linear node↔air exchange. The capacity division (`/heat_capacity_j_m2_k`,
`/capacity_kg_m2_pa`) stays in each path's assembly per D-02.
**Closest existing analog:** `heat_flow_per_area(*, heat_transfer_coefficient_w_m2_k, wall_temperature_k,
fluid_temperature_k) -> coef·(T_wall − T_fluid)` at `equations/fluid_heat_transfer.py:528-534`. This is
*structurally identical* to the thermal-mass term — a `linear_exchange` general primitive belongs in
the same module (D-04 endorses `fluid_heat_transfer.py`). `functions.py` holds transition/pressure-drop
helpers and is a worse fit.
**Example (proposed primitive):**
```python
# equations/fluid_heat_transfer.py  — keyword-only per repo convention
def linear_exchange(*, coefficient: float, driver: float, local: float) -> float:
    """Linear driving-force flux: coefficient * (driver - local).

    Units follow the coefficient: W/m^2 for a W/m^2/K coefficient, kg/m^2/s for a
    kg/m^2/s/Pa coefficient. Positive when the driver exceeds the local value
    (source into the local node).
    """
    return coefficient * (driver - local)
```

### Pattern 2: Smooth saturation-relaxation sink (D-03)
**What:** `saturation_relaxation_flux(vp, svp, tau_sat_s) -> max(0.0, (vp − svp) / tau_sat_s)`. The
`max(0.0, …)` here is the *physics of the sink itself* (condensation only removes vapour above
saturation; it never adds), NOT a banned post-hoc clamp — see "Pitfall 2 / Out-of-Scope distinction".
**Where:** `equations/psychrometrics.py`, next to `saturated_vapour_pressure` (`:8`). The caller in
the derivative computes `svp = saturated_vapour_pressure(kelvin_to_celsius(T_air))` — the exact call
the explicit path makes at `greenhouse_unit.py:481` — so both paths share the identical saturation
line (D-03).
**Example (proposed primitive):**
```python
# equations/psychrometrics.py
def saturation_relaxation_flux(
    vapour_pressure_pa: float,
    saturation_vapour_pressure_pa: float,
    tau_sat_s: float,
) -> float:
    """Smooth condensation sink relaxing supersaturated vapour toward saturation.

    Returns a non-negative removal rate in Pa/s: zero at or below saturation,
    (vp - svp) / tau_sat_s above it. Continuous (C0) so the adaptive step
    controller does not stall on a saturation crossing, unlike a hard min().
    """
    return max(0.0, (vapour_pressure_pa - saturation_vapour_pressure_pa) / tau_sat_s)
```
Then in the derivative: `vapour_pressure_pa_s -= saturation_relaxation_flux(vp, svp, p.tau_sat_s)`.

### Pattern 3: Clip-count via closure-captured carrier (DERIV-05)
**What:** The IVP wrapper (`simulate_greenhouse_unit_climate_ivp` / `simulate_greenhouse_unit_ivp` in
`ode.py`) owns a small mutable carrier (e.g. `clip_state = {"count": 0}` or a 1-element list). The
per-output `unpack_*` calls (the loop at `ode.py:700-703` / `:736-739`) — which already apply the
non-negativity floor — increment the carrier when the floor actually fires. The total is attached to
the returned `Greenhouse...IVPResult`. No module-level mutable state (CLAUDE.md bans it); the derivative
itself never clamps.
**When the floor fires:** today `unpack_greenhouse_unit_climate_state` does `max(0.0, values[i])`
unconditionally (`ode.py:259-262`). To count, compare pre-floor vs post-floor: a clip occurred when
`values[i] < 0.0`. Recommended signature change: give `unpack_*` an optional carrier param, or do the
post-hoc recompute at output points (CONTEXT's stated alternative — cleaner because it keeps `unpack_*`
pure and the wrapper does the counting from `ivp_result.states`).
**Note:** the carrier currently has no field on `ScipyIVPResult`; surface it on
`GreenhouseUnitClimateIVPResult` / `GreenhouseUnitIVPResult` (the `ode.py` result dataclasses) instead.
The downstream consumer `_greenhouse_unit_numerical_diagnostics` (`runs.py:803`) is **fixed-step only
today** and is wired to the IVP count in Phase 4 (WIRE-04) — this phase only needs to *produce and
expose* the count.

### Anti-Patterns to Avoid
- **Re-implementing the flux formula in the derivative (D-01 violation):** the named "Diverging
  fixed-step/IVP physics" anti-pattern. Always route both paths through the shared primitive.
- **Hard `min(vp, svp)` inside the derivative (DERIV-03 / Out-of-Scope):** introduces a C0
  discontinuity → step rejection / stall. Use the smooth sink.
- **Clamping inside the derivative (DERIV-05 / Out-of-Scope):** any `max(0.0, …)` floor on a STATE
  inside `derivative()` breaks `solve_ivp` continuity. The floor lives only in `unpack_*` at output
  points. (The smooth-sink `max(0.0,…)` is a *flux formula*, not a state clamp — allowed.)
- **Partial 7→9 extension:** any single location left at 7 entries crashes the length check at
  `ode.py:255` / `:319`. Must be atomic (D-05).
- **Mutating `GreenhouseUnitState` in place / module-level mutable clip counter:** banned by CLAUDE.md;
  use the closure carrier.

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Saturated vapour pressure | A second svp formula in the sink | `saturated_vapour_pressure(kelvin_to_celsius(T))` (`psychrometrics.py:8`) | Both paths MUST share the exact same svp line for parity (D-03); a second copy reintroduces drift |
| Linear node↔air flux | Inline `coef*(a-b)` in two places | shared `linear_exchange` primitive | The whole point of D-01/D-02 is one formula, two callers |
| Adaptive integration | Custom RK loop | `scipy.integrate.solve_ivp` via `simulate_ivp` (`scipy.py:111`) | Already wrapped, validated, atol-vector aware (Phase 1) |
| Per-state tolerances | New tolerance field | `ScipyIVPOptions.absolute_tolerance: float | NDArray` (Phase 1) | Indices 7–8 just extend the 9-vector callers already pass |

**Key insight:** The single highest-value rule for this phase is *one svp source, one exchange
formula, two callers*. Every divergence between the paths is a future parity-test failure (Phase 3).

## Runtime State Inventory

> Not a rename/refactor/migration phase — this is a numerical port. Section omitted per the
> greenfield/port rule. (No stored data, service config, OS-registered state, secrets, or build
> artifacts carry phase-specific strings; the only persisted change is the new `tau_sat_s` parameter
> default, which is code, not stored state.)

## Common Pitfalls

### Pitfall 1: Hard `min()` / discontinuity stalls the adaptive step controller
**What goes wrong:** `solve_ivp`'s embedded RK error estimator (RK45 = Dormand-Prince) assumes the RHS
is smooth over a step. A hard `min(vp, svp)` makes `dvp/dt` discontinuous at the saturation crossing
(C0, not C1). When the solver steps across it, the embedded error estimate spikes, the step is
rejected, `h` is cut, and the integration crawls or fails (`success=False`).
**Why it happens:** error-controlled explicit RK methods adapt `h` from the local truncation error;
a kink makes that estimate blow up arbitrarily near the discontinuity.
**How to avoid:** the smooth relaxation sink `max(0,(vp−svp)/tau_sat_s)` is C0 with a bounded slope
set by `1/tau_sat_s` — the controller sees a stiff-but-smooth pull toward saturation, not a kink.
`tau_sat_s` trades sharpness (small τ ≈ hard cap, harder steps) vs smoothness (large τ, RH may briefly
exceed 100%). Default 60 s is the CONTEXT-endorsed starting point; Phase 3 PAR-04 audits it.
**Warning signs:** `ivp_result.success == False`, very high `evaluation_count` (`nfev`), or RH
overshoot in the parity window.

### Pitfall 2: Confusing the smooth-sink `max(0.0,…)` with the banned in-derivative clamp
**What goes wrong:** REQUIREMENTS Out-of-Scope (line 59) bans `max(0.0,…)` *inside the derivative*.
A reviewer could flag the sink's `max(0.0,(vp−svp)/tau)`.
**The distinction:** the banned pattern is a **state floor** — clamping `vp` (a state) to ≥0 inside
`derivative()`, which breaks continuity of the integrated trajectory. The sink's `max(0.0,…)` clamps a
**flux/rate** to be non-negative (condensation is one-directional), which is the *physical definition*
of the sink and is itself C0-continuous in `vp`. Document this explicitly in the primitive's docstring
and in the task so the plan-checker / code-review does not reject it. The non-negativity *state* floor
stays only in `unpack_*` at output points (DERIV-05).

### Pitfall 3: Off-by-one / index drift in the 7→9 extension
**What goes wrong:** the climate names tuple, the derivatives dataclass `.values` property, `pack_*`,
`unpack_*` (and its `values[7]/values[8]` reads), the length check, and the crop offset in the FULL
state vector (`offset = len(GREENHOUSE_UNIT_CLIMATE_STATE_NAMES)` at `ode.py:325`) must ALL move
together. The full-state `fruit_count_start = offset + 7` (`ode.py:326`) and `pack_greenhouse_unit_state`
(`:294`) consume the climate slice positionally; if names grows to 9 but a packer still emits 7, the
crop block shifts and `unpack` raises or silently corrupts crop state.
**How to avoid:** derive every index from `len(GREENHOUSE_UNIT_CLIMATE_STATE_NAMES)` (already done at
`:325`); add `thermal_mass_temperature_k` (index 7) and `moisture_buffer_vapour_pressure_pa` (index 8)
to the names tuple, the dataclass fields + `.values`, the packer (seeding from air T / air vp when
`None`), and the unpacker (writing the two new `GreenhouseUnitState` fields). The Phase-1 length-check
(`ode.py:255`) will catch a mismatch loudly — lean on it.
**Warning signs:** `ValueError: climate vector must contain N values`, or crop arrays coming back
wrong-shaped.

### Pitfall 4: Frozen-dataclass back-compat when adding `tau_sat_s`
**What goes wrong:** `GreenhouseUnitParameters` is `@dataclass(frozen=True, kw_only=True)`
(`greenhouse_unit.py:108`). Adding a field is safe ONLY if it has a default and is keyword-only.
**How to avoid:** add `tau_sat_s: float = 60.0` anywhere in the field list (kw_only removes positional
ordering constraints). All existing callers construct via keywords or `dataclasses.replace`, so the
default keeps them unaffected [VERIFIED: read all constructor sites in tests + `greenhouse_unit.py`].
No `__eq__`/`__hash__` concern — it's a plain `float` (unlike the `NDArray` caveat on `ScipyIVPOptions`).

## Code Examples

### The five atomic locations in `greenhouse_unit_ode.py` (confirmed line numbers, 2026-06-17)
```python
# 1. State names (line 29-37) — 7 entries today, add indices 7 & 8:
GREENHOUSE_UNIT_CLIMATE_STATE_NAMES = (
    "air_temperature_k",            # 0
    "vapour_pressure_pa",           # 1
    "co2_mg_m3",                    # 2
    "local_co2_mg_m3",              # 3
    "cover_temperature_k",          # 4
    "screen_temperature_k",         # 5
    "floor_temperature_k",          # 6
    # ADD: "thermal_mass_temperature_k",          # 7
    # ADD: "moisture_buffer_vapour_pressure_pa",  # 8
)

# 2. GreenhouseUnitClimateDerivatives (line 42-64) — add two fields + two .values entries:
#    air_temperature_k_s, vapour_pressure_pa_s, co2_mg_m3_s, local_co2_mg_m3_s,
#    cover_temperature_k_s, screen_temperature_k_s, floor_temperature_k_s
#    ADD: thermal_mass_temperature_k_s, moisture_buffer_vapour_pressure_pa_s

# 3. pack_greenhouse_unit_climate_state (line 213-244) — append two seeded values:
#    index 7: state.thermal_mass_temperature_k or state.air_temperature_k
#    index 8: state.moisture_buffer_vapour_pressure_pa or state.vapour_pressure_pa

# 4. unpack_greenhouse_unit_climate_state (line 247-266; length check line 255) —
#    read values[7], values[8] into the two new GreenhouseUnitState fields.

# 5. _greenhouse_unit_derivative_context (line 377-599) — add node branches modeled on
#    the canopy_node_enabled branch at line 437. Compute thermal-mass flux via
#    linear_exchange, add +flux to sensible_w (line 470), return -flux/capacity as the
#    new tendency; same for moisture-buffer into vapour_net_kg_s (line 532).
#    Replace the implicit vapour clamp by subtracting saturation_relaxation_flux.

# GUARD TO REMOVE (line 120-139) + its two call sites (line 683, 719):
#    _reject_unsupported_ivp_nodes(...)
```

### Explicit thermal-mass formula to share (`greenhouse_unit.py:360-375`)
```python
if p.thermal_mass_node_enabled:
    thermal_mass_temperature_k = (
        state.thermal_mass_temperature_k
        if state.thermal_mass_temperature_k is not None
        else state.air_temperature_k                                  # seed default → ode pack
    )
    thermal_mass_air_heat_w_m2 = p.thermal_mass_air_heat_exchange_w_m2_k * (
        thermal_mass_temperature_k - state.air_temperature_k          # ← linear_exchange shape
    )
    thermal_mass_net_w_m2 = (
        -thermal_mass_air_heat_w_m2
        + p.thermal_mass_solar_absorption_fraction * solar.floor_global_w_m2
    )
    next_thermal_mass_temperature_k = (
        thermal_mass_temperature_k
        + dt_s * thermal_mass_net_w_m2 / p.thermal_mass_heat_capacity_j_m2_k   # capacity div stays here
    )
# air side adds + thermal_mass_air_heat_w_m2 to sensible_w (greenhouse_unit.py:395)
```
**IVP derivative equivalent:** `thermal_mass_temperature_k_s = thermal_mass_net_w_m2 /
p.thermal_mass_heat_capacity_j_m2_k`; air gets `+ thermal_mass_air_heat_w_m2`. Sign convention:
`thermal_mass_air_heat_w_m2 > 0` warms the air (positive into air), so the mass loses it (`-flux`).

### Explicit moisture-buffer formula to share (`greenhouse_unit.py:445-458`)
```python
if p.moisture_buffer_node_enabled:
    moisture_buffer_vapour_pressure_pa = (
        state.moisture_buffer_vapour_pressure_pa
        if state.moisture_buffer_vapour_pressure_pa is not None
        else state.vapour_pressure_pa                                 # seed default → ode pack
    )
    # Positive humidifies the air.
    moisture_buffer_air_flux_kg_m2_s = p.moisture_buffer_air_exchange_kg_m2_s_pa * (
        moisture_buffer_vapour_pressure_pa - state.vapour_pressure_pa  # ← linear_exchange shape
    )
    next_moisture_buffer_vapour_pressure_pa = (
        moisture_buffer_vapour_pressure_pa
        - dt_s * moisture_buffer_air_flux_kg_m2_s / p.moisture_buffer_capacity_kg_m2_pa
    )
# air side adds + moisture_buffer_air_flux_kg_m2_s to vapour_net_kg_s (greenhouse_unit.py:470)
```

### Explicit supersaturation clip (explicit KEEPS this; IVP replaces with smooth sink) (`greenhouse_unit.py:475-485`)
```python
unclipped_next_vapour_pressure = state.vapour_pressure_pa + dt_s * vapour_pressure_tendency_pa_s
floored_next_vapour_pressure = max(0.0, unclipped_next_vapour_pressure)
saturation_vapour_pressure_pa = saturated_vapour_pressure(kelvin_to_celsius(next_air_temperature_k))
next_vapour_pressure = min(floored_next_vapour_pressure, saturation_vapour_pressure_pa)   # explicit keeps
vapour_pressure_supersaturation_clipping_pa = max(0.0, floored_next_vapour_pressure - saturation_vapour_pressure_pa)
```
IVP instead does (in the derivative): `vp_pa_s -= saturation_relaxation_flux(vp, svp_at_air_T, p.tau_sat_s)`.

## State of the Art

| Old Approach (current 7-state IVP) | Current Approach (this phase) | When Changed | Impact |
|--------------------------------------|-------------------------------|--------------|--------|
| Thermal-mass / moisture-buffer silently dropped in IVP | Integrated as states 7–8 via shared primitives | Phase 2 | IVP physics equals explicit |
| Phase-1 `NotImplementedError` guard blocks node runs | Guard removed; nodes supported | Phase 2 (atomic) | `project-run --solver ivp` no longer raises on these nodes |
| Implicit/no supersaturation handling in derivative | Smooth saturation-relaxation sink | Phase 2 | No step stall at RH≈100% |

**Deprecated/outdated:** the `_reject_unsupported_ivp_nodes` guard and its four guard tests in
`test_greenhouse_unit_ode.py` (lines 248-321) are removed/replaced this phase.

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | `linear_exchange` belongs in `equations/fluid_heat_transfer.py` (vs `functions.py`) — D-04 leaves the exact module to the planner; `heat_flow_per_area` analog supports this | Pattern 1 | Low — both are `equations/`; only the filename differs, easily moved |
| A2 | Closure-carrier counting can keep `unpack_*` pure by doing the post-hoc recompute at output points (CONTEXT's stated alternative) | Pattern 3 | Low — CONTEXT explicitly allows either; planner picks |
| A3 | The two new states need their own atol entries only if a caller passes a 9-vector; scalar-atol callers are unaffected (Phase-1 SOLV-01) | Standard Stack | Low — verified scalar back-compat in Phase 1 |
| A4 | `tau_sat_s = 60.0` s default is physically reasonable for the smooth sink | Pattern 2 | Medium — value is calibratable; Phase 3 PAR-04 audits it. Tagged [ASSUMED] from CONTEXT discretion, not measured |

## Open Questions (RESOLVED)

1. **Should the IVP also seed/track the `+ thermal_mass_solar_absorption_fraction · solar.floor_global_w_m2`
   source term?**
   - What we know: the explicit thermal-mass net flux includes it (`greenhouse_unit.py:371`).
   - What's unclear: nothing structural — it just must be carried into the derivative's
     `thermal_mass_temperature_k_s` for parity. Not a separate primitive (it's a source, not an exchange).
   - Recommendation: include it in the derivative's thermal-mass tendency exactly as the explicit path does;
     it is NOT part of the shared `linear_exchange` helper (single-responsibility, D-02).
   - **RESOLVED (2026-06-18):** Adopted in plan 02-03 Task 2 — the thermal-mass solar-absorption source term
     is carried into the derivative's `thermal_mass_temperature_k_s` tendency outside the shared
     `linear_exchange` helper, exactly per the recommendation.

2. **Where exactly does the clip count attach for Phase-4 consumption?**
   - What we know: `_greenhouse_unit_numerical_diagnostics` (`runs.py:803`) reads fixed-step fluxes today.
   - What's unclear: the IVP result currently has no clip field; this phase adds one to the `ode.py`
     result dataclass; WIRE-04 (Phase 4) reads it into `numerical_diagnostics`.
   - Recommendation: add `vapour_pressure_clipping_event_count: int` (or similar) to
     `GreenhouseUnitClimateIVPResult` / `GreenhouseUnitIVPResult`; do not modify `runs.py` this phase.
   - **RESOLVED (2026-06-18):** Adopted (and broadened) in plan 02-03 Task 3 — per-state clip counts
     (`vapour_pressure_clipping_event_count`, `co2_clipping_event_count`, `local_co2_clipping_event_count`)
     are added to the `ode.py` IVP result dataclasses via a closure-captured accumulator; `runs.py` is
     untouched this phase (WIRE-04, Phase 4).

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| scipy (`simulation` extra) | `solve_ivp` integration + tests | ✓ | 1.17.1 | none needed |
| numpy | vector packing | ✓ | 1.24+ | none needed |
| pytest (`dev` extra) | test suite (SC-5) | ✓ | (project) | none needed |

**Missing dependencies with no fallback:** none
**Missing dependencies with fallback:** none

## Validation Architecture

### Test Framework
| Property | Value |
|----------|-------|
| Framework | `unittest` (stdlib) run via `pytest` (`dev` extra) |
| Config file | none committed (no `pytest.ini` / `[tool.pytest]`); discovery is default |
| Quick run command | `.venv/bin/python -m pytest tests/test_greenhouse_unit_ode.py -x` |
| Full suite command | `.venv/bin/python -m pytest tests/` |

### Phase Requirements → Test Map
| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| DERIV-04 | `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES` has 9 entries; pack/unpack handle 7–8 consistently | unit | `pytest tests/test_greenhouse_unit_ode.py -k pack_unpack -x` | ✅ extend existing |
| DERIV-01 | Thermal-mass enabled → non-zero `thermal_mass_temperature_k_s` | unit | `pytest tests/test_greenhouse_unit_ode.py -k thermal_mass_tendency -x` | ❌ Wave 0 |
| DERIV-02 | Moisture-buffer enabled → non-zero `moisture_buffer_vapour_pressure_pa_s` | unit | `pytest tests/test_greenhouse_unit_ode.py -k moisture_buffer_tendency -x` | ❌ Wave 0 |
| DERIV-03 | Supersaturated vp → vapour tendency includes negative smooth sink; no hard `min` in derivative | unit | `pytest tests/test_greenhouse_unit_ode.py -k saturation_sink -x` | ❌ Wave 0 |
| DERIV-05 | `unpack_*` floors only at output points + count; zero on smooth window | unit | `pytest tests/test_greenhouse_unit_ode.py -k clip_count -x` | ❌ Wave 0 |
| DERIV-04 | Phase-1 guard tests replaced by node-supported runs (no `NotImplementedError`) | unit | `pytest tests/test_greenhouse_unit_ode.py -k node -x` | ✅ replace existing (lines 248-321) |

### Sampling Rate
- **Per task commit:** `.venv/bin/python -m pytest tests/test_greenhouse_unit_ode.py -x`
- **Per wave merge:** `.venv/bin/python -m pytest tests/`
- **Phase gate:** Full suite green before `/gsd-verify-work`.

### Wave 0 Gaps
- [ ] `tests/test_greenhouse_unit_ode.py` — add `thermal_mass`/`moisture_buffer` non-zero-tendency tests
      (replace the four guard tests at lines 248-294 + the message test at 296; keep/adapt the
      "default flags do not raise" test at 308).
- [ ] `tests/test_greenhouse_unit_ode.py` — add saturation-relaxation-sink test (vp > svp → negative
      contribution) and clip-count test (zero on smooth window).
- [ ] `equations/` primitive unit tests — `linear_exchange` and `saturation_relaxation_flux`
      (sign + zero-below-saturation), so Phase 3 PAR-04 can build on them.
- Framework install: none needed — `pytest` + `scipy` already present.

## Security Domain

> `security_enforcement: true`, `security_asvs_level: 1` in config. This is an **offline scientific
> simulator** with no network surface, no auth, no user-facing untrusted input, no persistence of
> secrets. The ASVS web-application controls do not map to this change.

### Applicable ASVS Categories
| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | no | — (no auth surface) |
| V3 Session Management | no | — (no sessions) |
| V4 Access Control | no | — (local CLI / library) |
| V5 Input Validation | yes (numeric preconditions) | Existing `ValueError` guards: `crop_water_stress ∈ [0,1]` (`ode.py:384`), positive tolerances (`scipy.py:39`), vector length checks (`ode.py:255`, `scipy.py:144`) |
| V6 Cryptography | no | — (no crypto) |

### Known Threat Patterns for offline numeric simulator
| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| Non-finite / NaN propagation through ODE state | Denial of Service (silent corrupt output) | `simulate_ivp`'s `checked_derivative` already rejects non-finite returns (`scipy.py:159-160`); keep new tendencies finite |
| Off-by-one vector corruption (7→9) producing silently wrong physics | Tampering (data integrity) | Length checks at `ode.py:255` / `:319`; derive indices from `len(NAMES)` |

No new security controls are required; the relevant control class is numeric input validation, which
the existing guard pattern already covers.

## Sources

### Primary (HIGH confidence)
- `src/greenflux/systems/greenhouse_unit_ode.py` (read in full, 2026-06-17) — five locations, guard,
  pack/unpack, derivative context, IVP wrappers.
- `src/greenflux/systems/greenhouse_unit.py` (read lines 1-130, 130-590) — explicit thermal-mass
  (360-375), moisture-buffer (445-458), supersaturation clip (475-485), params dataclass (108-138),
  state dataclass (141-153, incl. existing `thermal_mass_temperature_k`/`moisture_buffer_vapour_pressure_pa`
  fields).
- `src/greenflux/simulators/scipy.py` (read in full) — `ScipyIVPOptions` (atol vector, Phase 1),
  `simulate_ivp`, `checked_derivative`, `ScipyIVPResult`.
- `src/greenflux/equations/fluid_heat_transfer.py` (read in full) — `heat_flow_per_area` analog (528).
- `src/greenflux/equations/psychrometrics.py` (read in full) — `saturated_vapour_pressure` (8).
- `src/greenflux/equations/functions.py` (read header) — confirmed worse analog than fluid_heat_transfer.
- `tests/test_greenhouse_unit_ode.py` (read in full) — guard tests to replace (248-321), existing
  parity/pack-unpack tests to extend.
- `src/greenflux/projects/runs.py:803-832` — `_greenhouse_unit_numerical_diagnostics` (fixed-step only;
  Phase-4 IVP consumer).
- `.planning/config.json` — `nyquist_validation: true`, `security_enforcement: true` (ASVS L1).
- `.venv/bin/python -c "import scipy"` → scipy 1.17.1 [VERIFIED: local .venv].

### Secondary (MEDIUM confidence)
- scipy `solve_ivp` adaptive RK step-rejection-on-discontinuity behavior — standard knowledge of
  embedded Runge-Kutta error control (Dormand-Prince RK45); consistent with the project's own rationale
  comment at `greenhouse_unit.py:477-480` describing the explicit-Euler ringing the smooth sink avoids.

### Tertiary (LOW confidence)
- `tau_sat_s = 60.0` s default value — taken from CONTEXT discretion; not independently measured
  [ASSUMED, A4].

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH — both deps installed and version-confirmed; no new packages.
- Architecture / five locations: HIGH — every line read and line numbers re-verified this session.
- Pitfalls: HIGH for index drift / back-compat (read all sites); MEDIUM for scipy step-rejection
  (standard numerical-analysis knowledge, corroborated by in-repo comment).
- `tau_sat_s` value: LOW (calibratable, Phase 3 audits).

**Research date:** 2026-06-17
**Valid until:** 2026-07-17 (stable — internal codebase, no fast-moving external deps)
