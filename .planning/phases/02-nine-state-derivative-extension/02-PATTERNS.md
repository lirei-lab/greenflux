# Phase 2: Nine-State Derivative Extension - Pattern Map

**Mapped:** 2026-06-17
**Files analyzed:** 5 (2 created/extended primitives, 3 modified systems/tests)
**Analogs found:** 6 / 6

> Line numbers below are taken from 02-RESEARCH.md (re-verified 2026-06-17) and confirmed by
> reading the live source this session. This phase is a **numerical port + shared-primitive
> refactor — NO new physics.** Every formula already exists, validated, in the explicit path.

## File Classification

| File (action) | Role | Data Flow | Closest Analog | Match Quality |
|---------------|------|-----------|----------------|---------------|
| `src/greenflux/equations/fluid_heat_transfer.py` (add `linear_exchange`) | equation primitive | transform | `heat_flow_per_area` (`:528-534`, same file) | exact (structurally identical) |
| `src/greenflux/equations/psychrometrics.py` (add `saturation_relaxation_flux`) | equation primitive | transform | `saturated_vapour_pressure` (`:8-15`, same file) | role-match (sits beside it; reuses it) |
| `src/greenflux/systems/greenhouse_unit_ode.py` (5 atomic locations + guard removal + clip carrier) | system (pack/unpack/derivative) | event-driven (ODE RHS) | existing `canopy_node_enabled` branch (`:437-450`) | exact (in-file template) |
| `src/greenflux/systems/greenhouse_unit.py` (refactor inner formula calls only; ADD `tau_sat_s` field) | system / params dataclass | transform | existing node float fields (`:122-127`) | exact (adjacent fields) |
| `src/greenflux/simulators/scipy.py` / `ode.py` result dataclasses (surface clip count) | result dataclass | request-response | `ScipyIVPResult` diagnostic `@property` accessors (`scipy.py:55-80`) | role-match |
| `tests/test_greenhouse_unit_ode.py` (replace guard tests) | test | n/a | existing `NotImplementedError` guard tests (`:248-311`) | exact (replace in place) |

## Pattern Assignments

### 1. `equations/fluid_heat_transfer.py` — new `linear_exchange` primitive (equation, transform)

**Analog:** `heat_flow_per_area` (same file, `:528-534`) — structurally identical to the
thermal-mass term. D-04 endorses this module; `functions.py` is a worse fit (transition/pressure-drop helpers).

**Signature + style to copy (lines 528-534):**
```python
def heat_flow_per_area(
    *,
    heat_transfer_coefficient_w_m2_k: float,
    wall_temperature_k: float,
    fluid_temperature_k: float,
) -> float:
    return heat_transfer_coefficient_w_m2_k * (wall_temperature_k - fluid_temperature_k)
```

**Conventions to mirror:** leading `*,` (kw-only), explicit `-> float`, unit-suffixed arg names.
Note this analog has no docstring; the new general primitive SHOULD add one stating the sign
convention (positive = source into the local node) and that units follow the coefficient
(W/m² for a W/m²/K coef, kg/m²/s for a kg/m²/s/Pa coef). Proposed shape (RESEARCH Pattern 1):
```python
def linear_exchange(*, coefficient: float, driver: float, local: float) -> float:
    """Linear driving-force flux: coefficient * (driver - local). ..."""
    return coefficient * (driver - local)
```

**Both callers route through this** (D-01/D-02):
- Explicit thermal-mass (`greenhouse_unit.py:360-375`):
  `thermal_mass_air_heat_w_m2 = thermal_mass_air_heat_exchange_w_m2_k * (T_mass - T_air)`
- Explicit moisture-buffer (`greenhouse_unit.py:445-458`):
  `moisture_buffer_air_flux_kg_m2_s = moisture_buffer_air_exchange_kg_m2_s_pa * (vp_buffer - vp_air)`
- IVP derivative: same two calls inside the new node branches.
**Capacity division stays in each path's assembly** (kept out of this helper, D-02).

---

### 2. `equations/psychrometrics.py` — new `saturation_relaxation_flux` sink (equation, transform)

**Analog:** `saturated_vapour_pressure` (same file, `:8-15`) — the new sink sits next to it and
MUST call it for parity (D-03).

**Docstring + module style to copy (lines 1-15):**
```python
"""Psychrometric functions ported from ``Greenhouses.Functions``."""
from __future__ import annotations
from math import exp

def saturated_vapour_pressure(temperature_c: float) -> float:
    """Saturated vapour pressure in Pa.

    Port of Modelica ``Greenhouses.Functions.SaturatedVapourPressure``:
    ``pSat = -274.36 + 877.52 * exp(0.0545 * TSat)``.
    """
    return -274.36 + 877.52 * exp(0.0545 * temperature_c)
```

**Conventions to mirror:** positional scalar args (this module does NOT use kw-only — match its
local style), `-> float`, one-line-purpose + units in docstring. Proposed shape (RESEARCH Pattern 2):
```python
def saturation_relaxation_flux(
    vapour_pressure_pa: float,
    saturation_vapour_pressure_pa: float,
    tau_sat_s: float,
) -> float:
    """Smooth condensation sink relaxing supersaturated vapour toward saturation. ..."""
    return max(0.0, (vapour_pressure_pa - saturation_vapour_pressure_pa) / tau_sat_s)
```

**CRITICAL docstring note (Pitfall 2):** the `max(0.0, …)` here clamps a **flux/rate** (condensation
is one-directional) — it is the physical definition of the sink and is C0-continuous in `vp`. It is
NOT the banned in-derivative **state** clamp. Document this explicitly so plan-check/review does not
reject it.

**Caller (IVP derivative):** `svp = saturated_vapour_pressure(kelvin_to_celsius(T_air))` — the exact
call the explicit path makes at `greenhouse_unit.py:481` — then
`vapour_pressure_pa_s -= saturation_relaxation_flux(vp, svp, p.tau_sat_s)`.

---

### 3. `systems/greenhouse_unit_ode.py` — five atomic locations (system, ODE RHS)

**In-file analog for new node branches:** the `canopy_node_enabled` branch in
`_greenhouse_unit_derivative_context` (`:437-450`):
```python
if p.canopy_node_enabled:
    canopy = solve_canopy_equilibrium(...)
    crop_transpiration = canopy.transpiration
    canopy_air_term_w_m2 = canopy.canopy_air_heat_w_m2
else:
    ...
    canopy_air_term_w_m2 = -p.transpiration_sensible_fraction * crop_transpiration.e_w_m2
```
This is the template: gate on `p.<node>_node_enabled`, compute the flux, feed the air-side term into
the sensible/vapour aggregate, and produce the node's own tendency. Air sensible aggregate is at
`:470-479` (`sensible_w` → `air_temperature_k_s = sensible_w / air.heat_capacity_j_k`); add
`+ thermal_mass_air_heat_w_m2` there. Moisture-buffer `+flux` goes into the vapour aggregate
(RESEARCH cites `vapour_net_kg_s`, `:532` region).

**The five locations to extend atomically (D-05), confirmed line numbers:**

| # | Location | Line | Change |
|---|----------|------|--------|
| 1 | `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES` | `:29-37` | 7 → 9 entries: add `"thermal_mass_temperature_k"` (7), `"moisture_buffer_vapour_pressure_pa"` (8) |
| 2 | `GreenhouseUnitClimateDerivatives` dataclass + `.values` | `:42-64` | add `thermal_mass_temperature_k_s`, `moisture_buffer_vapour_pressure_pa_s` fields + 2 `.values` entries |
| 3 | `pack_greenhouse_unit_climate_state` | `:213-244` | append index 7 (seed `state.thermal_mass_temperature_k or state.air_temperature_k`) and index 8 (seed `… or state.vapour_pressure_pa`) |
| 4 | `unpack_greenhouse_unit_climate_state` (length check `:255`) | `:247-266` | read `values[7]`/`values[8]` into the two new `GreenhouseUnitState` fields |
| 5 | `_greenhouse_unit_derivative_context` | `:377-599` | add `thermal_mass_node_enabled` / `moisture_buffer_node_enabled` branches (modeled on `:437`); return new tendencies; replace implicit vapour clamp with `-= saturation_relaxation_flux(...)` |

**Names tuple style (`:29-37`):** flat tuple of `"<name>"` strings, index-ordered.
**Derivatives dataclass style (`:42-64`):** `@dataclass(frozen=True)`, `<name>_s: float` fields,
`.values` `@property` returning the tuple in the SAME order as the names tuple.
**Packer seeding pattern to mirror** — the explicit `None`-default fallback (`greenhouse_unit.py:360-375`,
`:445-458`): `state.thermal_mass_temperature_k if … is not None else state.air_temperature_k`.

**Guard to REMOVE (same change, D-05):** `_reject_unsupported_ivp_nodes` (`:120-139`) + its two call
sites (RESEARCH cites `:683`, `:719`). The function currently raises `NotImplementedError` for both
node flags — delete it and both call sites.

**Pitfall 3 (index drift):** derive every index from `len(GREENHOUSE_UNIT_CLIMATE_STATE_NAMES)`
(already done at `:325`; crop offset / `fruit_count_start = offset + 7` at `:326`). The length check
at `:255`/`:319` will catch a partial extension loudly.

---

### 4. `systems/greenhouse_unit.py` — add `tau_sat_s` field + refactor inner formula calls

**Analog for the new field:** the adjacent node float fields on `GreenhouseUnitParameters`
(`@dataclass(frozen=True, kw_only=True)`, `:108`), e.g. (`:122-127`):
```python
thermal_mass_heat_capacity_j_m2_k: float = 1.0e5
thermal_mass_air_heat_exchange_w_m2_k: float = 3.0
...
moisture_buffer_air_exchange_kg_m2_s_pa: float = 2.0e-8
```
**Add:** `tau_sat_s: float = 60.0` anywhere in the field list. `kw_only=True` removes positional
ordering constraints; the default keeps all existing callers (`replace(...)` / keyword construction)
unaffected — back-compat verified (Pitfall 4). Plain `float`, no `NDArray`/hash caveat.

**Refactor scope (D-01, minimal):** ONLY the inner formula calls of the explicit thermal-mass
(`:360-375`) and moisture-buffer (`:445-458`) blocks become `linear_exchange(...)` calls. The explicit
assembly and its hard `min(vp, svp)` supersaturation clip (`:475-485`) **stay untouched** — explicit
keeps `min()`; only IVP uses the smooth sink.

---

### 5. Clip-count threading — IVP result dataclasses (result, request-response)

**Analog for surfacing diagnostics:** `ScipyIVPResult` (`scipy.py:47-80`) surfaces solver diagnostics
as `@property` accessors (`evaluation_count`, `jacobian_evaluation_count`, `status` via
`getattr(self.solver_result, "nfev", 0)`). The clip count follows this "expose a named diagnostic on
the result" spirit — but `ScipyIVPResult` has no clip field, so per RESEARCH attach it to the
**`ode.py` result dataclasses** instead: `GreenhouseUnitClimateIVPResult` (`ode.py:67-80`) and
`GreenhouseUnitIVPResult` (`ode.py:96-110`), both `@dataclass(frozen=True)` holding `ivp_result` +
`states`.

**Pattern (RESEARCH Pattern 3):** the IVP wrapper owns a closure-captured mutable carrier (e.g.
`clip_state = {"count": 0}`); the per-output `unpack_*` loop (RESEARCH cites `:700-703` / `:736-739`),
which already applies the floor at `unpack_greenhouse_unit_climate_state` (`:259-262`,
`max(0.0, values[i])` for vapour/co2/local_co2), increments the carrier when the floor fires
(`values[i] < 0.0`). The total is attached to the returned result dataclass — suggested field
`vapour_pressure_clipping_event_count: int`. **Alternative (A2):** post-hoc recompute at output points
from `ivp_result.states`, keeping `unpack_*` pure. NO module-level mutable state (CLAUDE.md ban); NO
clamp inside the derivative. Downstream `_greenhouse_unit_numerical_diagnostics` (`runs.py:803`) is
fixed-step-only today — Phase 4 (WIRE-04) consumes the count; **do not modify `runs.py` this phase.**

---

### 6. `tests/test_greenhouse_unit_ode.py` — replace guard tests (test)

**Analog (to replace in place):** the four `NotImplementedError` guard tests + message test at
`:248-306`, and the `_unit_with_node` helper at `:244-246`:
```python
def _unit_with_node(self, **flag):
    base = self.isolated_unit()
    return GreenhouseUnit(replace(base.parameters, **flag))

def test_full_state_ivp_notimplemented_for_thermal_mass_node(self):
    unit = self._unit_with_node(thermal_mass_node_enabled=True)
    with self.assertRaisesRegex(NotImplementedError, "thermal_mass_node_enabled"):
        simulate_greenhouse_unit_ivp(unit, initial_state=self.cropless_state(),
            input_schedule=self._schedule, start_s=0.0, stop_s=60.0, t_eval_s=(0.0, 60.0))
```
**Replace** the four guard tests (`:248-294`) + message test (`:296-306`) with non-zero-tendency
assertions (SC-5): enable each node via `_unit_with_node(...)`, build the derivative context, and
assert `thermal_mass_temperature_k_s` / `moisture_buffer_vapour_pressure_pa_s` are non-zero, plus a
saturation-sink test (vp > svp → negative vapour contribution) and a clip-count test (zero on a smooth
window). **Keep/adapt** `test_default_flags_do_not_raise_notimplemented` (`:308`) — it should now
simply assert the run proceeds.

**Reuse harness:** `unittest.TestCase` (stdlib, run via pytest), `_unit_with_node`, `_schedule`
(`:238-242`), `cropless_state` (`:230-236`). Quick run:
`.venv/bin/python -m pytest tests/test_greenhouse_unit_ode.py -x`.

## Shared Patterns

### One svp source, one exchange formula, two callers (the spine — D-01)
**Sources:** `equations/fluid_heat_transfer.py::heat_flow_per_area` (analog) →
new `linear_exchange`; `equations/psychrometrics.py::saturated_vapour_pressure`.
**Apply to:** explicit thermal-mass/moisture-buffer blocks AND the IVP derivative node branches.
Every divergence between the paths is a future Phase-3 parity-test failure.

### Frozen kw-only dataclasses, unit-suffixed fields
**Source:** `GreenhouseUnitParameters` (`greenhouse_unit.py:108`, `frozen=True, kw_only=True`),
`GreenhouseUnitClimateDerivatives` (`ode.py:42`, `frozen=True`).
**Apply to:** the new `tau_sat_s` field, the two new derivative fields, the clip-count result field.

### No state clamp inside the derivative; floor only at output (DERIV-05 / Out-of-Scope)
**Source:** existing floor in `unpack_greenhouse_unit_climate_state` (`ode.py:259-262`).
**Apply to:** all new tendency code — the smooth sink's `max(0.0,…)` is a flux (allowed); a state
floor inside `derivative()` is banned. Clip counting happens in the wrapper/unpack, not the derivative.

### Diagnostic surfaced as a named field/accessor on the result
**Source:** `ScipyIVPResult` `@property` accessors (`scipy.py:55-80`); explicit
`*_clipping_*` flux fields (e.g. `vapour_pressure_supersaturation_clipping_pa`).
**Apply to:** the IVP clip-count field on the `ode.py` result dataclasses.

## No Analog Found

None. Every new artifact has a close in-codebase analog (this is a port + refactor phase).

## Metadata

**Analog search scope:** `src/greenflux/equations/`, `src/greenflux/systems/`,
`src/greenflux/simulators/`, `tests/`.
**Files scanned:** 6 (read targeted ranges; no whole-file re-reads).
**Pattern extraction date:** 2026-06-17
