# Phase 1: Solver API Foundation - Context

**Gathered:** 2026-06-15
**Status:** Ready for planning

<domain>
## Phase Boundary

This phase delivers two API-surface changes to the IVP solver, with **no new physics**:

1. **Per-state `atol` vector support** — `ScipyIVPOptions` accepts `absolute_tolerance` as either a scalar or an array and passes it unchanged to `solve_ivp`; existing scalar callers are unaffected (SOLV-01).
2. **A loud `NotImplementedError` guard** — calling the IVP path with `thermal_mass_node_enabled` or `moisture_buffer_node_enabled` raises an actionable error instead of today's silent physics drop (SOLV-02).

The node physics itself (extending the derivative to nine states) is **Phase 2** and is out of scope here. The climate state vector stays at its current **7 states** this phase.

</domain>

<decisions>
## Implementation Decisions

### Per-state atol API (SOLV-01)
- **D-01:** Broaden the existing field **in place** — `ScipyIVPOptions.absolute_tolerance` changes from `float` to `float | NDArray`. Do not add a second parallel field. Scalar callers must remain unchanged.
- **D-02:** `__post_init__` must validate element-wise: every element `> 0` and finite. Today's `self.absolute_tolerance <= 0.0` scalar check **breaks on arrays** ([scipy.py:34](../../../src/greenflux/simulators/scipy.py#L34)) and must be made array-safe (e.g. normalize via `np.asarray` and check `np.all(...)`).
- **D-03:** Validate the array **length at the `simulate_ivp` call site**, where `y0` is known — assert `len(atol) == y0.size` and raise a clear domain-level `ValueError` on mismatch. The options dataclass itself cannot length-check (it does not know the state count). This is the guard that will catch the off-by-one when the vector goes 7→9 states in Phase 2.

### NotImplementedError guard (SOLV-02)
- **D-04:** **Fail-fast before integration.** Raise when the IVP derivative context / unit-ODE is built from params — before `solve_ivp` runs — so the user gets one clean error and no partial integration. Do **not** raise from inside the per-step derivative (that surfaces mid-integration, wrapped by scipy, harder to read).
- **D-05:** Trigger condition: either `thermal_mass_node_enabled` or `moisture_buffer_node_enabled` being `True` on the params trips the guard.
- **D-06:** The message must be **actionable** — it should name the unsupported node(s) and tell the user to use `--solver fixed` (or wait for Phase 2 node support) rather than just stating "not implemented".

### Accepted consequence — IVP project-run now raises
- **D-07:** Making the guard loud means `project-run --solver ivp` on the real `project.json` files (which have these nodes enabled) will now **raise** instead of silently returning wrong physics. This is the **intended Phase 1 end-state** — IVP-with-nodes is currently silently wrong, so raising until Phase 2 lands the physics is correct. No softer/opt-in escape hatch this phase.

### Claude's Discretion
- Exact guard message wording (must satisfy D-06's actionability bar).
- Exact location/function in `greenhouse_unit_ode.py` (or its wrapper) where the fail-fast guard is planted — pick the single build-time entry point that both the replay path and `project-run` flow through.
- Test structure for asserting `NotImplementedError` per node in `test_greenhouse_unit_ode.py`.

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Requirements & roadmap
- `.planning/ROADMAP.md` §"Phase 1: Solver API Foundation" — goal + 3 success criteria.
- `.planning/REQUIREMENTS.md` — SOLV-01, SOLV-02 (lines 12–13).
- `.planning/PROJECT.md` — milestone framing; note the confirmed node-asymmetry (ode has zero thermal-mass/moisture-buffer references).

### Code under change
- `src/greenflux/simulators/scipy.py` — `ScipyIVPOptions` (line 20), `__post_init__` scalar-`atol` check (line 34), `absolute_tolerance` → `solve_ivp` atol (line 157), `simulate_ivp` (line 106, where `y0` length is known).
- `src/greenflux/systems/greenhouse_unit_ode.py` — `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES` (7 entries, line 28); `canopy_node_enabled` branch (line 414) is the only node flag the derivative reads today — thermal-mass/moisture-buffer are absent (the silent drop).
- `src/greenflux/systems/greenhouse_unit.py` — `thermal_mass_node_enabled` (line 121), `moisture_buffer_node_enabled` (line 125) param flags that trip the guard.
- `tests/test_greenhouse_unit_ode.py` — home for the new `NotImplementedError` assertions (SC-3).

### Conventions
- `.planning/codebase/CONVENTIONS.md` — frozen dataclasses, kw-only fns, no silent `max(0.0, …)` guards, `ValueError` for precondition violations.

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `ScipyIVPOptions.__post_init__` already centralizes tolerance validation — extend it for the array case rather than scattering checks.
- `simulate_ivp` already builds `y0 = np.asarray(...)` and validates its shape/finiteness ([scipy.py:131-137](../../../src/greenflux/simulators/scipy.py#L131)) — the natural home for the array-length check (D-03).

### Established Patterns
- Precondition guards raise `ValueError` at the top of the function; the new array checks should follow this.
- Frozen dataclass equality/hashing caveat: an `NDArray` field on a `frozen=True` dataclass breaks default `__eq__`/`__hash__` — **research flag** for the planner to confirm no caller relies on `ScipyIVPOptions` equality/hashing, or to handle it explicitly.

### Integration Points
- `solve_ivp` accepts a scalar or array `atol` natively, so the array flows through unchanged once validated (SOLV-01).
- The fail-fast guard must sit on the single build-time path shared by both `simulate_greenlight_open_loop` (replay) and `project-run --solver ivp`.

</code_context>

<specifics>
## Specific Ideas

Scalar back-compat is the hard constraint: existing `ScipyIVPOptions(absolute_tolerance=1e-9)` callers must behave identically (SC-1). The array example to support: `ScipyIVPOptions(atol=np.array([1e-3, 0.1, 0.1, ...]))` passes through unchanged.

</specifics>

<deferred>
## Deferred Ideas

- **Node physics in the derivative** (thermal-mass, moisture-buffer, nine-state vector, smooth saturation sink, clip accumulator) — **Phase 2**. The SOLV-02 guards are removed in that same atomic change.
- **Softer IVP-run path** (warn-and-drop opt-in so `project-run --solver ivp` still runs with nodes enabled) — explicitly rejected for Phase 1 (D-07); not deferred to a later phase either, since Phase 2 makes it moot.

</deferred>

---

*Phase: 1-Solver API Foundation*
*Context gathered: 2026-06-15*
