# Phase 4: Replay and Project-Run Wiring - Pattern Map

**Mapped:** 2026-06-20
**Files analyzed:** 4 modified (no new modules — wiring phase)
**Analogs found:** 5 / 5 (every target mirrors an in-file/in-module analog)

This is a WIRING phase: every "new" surface closely mirrors an EXISTING fixed-step
analog **in the same module**. Pattern assignments below point each edit at the live
code it must replicate, with verified line numbers.

## File Classification

| Modified File | Role | Data Flow | Closest Analog (same file) | Match Quality |
|---------------|------|-----------|----------------------------|---------------|
| `src/greenflux/analysis/greenlight_validation.py` | analysis / replay driver | request-response (per-interval integrate) | explicit substep loop `533-593` + `_sample_from_state`/`_metrics` `1601-1673` | exact |
| `src/greenflux/analysis/greenlight_validation.py` (CO2 helper) | utility (pure scalar) | transform | inline dose law `577-582` + cap resolution `530-532` | exact |
| `src/greenflux/systems/greenhouse_unit_ode.py` | systems / ODE pack-unpack | transform (post-hoc count) | `_climate_clip_event_counts` `724-739` + IVP result dataclasses `83-122` | exact (extend) |
| `src/greenflux/projects/runs.py` (diagnostics) | projects / aggregator | batch | `_greenhouse_unit_numerical_diagnostics` `803-832` + summary `766-800` | exact (extend) |
| `src/greenflux/projects/runs.py` (CSV) | projects / writer | file-I/O | `_write_greenhouse_unit_timeseries` header `702-730` rows `731-763` | exact (extend) |
| `src/greenflux/projects/builder.py` (clip routing) | projects / IVP conversion | transform | `_greenhouse_unit_ivp_to_simulation_result` `257-285` | exact (extend) |

## Pattern Assignments

### 1. IVP option on `simulate_greenlight_open_loop` (analysis, request-response)

**File:** `src/greenflux/analysis/greenlight_validation.py`
**Analog:** the explicit substep loop in the SAME function, `533-593`.

**Cap resolution to lift out of the loop** (`530-532`):
```python
setpoint_dose_cap_mg_m2_s = co2_setpoint_capacity_mg_m2_s
if co2_setpoint_gain_mg_m2_s_per_ppm > 0.0 and setpoint_dose_cap_mg_m2_s is None:
    setpoint_dose_cap_mg_m2_s = project.equipment_inventory().co2_source.dose(1.0).co2_flow_mg_m2_s
```

**Per-interval forcing + sample contract to replicate** (`559-593`):
```python
inputs = _inputs_from_record(
    project, record, state,
    pipe_heat_transfer_multiplier=pipe_heat_transfer_multiplier,
    ventilation_opening_scale=ventilation_opening_scale,
    co2_injection_duty_factor=co2_injection_duty_factor,
    co2_effective_signal=co2_memory_output.effective_control,
    condensation_multiplier=condensation_multiplier,
    humidity_control=humidity_controls_by_time.get(next_record.time_s),
)
...
step = unit.step(state, inputs, dt_s=sub_dt_s, time_s=record.time_s + sub_index * sub_dt_s)
state = step.state
samples.append(
    _sample_from_state(next_record, state, inputs, step.fluxes,
                       crop_lai=unit.crop_model.lai(state.crop)))
```

**Convention to replicate:**
- Add `ivp_options: ScipyIVPOptions | None = None`; default `None` keeps the explicit path
  byte-for-byte unchanged (Pitfall 6 — explicit path is the deterministic dataset generator).
- When `ivp_options` is set, replace ONLY the inner substep loop: build a `(time_s, state)`
  input-schedule closure (record-only forcing from the `_inputs_from_record` shape + the
  shared CO2 helper), call `simulate_greenhouse_unit_ivp` for the single interval with
  `start_s=record.time_s, stop_s=next_record.time_s, t_eval_s=(next_record.time_s,)`,
  `options=replace(ivp_options, max_step_s=dt_s)` (D-02).
- Thread `state = ivp.final_state`; then recompute fluxes with ONE `unit.step(prev_state,
  inputs, dt_s, time_s)` (exactly as `builder.py:278`) so `_sample_from_state` is called
  **unchanged** and `_metrics` yields the identical `{air_temperature_c,
  relative_humidity_percent, vapour_pressure_pa, co2_ppm}` dict (SC-1).
- Call `simulate_greenhouse_unit_ivp` (FULL state), NOT `simulate_greenhouse_unit_climate_ivp`
  (Pitfall 4). Use scalar `atol`, or a vector sized to `len(greenhouse_unit_state_names(unit))`
  — a 9-length vector is climate-only and raises on the full path (Pitfall 5).
- Accumulate `ivp.*_clipping_event_count` per interval; surface worst `ivp.ivp_result.status`
  for the SC-2 `status != -1` assertion.

---

### 2. Shared CO2 dose helper (utility, transform) — D-01

**File:** `src/greenflux/analysis/greenlight_validation.py` (module-private `_co2_setpoint_dose_mg_m2_s`)
**Analog:** the inline dose law in the SAME module, `577-582`.

**Exact law to extract verbatim** (`577-582`):
```python
elif co2_setpoint_gain_mg_m2_s_per_ppm > 0.0 and next_record.indoor_co2_ppm is not None:
    dose = co2_setpoint_gain_mg_m2_s_per_ppm * (next_record.indoor_co2_ppm - co2_mg_m3_to_ppm(state.co2_mg_m3))
    dose = max(0.0, dose)
    if setpoint_dose_cap_mg_m2_s is not None:
        dose = min(dose, setpoint_dose_cap_mg_m2_s)
    inputs = replace(inputs, co2_injection_mg_m2_s=dose)
```

**Convention to replicate:**
- Pure kw-only function, unit-suffixed args (CONVENTIONS): `def _co2_setpoint_dose_mg_m2_s(*,
  gain_mg_m2_s_per_ppm, setpoint_co2_ppm, current_co2_mg_m3, capacity_mg_m2_s) -> float`.
  Body is the identical three lines (`gain*(setpoint-ppm(current))`, `max(0,·)`, optional
  `min(·,cap)`). Reuses `co2_mg_m3_to_ppm` from `constants` (acyclic).
- BOTH the explicit substep loop (line 582) AND the IVP `(time_s, state)` closure call it —
  single source of truth so the paths structurally cannot drift (named "diverging fixed-step/
  IVP physics" anti-pattern).
- The `max(0.0, …)` here is a controller-output floor on an INPUT, NOT a state-derivative
  clip — it does not violate the "no silent `max(0.0,…)` in the derivative" rule. Never put
  this dose inside `_greenhouse_unit_derivative_context` (WIRE-02 locked).
- Module home is Claude's discretion; in-module keeps the graph acyclic with no new edge.
  If a `controls/`/`equipment/` home is chosen, verify
  `tests/test_architecture.py::test_internal_import_graph_has_no_cycles`.

---

### 3. Moisture-buffer non-negativity clip count (systems, transform) — D-04

**File:** `src/greenflux/systems/greenhouse_unit_ode.py`
**Analog:** `_climate_clip_event_counts`, `724-739` (post-hoc count, not a mutable accumulator).

**Existing counter pattern to EXTEND** (`735-739`):
```python
return (
    int(np.count_nonzero(raw_states[1] < 0.0)),   # vapour_pressure_pa
    int(np.count_nonzero(raw_states[2] < 0.0)),   # co2_mg_m3
    int(np.count_nonzero(raw_states[3] < 0.0)),   # local_co2_mg_m3
)
```

**Convention to replicate:**
- Add a fourth post-hoc count `int(np.count_nonzero(raw_states[8] < 0.0))` for state index 8
  (`moisture_buffer_vapour_pressure_pa`, `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES[8]`). Match the
  existing `count_nonzero(raw_states[i] < 0.0)` post-hoc form — do NOT add a mutable accumulator
  inside `unpack_*` (Pitfall 3; would violate "no module-level mutable state").
- Floor at reported points only; **no clamp in the derivative** (DERIV-05). Today index 8 is
  passed through unfloored in `unpack_*` — add a floor + count at output, mirroring how
  indices 1–3 are floored-and-counted.
- Add a `moisture_buffer_clipping_event_count` field to `GreenhouseUnitClimateIVPResult` (`77-88`)
  AND `GreenhouseUnitIVPResult` (`112-122`) alongside the existing vapour/co2/local-co2 count
  fields (frozen dataclass; extend, do not mutate).

---

### 4. Four `numerical_diagnostics` keys + IVP clip routing (projects, batch) — D-03/D-05

**File:** `src/greenflux/projects/runs.py` (`_greenhouse_unit_numerical_diagnostics` `803-832`)
plus `src/greenflux/projects/builder.py` (`_greenhouse_unit_ivp_to_simulation_result` `257-285`).

**Existing aggregator pattern to EXTEND** (`821-832`):
```python
return {
    "step_count": len(vapour),
    "vapour_pressure_clipping_event_count": sum(1 for value in vapour if value > 0.0),
    "vapour_pressure_clipping_total_pa": sum(vapour),
    "vapour_pressure_clipping_max_pa": max(vapour, default=0.0),
    "vapour_pressure_supersaturation_clipping_event_count": ...,
    ...
    "co2_clipping_event_count": sum(1 for value in co2 if value > 0.0),
    "co2_clipping_total_mg_m3": sum(co2),
    "co2_clipping_max_mg_m3": max(co2, default=0.0),
}
```

**THE TRAP (Pitfall 1):** the four REQUIRED bare keys — `vapour_pressure_clipping_pa`,
`vapour_pressure_supersaturation_clipping_pa`, `co2_clipping_mg_m3`, `moisture_buffer_clipping_pa`
— do NOT exist in any summary today. They are the field names on `GreenhouseUnitFluxes`
(`greenhouse_unit.py:206,232,242`), so they look present but the aggregator RENAMES them to
`*_event_count`/`*_total_*`/`*_max_*`. ADD the four bare keys; do NOT rename/remove the existing
ones (`tests/test_projects.py:573` asserts `vapour_pressure_clipping_event_count == 0`).

**Convention to replicate:**
- Add four bare-named keys carrying explicit numeric **event counts** (A1 — confirm with planner;
  "counts" wording + IVP accumulator are count-based). Zero is valid, absent is a WIRE-04 fail.
- Supersaturation bare key stays the honest hard-clip count (~0 on IVP — the smooth sink absorbs
  it, D-05). Never put the sink integral under it; an optional separate
  `saturation_sink_removed_vapour_pa` key may be added but is not required.

**Clip routing trap (Pitfall 2) — analog `builder.py:257-285`:** today
`_greenhouse_unit_ivp_to_simulation_result` forwards only `diagnostics or {}` (and the caller
passes just `{"solver_diagnostics": …}`); the per-interval IVP `*_clipping_event_count` fields are
DROPPED, and the aggregator reads off `record.step.fluxes` — which on the IVP path is the
RECOMPUTED diagnostic `unit.step` at line 278 (single re-evaluation, under-reports). Thread the
`GreenhouseUnitIVPResult.*_clipping_event_count` counts into the `diagnostics` dict (e.g. a
`clip_event_counts` sub-dict), then branch the aggregator to read accumulator counts on the IVP
path instead of `record.step.fluxes` (D-03).

---

### 5. Two new CSV buffer columns (projects, file-I/O) — D-06

**File:** `src/greenflux/projects/runs.py` (`_write_greenhouse_unit_timeseries` `696-763`)
**Analog:** the existing climate-state columns + None-guard rows in the SAME writer.

**Existing header pattern to EXTEND** (`726-728`):
```python
"vapour_pressure_clipping_pa",
"vapour_pressure_supersaturation_clipping_pa",
"co2_clipping_mg_m3",
```

**Existing None-guard row pattern to replicate** (`747,759-761`):
```python
fluxes.local_co2_mg_m3 if fluxes is not None else state.local_co2_mg_m3 or "",
...
fluxes.vapour_pressure_clipping_pa if fluxes is not None else "",
```

**Convention to replicate:**
- Append `thermal_mass_temperature_k` and `moisture_buffer_vapour_pressure_pa` to the header
  tuple (`702-730`) and a matching value per row (`735-763`). Both are `GreenhouseUnitState`
  `float | None` fields (`greenhouse_unit.py:156-157`).
- Blank when the node is disabled, matching the existing absent pattern:
  `state.thermal_mass_temperature_k if state.thermal_mass_temperature_k is not None else ""`
  and likewise for `moisture_buffer_vapour_pressure_pa`.
- Single shared writer → columns appear for BOTH solvers (D-06); solver-dependent schema is
  rejected. Appended columns are safe for the substring `assertIn` CSV-header tests.

## Shared Patterns

### CO2 dose law (single source of truth)
**Source:** `analysis/greenlight_validation.py:577-582`
**Apply to:** the explicit substep loop AND the IVP input-schedule closure (D-01).
Both import one helper; reimplementing the law twice is the named "diverging physics" anti-pattern.

### Post-hoc clip counting (no derivative clamp, no mutable accumulator)
**Source:** `systems/greenhouse_unit_ode.py:724-739`
**Apply to:** every clip count including the new moisture-buffer one (D-03/D-04). Count
`raw_states[i] < 0.0` from `solve_ivp` output; keep `unpack_*` pure (DERIV-05).

### Frozen-dataclass extension via field addition
**Source:** `GreenhouseUnitClimateIVPResult` `83-122`, `GreenhouseUnitStep` `builder.py:279-283`
**Apply to:** the new `moisture_buffer_clipping_event_count` field. Add a field; never mutate;
construct via `dataclasses.replace` where threading existing instances.

### None-guard CSV / absent-flux blank
**Source:** `projects/runs.py:747,759-761`
**Apply to:** the two new buffer columns and any node-disabled field — `value if value is not
None else ""`.

### Additive diagnostics keys (back-compat)
**Source:** `projects/runs.py:821-832`; test contract `tests/test_projects.py:573`
**Apply to:** the four bare WIRE-04 keys. ADD alongside the existing `*_event_count`/`*_total`/
`*_max` keys; never rename or drop them.

## No Analog Found

None. Every Phase-4 surface mirrors an existing in-module fixed-step analog — the planner does not
need to fall back to RESEARCH.md generic patterns for any file.

## Metadata

**Analog search scope:** `src/greenflux/analysis/`, `src/greenflux/systems/`,
`src/greenflux/projects/`, `src/greenflux/simulators/` (line-verified this session).
**Files scanned:** 4 source files re-read at the cited ranges (greenlight_validation.py 525-593,
greenhouse_unit_ode.py 718-762, runs.py 696-832, builder.py 255-289); all line numbers confirmed
against live source.
**Pattern extraction date:** 2026-06-20
