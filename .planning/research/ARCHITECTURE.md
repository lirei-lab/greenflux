# Architecture Research

**Domain:** Coupling fixed-step physical nodes into a shared adaptive ODE derivative (GreenFlux IVP parity milestone)
**Researched:** 2026-06-15
**Confidence:** HIGH — derived entirely from direct code inspection of the production codebase; no speculative sources.

---

## The Core Problem: Two Code Paths, Divergent Physics

The simulator currently has two integration paths that nominally share the same physical model but do not share the same derivative code:

- `greenhouse_unit.py` — `GreenhouseUnit.step(state, inputs, dt_s, time_s)` — the explicit fixed-step path. It is the authoritative physics assembly: thermal-mass node (L360–379), moisture-buffer node (L445–474), saturation cap (L481–486), CO2 setpoint dosing (in `simulate_greenlight_open_loop` L577–582), and all clipping diagnostics.
- `greenhouse_unit_ode.py` — `_greenhouse_unit_derivative_context(unit, state, inputs, time_s)` — the ODE derivative. It calls the same flow functions (`ventilation_heat_and_vapour`, `canopy_transpiration`, `co2_ventilation2_flow`, `_surface_condensation_kg_m2_s`) but has **zero references** to `thermal_mass_temperature_k` or `moisture_buffer_vapour_pressure_pa`. The air temperature derivative at L456 is missing the `thermal_mass_air_heat_w_m2` term that `greenhouse_unit.py` adds at L395.

The milestone goal is to close this gap using a **single-source-of-truth derivative function** that both paths use, rather than maintaining two parallel implementations.

---

## Standard Architecture

### System Overview

```
┌─────────────────────────────────────────────────────────────────────────┐
│  Entry points                                                            │
│  cli.py  ·  examples/  ·  analysis/greenlight_validation.py             │
│           ·  projects/runs.py                                            │
└───┬────────────────────────────────┬───────────────────────────────────┘
    │                                │
    ▼                                ▼
┌───────────────────────┐  ┌─────────────────────────────────────────────┐
│  Fixed-step path      │  │  IVP path                                   │
│  simulators/core.py   │  │  simulators/scipy.py  (simulate_ivp)        │
│  simulate_fixed_step  │  │  simulate_greenhouse_unit_climate_ivp       │
└──────────┬────────────┘  └──────────────────┬──────────────────────────┘
           │                                   │
           │  calls GreenhouseUnit.step        │  calls greenhouse_unit_climate_derivatives
           │  (explicit Euler per sub-step)    │  (per solver evaluation)
           │                                   │
           ▼                                   ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  SHARED DERIVATIVE LAYER  (the target state for this milestone)         │
│                                                                         │
│  greenhouse_unit_ode.py                                                 │
│  ┌───────────────────────────────────────────────────────────────────┐  │
│  │  _greenhouse_unit_derivative_context(unit, state, inputs, t)      │  │
│  │                                                                   │  │
│  │  Today:  canopy + transpiration + surface condensation            │  │
│  │          + cover/screen/floor temperatures + CO2 + local CO2      │  │
│  │                                                                   │  │
│  │  After:  + thermal_mass_temperature_k tendency                    │  │
│  │          + moisture_buffer_vapour_pressure_pa tendency            │  │
│  │          + moisture_buffer→air vapour flux term in vapour_pa_s    │  │
│  │          + thermal_mass→air heat flux term in air_temperature_k_s │  │
│  │          + smooth excess-vapour condensation sink                 │  │
│  └───────────────────────────────────────────────────────────────────┘  │
│                                                                         │
│  GreenhouseUnit.step calls this context internally, then applies:       │
│    - dt_s * tendency for each state                                     │
│    - saturation hard-clip (post-step, explicit path only)               │
│    - non-negative floor (post-step, explicit path only)                 │
│    - clipping diagnostics recorded on GreenhouseUnitFluxes              │
└───────────────────┬──────────────────────┬──────────────────────────────┘
                    │                      │
                    ▼                      ▼
     ┌──────────────────────┐   ┌──────────────────────────────────────┐
     │  flows/              │   │  equations/                          │
     │  heat_and_vapour.py  │   │  psychrometrics.py                   │
     │  canopy_transpir.py  │   │  fluid_flow.py                       │
     │  mass_transfer.py    │   │  fluid_heat_transfer.py              │
     │  ventilation.py      │   │  functions.py                        │
     └──────────────────────┘   └──────────────────────────────────────┘
```

### Component Responsibilities

| Component | Responsibility | File |
|-----------|---------------|------|
| `_greenhouse_unit_derivative_context` | Single-source-of-truth tendency computation for all nine climate states. Pure function: takes `(unit, state, inputs, time_s)`, returns `_GreenhouseUnitDerivativeContext` with `GreenhouseUnitClimateDerivatives` (to be extended to 9 fields). No clipping, no saturation hard-cut. | `systems/greenhouse_unit_ode.py` |
| `GreenhouseUnit.step` | Explicit fixed-step integrator. Calls `_greenhouse_unit_derivative_context` (or mirrors it), applies `dt_s` Euler step, then applies post-step projections (saturation cap, non-negative floor) and records clipping diagnostics on `GreenhouseUnitFluxes`. | `systems/greenhouse_unit.py` |
| `pack_greenhouse_unit_climate_state` / `unpack_greenhouse_unit_climate_state` | Bridge between `GreenhouseUnitState` dataclass and the flat float vector required by SciPy. Must be extended to include `thermal_mass_temperature_k` (index 7) and `moisture_buffer_vapour_pressure_pa` (index 8). Unpack applies non-negative floor as a last-resort safety catch; clipping count must be emitted as a diagnostic, not silently absorbed. | `systems/greenhouse_unit_ode.py` |
| `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES` | Ordered tuple naming the ODE state vector. Currently 7 entries. Will become 9 after node addition. | `systems/greenhouse_unit_ode.py` |
| `GreenhouseUnitClimateDerivatives` | Named derivative struct matching the state vector. Currently 7 fields. Will gain `thermal_mass_temperature_k_s` and `moisture_buffer_vapour_pressure_pa_s`. | `systems/greenhouse_unit_ode.py` |
| `simulate_greenhouse_unit_climate_ivp` | Thin adapter: packs initial state, calls `simulate_ivp` from `simulators/scipy.py`, chains per-record intervals, unpacks result states. Receives `input_schedule: GreenhouseUnitClimateInputSchedule` which is the single point of variability between replay and project-run contexts. | `systems/greenhouse_unit_ode.py` |
| `GreenhouseUnitClimateInputSchedule` | Type alias `Callable[[float, GreenhouseUnitState], GreenhouseUnitInputs]`. The schedule closure is the only place where external forcing and the CO2 setpoint controller are evaluated. The derivative function itself is pure and schedule-agnostic. | `systems/greenhouse_unit_ode.py` |
| `ScipyIVPOptions` | Holds `method`, `rtol`, `atol` (scalar or `NDArray`), `max_step_s`. Must be extended to accept `atol: float | NDArray[np.float64]` and pass it through to `solve_ivp`. | `simulators/scipy.py` |
| `simulate_greenlight_open_loop` | GreenLight replay driver. Currently: builds inputs per 300 s record, runs explicit sub-steps. After wiring: accepts `ivp_options: ScipyIVPOptions | None`; when set, integrates each 300 s record interval with `simulate_greenhouse_unit_climate_ivp` instead of the explicit sub-step loop. The CO2 setpoint controller is moved into the `input_schedule` factory function. | `analysis/greenlight_validation.py` |
| `run_project_greenhouse_unit_case` | Project-run orchestrator. Currently routes `--solver ivp` to `simulate_greenhouse_unit_climate_ivp` without thermal-mass or moisture-buffer nodes. After wiring: same routing path; the new derivative terms are transparent because they are inside `_greenhouse_unit_derivative_context`. | `projects/runs.py` |

---

## Recommended Project Structure

No new top-level directories are needed. All changes are within existing files:

```
src/greenflux/
├── systems/
│   ├── greenhouse_unit.py       # Unchanged interface; internal tendency terms aligned with ODE
│   └── greenhouse_unit_ode.py   # PRIMARY CHANGE FILE — see "Where Each Thing Lives" below
├── simulators/
│   └── scipy.py                 # atol: float | NDArray extension to ScipyIVPOptions + simulate_ivp
├── analysis/
│   └── greenlight_validation.py # Add ivp_options param; move CO2 controller into input_schedule factory
└── projects/
    └── runs.py                  # Extend IVP result → CSV/JSON for two new buffer states

tests/
├── test_greenhouse_unit_ode.py  # Extend existing parity tests; add 9-state parity test
└── test_greenhouse_unit_ivp_parity.py  # New: 72 h multi-day parity, fine-step gold standard
```

### Structure Rationale

- **All new derivative logic in `greenhouse_unit_ode.py`:** This is the single file that owns the ODE formulation. Keeping all tendency terms here means a physics change requires touching only one file plus its mirror in `greenhouse_unit.py:step`.
- **CO2 setpoint controller in `greenlight_validation.py` input_schedule factory, not in the derivative:** The controller is externally forced (open-loop replay), not a feedback state. Placing it in the schedule closure keeps the derivative pure and prevents closed-loop stiffness.
- **Pack/unpack extensions are atomic with derivative extensions:** The five locations that must change together (state names, pack, unpack, derivative struct, derivative computation) are all in `greenhouse_unit_ode.py`. Atomic commit enforces consistency.

---

## Architectural Patterns

### Pattern 1: Shared Pure Derivative — Both Paths Call the Same Function

**What:** `GreenhouseUnit.step` and `simulate_greenhouse_unit_climate_ivp` both call `_greenhouse_unit_derivative_context`. The explicit path computes `next_state = current_state + dt * derivative`, then applies post-step projections. The IVP path hands the derivative context directly to `solve_ivp`.

**When to use:** Any time a physical tendency term is added or changed. The rule is: change it once in `_greenhouse_unit_derivative_context`, and both paths update automatically. Only the post-step projections (saturation cap, non-negative floor, diagnostics) live exclusively in `GreenhouseUnit.step`.

**Trade-offs:** The explicit path currently does not call `_greenhouse_unit_derivative_context` — it recomputes the tendency inline in `step`. Refactoring `step` to delegate to `_greenhouse_unit_derivative_context` is the structural prerequisite. It makes `step` thinner but requires verifying that post-step projections are not inadvertently moved into the shared function.

**Example (after refactor):**

```python
# greenhouse_unit.py — GreenhouseUnit.step (simplified)
def step(self, state, inputs, *, dt_s, time_s):
    ctx = _greenhouse_unit_derivative_context(self, state, inputs, time_s=time_s)
    d = ctx.climate
    # Euler advance
    raw_vp = state.vapour_pressure_pa + dt_s * d.vapour_pressure_pa_s
    raw_tm = (state.thermal_mass_temperature_k or state.air_temperature_k) + dt_s * d.thermal_mass_temperature_k_s
    # Post-step projections — explicit path only
    vp_sat = saturated_vapour_pressure(...)
    vp_clipped = min(max(0.0, raw_vp), vp_sat)
    sat_clip = max(0.0, raw_vp - vp_sat)
    # ... build next state and record diagnostics on fluxes ...
```

```python
# greenhouse_unit_ode.py — IVP adapter
def _derivative_fn(t, y):
    state = unpack_greenhouse_unit_climate_state(y, template_state=template)
    inputs = input_schedule(t, state)
    ctx = _greenhouse_unit_derivative_context(unit, state, inputs, time_s=t)
    return list(ctx.climate.values)   # no projections — solver sees true gradient
```

---

### Pattern 2: State Vector Extension — Five-Location Atomic Update

**What:** Adding a new ODE state requires updating five locations in `greenhouse_unit_ode.py` simultaneously: (1) `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES`, (2) `GreenhouseUnitClimateDerivatives` fields and `.values` property, (3) `pack_greenhouse_unit_climate_state`, (4) `unpack_greenhouse_unit_climate_state`, (5) `_greenhouse_unit_derivative_context` tendency computation.

**When to use:** For `thermal_mass_temperature_k` (index 7) and `moisture_buffer_vapour_pressure_pa` (index 8). Also applies to any future new climate state.

**Trade-offs:** Doing these in a single commit prevents the intermediate state where the vector length mismatches the unpack function and raises `ValueError` at runtime. The `NotImplementedError` guard (Pattern 3) must be added before the implementation commit, not after.

**Concrete additions:**

| Location | Change |
|----------|--------|
| `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES` | Append `"thermal_mass_temperature_k"`, `"moisture_buffer_vapour_pressure_pa"` |
| `GreenhouseUnitClimateDerivatives` | Add fields `thermal_mass_temperature_k_s: float` and `moisture_buffer_vapour_pressure_pa_s: float`; add to `.values` tuple |
| `pack_greenhouse_unit_climate_state` | Append `state.thermal_mass_temperature_k or state.air_temperature_k` and `state.moisture_buffer_vapour_pressure_pa or state.vapour_pressure_pa` |
| `unpack_greenhouse_unit_climate_state` | Write `values[7]` to `thermal_mass_temperature_k` and `max(0.0, values[8])` to `moisture_buffer_vapour_pressure_pa`; emit clip diagnostic if floor fires |
| `_greenhouse_unit_derivative_context` | Add tendency terms (see Pattern 1 above); compute `thermal_mass_air_heat_w_m2 = p.thermal_mass_air_heat_exchange_w_m2_k * (tm_k - air_k)` and add it to `sensible_w`; compute `moisture_buffer_air_flux = p.moisture_buffer_air_exchange_kg_m2_s_pa * (buf_vp - air_vp)` and add it to `vapour_net_kg_s` |

---

### Pattern 3: NotImplementedError Guard Before Implementation

**What:** Before the thermal-mass and moisture-buffer node ODE extensions are implemented, add a guard at the top of `_greenhouse_unit_derivative_context` that raises `NotImplementedError` when either node is enabled. This converts the current silent physics drop into a loud failure.

**When to use:** Immediately — before any other work. The guard must ship as its own commit so the asymmetry becomes visible.

**Trade-offs:** Existing IVP callers that run with `thermal_mass_node_enabled=True` will break. This is intentional: the break reveals the existing silent contract violation. Remove the guard in the same commit that adds the node derivatives.

```python
# greenhouse_unit_ode.py — _greenhouse_unit_derivative_context, top
if unit.parameters.thermal_mass_node_enabled:
    raise NotImplementedError(
        "thermal_mass_node_enabled=True is not yet supported in the ODE derivative. "
        "Use the fixed-step path or disable the node."
    )
if unit.parameters.moisture_buffer_node_enabled:
    raise NotImplementedError(
        "moisture_buffer_node_enabled=True is not yet supported in the ODE derivative. "
        "Use the fixed-step path or disable the node."
    )
```

---

### Pattern 4: Smooth Excess-Vapour Condensation Sink — No Hard Clip in Derivative

**What:** Replace the post-step saturation hard-clip (`min(vp, svp(T))`) that lives only in `GreenhouseUnit.step` with a continuous excess-vapour sink term added to the `vapour_pressure_pa_s` computation in `_greenhouse_unit_derivative_context`. The sink activates only when `vp > svp(T)` and drains the excess with a short but finite relaxation time.

**When to use:** Required for the IVP derivative. The hard clip is step-size-dependent and cannot be placed inside the derivative without creating a `C0` discontinuity that stalls the adaptive step-size controller.

**Trade-offs:** The relaxation time constant (`tau_sat_s`, recommended 30–120 s) introduces a finite delay before supersaturation is fully removed. This is physically closer to reality than the instantaneous explicit-step cap and produces smoother trajectories. The explicit path keeps its hard cap for deterministic backward compatibility.

```python
# Inside _greenhouse_unit_derivative_context, vapour tendency
vp_sat = saturated_vapour_pressure(kelvin_to_celsius(state.air_temperature_k))
excess_vp = state.vapour_pressure_pa - vp_sat
sat_relaxation_sink_kg_m2_s = max(0.0, excess_vp / tau_sat_s) / p.vapour_capacity_pa_s_kg
# Add -sat_relaxation_sink_kg_m2_s to total_vapour_sink_kg_m2_s
```

`tau_sat_s` should be a parameter on `GreenhouseUnitParameters` with a default of 60.0, so it can be calibrated if needed. During parity testing, verify that the sum of excess vapour removed by this term matches the `vapour_pressure_supersaturation_clipping_pa` sum from the explicit path on the same window.

---

### Pattern 5: CO2 Setpoint Controller in the Input Schedule Closure

**What:** The proportional CO2 setpoint controller currently runs inside the explicit sub-step loop in `simulate_greenlight_open_loop` (L577–582). For the IVP path, move it into the `input_schedule` closure that is passed to `simulate_greenhouse_unit_climate_ivp`. The derivative function is never aware of the controller; it only sees `inputs.co2_injection_mg_m2_s` as a scalar value.

**When to use:** Everywhere the IVP path integrates. This is the only correct placement — placing the controller inside the derivative creates a closed-loop ODE with gain-dependent stiffness and makes the derivative non-pure (it has a state-feedback term).

**Trade-offs:** The controller gain `co2_setpoint_gain_mg_m2_s_per_ppm` must be captured by the schedule closure rather than passed as a parameter to the derivative. This is already the pattern for other forcing terms. The `max(0.0, dose)` clamp inside the schedule is acceptable because it is on an external forcing signal, not a state variable.

```python
# greenlight_validation.py — IVP input_schedule factory
def make_ivp_input_schedule(
    records,
    project,
    co2_setpoint_gain: float,
    setpoint_dose_cap: float | None,
) -> GreenhouseUnitClimateInputSchedule:
    def input_schedule(t: float, state: GreenhouseUnitState) -> GreenhouseUnitInputs:
        record = _interpolate_record(records, t)   # left-continuous convention
        base_inputs = _inputs_from_record(project, record, state)
        if co2_setpoint_gain > 0.0 and record.indoor_co2_ppm is not None:
            error_ppm = record.indoor_co2_ppm - co2_mg_m3_to_ppm(state.co2_mg_m3)
            dose = max(0.0, co2_setpoint_gain * error_ppm)
            if setpoint_dose_cap is not None:
                dose = min(dose, setpoint_dose_cap)
            return replace(base_inputs, co2_injection_mg_m2_s=dose)
        return base_inputs
    return input_schedule
```

Note: `record.indoor_co2_ppm` here is the **measured** setpoint CO2 from the replay dataset, the same value used in the explicit path. The schedule uses left-continuous interpolation (at a record boundary time `t`, return the record whose interval starts at `t`).

---

### Pattern 6: Post-Hoc Flux Reconstruction for IVP Diagnostics

**What:** After `solve_ivp` delivers the state trajectory at `t_eval` points, call `unit.step` (with `dt_s=1e-6` as a probe step) at each reported time to recover the full `GreenhouseUnitFluxes` object. This provides the `vapour_pressure_clipping_pa`, `vapour_pressure_supersaturation_clipping_pa`, `co2_clipping_mg_m3` fields that the project-run summary JSON and timeseries CSV require. The two new buffer states add corresponding columns.

**When to use:** In `runs.py` and wherever IVP results are serialised. This pattern already exists for the current IVP output; it must be extended to include the two new buffer states and their clipping fields.

**Trade-offs:** Post-hoc reconstruction catches only clipping at reported time points, not during the adaptive solver's internal evaluation steps. In-solver clips are inherently unobservable without a callback. The conservative approach: emit explicit zero counts from the ODE unpack instrumentation (clamps in `unpack_greenhouse_unit_climate_state` increment a closure-captured accumulator), and report both the reconstruction-based diagnostic and the unpack-based count. If both are zero, reliability claims are clean.

---

## Data Flow

### Fixed-Step Path (Current and Preserved)

```
simulate_greenlight_open_loop(...)
    │  per 300 s record
    ▼
_inputs_from_record(project, record, state)
    │  + CO2 setpoint dose (L577–582)
    ▼
GreenhouseUnit.step(state, inputs, dt_s=sub_dt_s, time_s=...)
    │
    ├─ [calls or mirrors _greenhouse_unit_derivative_context]
    │    flows: ventilation, canopy, surface condensation
    │    + thermal_mass_air_heat_w_m2 → sensible_w
    │    + moisture_buffer_air_flux → vapour_net_kg_s
    │
    ├─ Euler advance: next_x = x + dt * dx_dt
    ├─ Post-step projections:
    │    vapour_pressure = min(max(0, vp), svp(T))   ← hard clip
    │    co2 = max(0, co2)
    ├─ Clipping diagnostics → GreenhouseUnitFluxes
    └─ Returns GreenhouseUnitStep(state, fluxes, air)
```

### IVP Path (After Milestone)

```
simulate_greenlight_open_loop(..., ivp_options=ScipyIVPOptions(...))
    │  per 300 s record
    ▼
make_ivp_input_schedule(records, project, co2_setpoint_gain, ...)
    │  returns input_schedule(t, state) closure
    ▼
simulate_greenhouse_unit_climate_ivp(unit, state, input_schedule, ...)
    │
    ├─ pack_greenhouse_unit_climate_state → y0 (9-element vector)
    ├─ simulate_ivp(derivative_fn, t_span, y0, options)
    │    │  per solver evaluation
    │    ▼
    │   input_schedule(t, state):
    │       interpolate_record(t)   ← left-continuous
    │       compute CO2 dose from state.co2_mg_m3
    │       return GreenhouseUnitInputs
    │    │
    │    ▼
    │   _greenhouse_unit_derivative_context(unit, state, inputs, t)
    │       flows: ventilation, canopy, surface condensation
    │       + thermal_mass_air_heat_w_m2 → sensible_w
    │       + moisture_buffer_air_flux → vapour_net_kg_s
    │       + smooth sat-relaxation sink → vapour_net
    │       returns GreenhouseUnitClimateDerivatives (9 values)
    │    │
    │    └─ no projections — solver sees true gradient
    │
    ├─ unpack_greenhouse_unit_climate_state (at t_eval points)
    │    max(0.0, ...) floor on vp, co2, local_co2, moisture_buffer_vp
    │    increment clip accumulator if floor fires
    │
    ├─ Post-hoc flux reconstruction (runs.py / validation)
    │    unit.step at each t_eval → GreenhouseUnitFluxes
    │    → timeseries CSV + numerical_diagnostics JSON
    │
    └─ Returns GreenhouseUnitClimateIVPResult(ivp_result, states)
```

### Key Data Flow Invariant

The `_greenhouse_unit_derivative_context` function is the single code path where tendency terms are computed. Both paths must call it. Any physics change that touches a tendency must change this function — never the explicit `step` alone.

---

## Component Boundaries

| Boundary | What Crosses It | Rule |
|----------|----------------|------|
| `_greenhouse_unit_derivative_context` → callers | `_GreenhouseUnitDerivativeContext` (frozen dataclass) containing `GreenhouseUnitClimateDerivatives` | No projections (clips, saturation) cross outward. The derivative is a pure function of `(unit, state, inputs, time_s)`. |
| `GreenhouseUnit.step` → outside | `GreenhouseUnitStep(state, fluxes, air)` | Post-step projections are private to `step`. Clipping magnitudes surface on `GreenhouseUnitFluxes`, never buried. |
| `input_schedule` → derivative | `GreenhouseUnitInputs` | The schedule is the only permitted point where external signals (weather, CO2 controller, actuator positions) enter the ODE. No external state is read inside `_greenhouse_unit_derivative_context`. |
| `simulate_ivp` → `greenhouse_unit_ode.py` adapter | flat `ndarray` | SciPy speaks only floats. Pack/unpack are the exclusive translation boundary. Length validation (must equal `len(GREENHOUSE_UNIT_CLIMATE_STATE_NAMES)`) happens in `unpack`; mismatch raises `ValueError`. |
| `greenlight_validation.py` → `greenhouse_unit_ode.py` | `ivp_options: ScipyIVPOptions \| None` + schedule factory | Replay and project-run share the same IVP adapter; only the schedule factory differs. |
| `runs.py` → `greenhouse_unit_ode.py` | `GreenhouseUnitClimateIVPResult` | `runs.py` iterates `.states` for CSV columns; it must know about the two new buffer fields to include them in output. This is the only place outside `systems/` that knows the state vector shape. |
| `systems/` → `projects/` or `analysis/` | Nothing | The layering constraint (codebase ARCHITECTURE.md) prohibits `systems/` from importing `projects/` or `analysis/`. The schedule and ivp_options travel downward only. |

---

## Build Order with Dependencies

The work items below are ordered so each depends only on items above it. Items at the same step can be done in parallel.

### Step 0 — Per-State `atol` Vector (Prerequisite for all IVP work)

**What:** Extend `ScipyIVPOptions` in `simulators/scipy.py` to accept `atol: float | NDArray[np.float64]` and pass it through to `solve_ivp`. This is a pure API extension with no physics.

**Why first:** Every subsequent IVP test and calibration run needs per-state atol to avoid wasting solver effort on the 290 K temperature state. The per-state values from `STACK.md` apply once the 9-state vector is in place (Step 2), but the API must exist first.

**Done when:** `ScipyIVPOptions(atol=np.array([...]))` reaches `solve_ivp` unchanged; existing scalar-atol callers are unaffected.

**No dependencies.**

---

### Step 1 — NotImplementedError Guards

**What:** Add guards at the top of `_greenhouse_unit_derivative_context` for `thermal_mass_node_enabled` and `moisture_buffer_node_enabled`. Add a guard test to `test_greenhouse_unit_ode.py`.

**Why:** Makes the current silent physics drop loud. Surfaces the asymmetry before any physics work begins.

**Done when:** `pytest tests/test_greenhouse_unit_ode.py` includes a test asserting `NotImplementedError` is raised when either node is enabled and the IVP derivative is called.

**Depends on:** Nothing (can run in parallel with Step 0).

---

### Step 2 — 9-State Vector Extension (Atomic Commit)

**What:** In `greenhouse_unit_ode.py`, atomically update all five locations: `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES` (append 2 names), `GreenhouseUnitClimateDerivatives` (add 2 fields + extend `.values`), `pack_greenhouse_unit_climate_state` (append 2 values), `unpack_greenhouse_unit_climate_state` (read indices 7–8, apply `max(0.0, ...)` to moisture-buffer VP, emit clip count), `_greenhouse_unit_derivative_context` (add thermal-mass and moisture-buffer tendency terms, remove `NotImplementedError` guards). Also update `atol_vector` in `ScipyIVPOptions` usage to match the new 9-element length.

**Tendency terms to add:**

For `thermal_mass_temperature_k_s`:
```
tm_k = state.thermal_mass_temperature_k or state.air_temperature_k
thermal_mass_air_heat_w_m2 = p.thermal_mass_air_heat_exchange_w_m2_k * (tm_k - air_k)
net_w_m2 = -thermal_mass_air_heat_w_m2 + p.thermal_mass_solar_absorption_fraction * solar.floor_global_w_m2
thermal_mass_k_s = net_w_m2 / p.thermal_mass_heat_capacity_j_m2_k
```

Also add `+thermal_mass_air_heat_w_m2` to `sensible_w` (the air temperature tendency) — this is the term currently in `greenhouse_unit.py:L395` that the ODE derivative is missing.

For `moisture_buffer_vapour_pressure_pa_s`:
```
buf_vp = state.moisture_buffer_vapour_pressure_pa or state.vapour_pressure_pa
moisture_buffer_air_flux_kg_m2_s = p.moisture_buffer_air_exchange_kg_m2_s_pa * (buf_vp - air_vp)
moisture_buffer_pa_s = -moisture_buffer_air_flux_kg_m2_s / p.moisture_buffer_capacity_kg_m2_pa
```

Also add `+moisture_buffer_air_flux_kg_m2_s` to the vapour net flux — this is the term currently in `greenhouse_unit.py:L452–453` that is absent from the ODE.

Also add the smooth saturation-relaxation sink term to `total_vapour_sink_kg_m2_s`:
```
vp_sat = saturated_vapour_pressure(kelvin_to_celsius(state.air_temperature_k))
sat_relaxation_kg_m2_s = max(0.0, (state.vapour_pressure_pa - vp_sat) / p.sat_relaxation_time_s) / p.vapour_capacity_pa_s_kg
```
where `p.sat_relaxation_time_s` defaults to 60.0.

**Done when:** `pytest tests/` is green; `NotImplementedError` tests are removed; a new passing test verifies `thermal_mass_temperature_k_s` is non-zero when `thermal_mass_node_enabled=True`.

**Depends on:** Step 0 (atol API), Step 1 (guards in place so the "after" commit is clean).

---

### Step 3 — Smooth Saturation Sink Audit

**What:** Run `examples/diagnose_project_clipping_stress.py` on the 9-state IVP derivative to verify that the saturation-relaxation sink removes supersaturation on the same high-humidity windows where the explicit path fires the hard cap. Compare the total excess-vapour removed (integral of the relaxation sink over the window) against `vapour_pressure_supersaturation_clipping_pa` from the explicit path.

**Done when:** The two totals agree within 5% on the calibrated stress windows, and the IVP path shows zero RH > 100% segments.

**Depends on:** Step 2.

---

### Step 4 — Parity Harness (24 h + 72 h)

**What:** Write `tests/test_greenhouse_unit_ivp_parity.py` with two sub-tests:

1. **24 h smooth window:** Fine-step explicit (dt_s=1 s via `integration_substeps=300`) vs Radau IVP (`rtol=1e-8, atol=1e-10`). All 9 states. Tolerances from `FEATURES.md`: air_T ≤ 0.05 K, vapour_pressure ≤ 5 Pa, CO2 ≤ 5 mg/m3, thermal_mass_T ≤ 0.1 K, moisture_buffer_vp ≤ 5 Pa. Clip counts must be zero on both paths.

2. **72 h multi-day window:** Same comparison, tolerances relaxed 3× (PITFALLS.md Pitfall 10: 72 h RMSE ≤ 3× the 24 h RMSE). Verifies no systematic derivative drift (a 0.001 K/s bias accumulates 0.36 K/h = 26 K/72 h — would fail the 0.15 K tolerance immediately).

Both sub-tests must have `thermal_mass_node_enabled=True` and `moisture_buffer_node_enabled=True`.

**Done when:** Both sub-tests pass and are in the test suite. This is the correctness gate for Step 5 onward.

**Depends on:** Step 2 (9-state derivative), Step 3 (saturation sink verified).

---

### Step 5 — Wire IVP into GreenLight Replay

**What:** In `analysis/greenlight_validation.py`:

1. Add `ivp_options: ScipyIVPOptions | None = None` to `simulate_greenlight_open_loop`.
2. Write `make_ivp_input_schedule(records, project, co2_setpoint_gain, setpoint_dose_cap)` using left-continuous record interpolation and the CO2 setpoint controller closure (Pattern 5 above).
3. When `ivp_options` is set, replace the inner sub-step loop with a call to `simulate_greenhouse_unit_climate_ivp(unit, state, input_schedule, t_span=(record.time_s, next_record.time_s), options=ivp_options)`.
4. Extend `_sample_from_state` to read `thermal_mass_temperature_k` and `moisture_buffer_vapour_pressure_pa` from the IVP result states.

**Done when:** `simulate_greenlight_open_loop(..., ivp_options=ScipyIVPOptions(method="Radau", ...))` runs on both HPS and LED Bleiswijk datasets without error and produces metrics in the same format as the fixed-step path.

**Depends on:** Step 4 (parity test must pass before wiring — per PROJECT.md constraint).

---

### Step 6 — Wire IVP into Project-Run Path and Extend Diagnostics

**What:** In `projects/runs.py`:

1. The IVP project path already calls `simulate_greenhouse_unit_climate_ivp`. It must now handle the 9-element state vector (previously 7). Extend timeseries CSV columns to include `thermal_mass_temperature_k` and `moisture_buffer_vapour_pressure_pa`.
2. Extend post-hoc flux reconstruction to include the new buffer states.
3. Extend `numerical_diagnostics` JSON block to include `moisture_buffer_clipping_pa` (explicit zero if no clipping occurred — never an absent key).
4. Confirm `vapour_pressure_clipping_pa`, `vapour_pressure_supersaturation_clipping_pa`, `co2_clipping_mg_m3` are present with explicit values on the IVP result path.

**Done when:** `greenflux project-run --solver ivp` on `greenlight_hps_bleiswijk` completes, writes CSV with new columns, and the summary JSON `numerical_diagnostics` block has all required keys with explicit values.

**Depends on:** Step 5 (replay wired first; project-run shares the same derivative, so Step 5 validates the physics).

---

### Step 7 — Recalibration Through IVP Path

**What:** Pass `ivp_options=ScipyIVPOptions(method="RK45", ...)` into the `calibrate_greenlight_multi_period` / `_evaluate_parameters` call. The multi-period Optuna infrastructure already exists; only the routing changes. Use the existing 12-period staged calibration structure, fix structural parameters first, then thermal/vapour.

**Before starting:** Run the 72 h parity test (Step 4) and the IVP replay (Step 5) on the current calibrated parameters. Verify that the IVP with existing parameters produces metrics within 115% of the explicit-path OOS RMSE. If not, the derivative has a systematic bias that must be fixed before calibration.

**Done when:** Multi-period IVP calibration converges; IVP OOS RMSE is reported separately from fixed-step OOS RMSE; fixed-step OOS does not degrade by more than 15% with the new parameter set.

**Depends on:** Step 5 (IVP replay path functional), Step 4 (parity confirmed — recalibration must not start on an unverified derivative).

---

### Step 8 — Accuracy Gain Measurement and Default Promotion

**What:**
1. Run the 14-window audit comparing IVP (IVP-calibrated params) vs fixed-step (coarse 300 s) on venting-needle and condensation-ringing windows. Record vapour clip counts and increment RMSE improvement.
2. Update `ScipyIVPOptions` default note in `simulators/scipy.py` and the CLI `--ivp-method` help string to recommend `Radau` when thermal-mass + moisture-buffer nodes are active.
3. Change the `--solver` default in `runs.py` from `"fixed"` to `"ivp"` (or add a separate `--solver ivp-full` alias if backward compatibility requires a staged rollout).
4. Update `docs/numerical_solvers.md` with the final benchmark.

**Done when:** `pytest tests/` is green; the IVP path is the documented default; the accuracy gain is quantified.

**Depends on:** Step 7 (recalibration complete).

---

## Anti-Patterns

### Anti-Pattern 1: Hard `min(vp, svp(T))` Clip Inside the Derivative

**What people do:** Port the post-step saturation cap directly into `_greenhouse_unit_derivative_context` to match the explicit path.

**Why it's wrong:** Creates a `C0` discontinuity at the saturation boundary. The adaptive step-size controller misestimates the local truncation error near the boundary and either chatters (many tiny steps) or misses the boundary entirely (one large step that lands far above saturation). RK45 step count spikes near maximum-transpiration + low-ventilation windows.

**Do this instead:** Use the smooth saturation-relaxation sink (Pattern 4). Keep the hard cap exclusively in `GreenhouseUnit.step` for the fixed-step path.

---

### Anti-Pattern 2: CO2 Setpoint Controller Inside the Derivative Function

**What people do:** Add `dose = gain * (setpoint - state.co2_mg_m3)` directly into the `co2_mg_m3_s` tendency computation in `_greenhouse_unit_derivative_context`.

**Why it's wrong:** Creates a first-order closed-loop ODE: `dco2/dt = gain * (setpoint - co2) / capacity - losses`. If the gain is large, the closed-loop time constant is short, adding stiffness. If the setpoint is piecewise-constant, the derivative has a discontinuity at each record boundary, causing solver step-count spikes or `status=-1` failures. The derivative is no longer a pure function of physics; it depends on the specific control architecture of the replay.

**Do this instead:** Compute the dose in the `input_schedule` closure (Pattern 5). The derivative sees `inputs.co2_injection_mg_m2_s` as a given constant for the current solver evaluation — no feedback term.

---

### Anti-Pattern 3: Silent `max(0.0, ...)` Without Diagnostic Emission

**What people do:** Keep the existing `max(0.0, values[1])` in `unpack_greenhouse_unit_climate_state` without adding any diagnostic counter. This is the current behavior.

**Why it's wrong:** Violates the repo conservation policy ("State clamping must not remain silent in reliability claims" — `docs/numerical_solvers.md`). Any clip during adaptive stepping is invisible in the project result JSON. IVP reliability claims based on zero-clip counts are meaningless if clips are not counted.

**Do this instead:** Add a mutable clip accumulator captured by the derivative closure. Increment it each time `unpack_*` fires a floor. Expose the total on `GreenhouseUnitClimateIVPResult`. Report it in the `numerical_diagnostics` JSON block as an explicit count (zero is valid; absent is not).

---

### Anti-Pattern 4: Parity Test Against 300 s Explicit as Gold Standard

**What people do:** Write the parity test comparing IVP vs `GreenhouseUnit.step` at `dt_s=300` (or with `integration_substeps=1`).

**Why it's wrong:** The 300 s explicit Euler already has large truncation error (the venting needles and condensation ringing the milestone aims to eliminate are explicitly caused by the 300 s step). Comparing IVP against a 300 s reference that is itself wrong tests "do both paths make the same mistake?" not "is the derivative correct?". A parity test that passes against this reference can hide IVP derivative errors of up to 0.2 C.

**Do this instead:** Use `integration_substeps=300` (dt_s=1 s) as the fine-step gold standard. The fine-step explicit has negligible truncation error on smooth windows and eliminates the artifacts, making it a credible reference for the ODE derivative.

---

### Anti-Pattern 5: Parallel Physics in Two Files

**What people do:** Update `greenhouse_unit.py:step` with a new tendency term (e.g. a new heat source) without updating `_greenhouse_unit_derivative_context` in `greenhouse_unit_ode.py` (or vice versa).

**Why it's wrong:** The two paths silently diverge. The explicit path and the IVP path compute different physical systems. Calibration through one path produces parameters that absorb the discrepancy, making the parameters solver-path-dependent. The codebase ARCHITECTURE.md explicitly lists this as an anti-pattern: "Update both the `step` assembly and `_greenhouse_unit_derivative_context` together."

**Do this instead:** Once the shared-derivative refactor is complete (Step 2), `GreenhouseUnit.step` calls `_greenhouse_unit_derivative_context` directly. A tendency change then requires editing only one function. Until the refactor, enforce the "both files updated in one commit" rule via a PR checklist item.

---

## Integration Points

### Internal Boundaries After This Milestone

| Boundary | Communication | Key Rule |
|----------|---------------|----------|
| `greenhouse_unit.py` ↔ `greenhouse_unit_ode.py` | `greenhouse_unit.py:step` calls `_greenhouse_unit_derivative_context` from `greenhouse_unit_ode.py` (or mirrors it exactly) | Single source of truth: tendency terms live in `_greenhouse_unit_derivative_context` only |
| `greenhouse_unit_ode.py` ↔ `simulators/scipy.py` | `simulate_ivp(derivative_fn, t_span, y0, options)` where `derivative_fn` is a closure over `_greenhouse_unit_derivative_context` | `simulate_ivp` is solver-agnostic; it must not know about greenhouse physics |
| `greenhouse_unit_ode.py` ↔ `analysis/greenlight_validation.py` | `simulate_greenhouse_unit_climate_ivp(unit, state, input_schedule, ...)` | The schedule factory (CO2 controller, left-continuous interpolation) lives in `greenlight_validation.py`; the derivative is agnostic |
| `greenhouse_unit_ode.py` ↔ `projects/runs.py` | `GreenhouseUnitClimateIVPResult.states` with 9-element unpack | `runs.py` reads the two new buffer state fields for CSV/JSON output; it is the only non-`systems/` caller that knows the state vector shape |
| `simulators/scipy.py` ↔ callers | `ScipyIVPOptions` (extended with array `atol`) + `ScipyIVPResult` | `simulate_ivp` is a pure adapter with no greenhouse-domain knowledge |

---

## Scaling Considerations

This is a single-process, single-threaded physics simulator. "Scaling" here means calibration throughput (Optuna trials per hour) and long-horizon accuracy.

| Concern | Current | After Milestone |
|---------|---------|-----------------|
| Fixed-step throughput (300 s, 24 h window) | ~0.2 s per trial | Unchanged — explicit path is untouched |
| IVP throughput (RK45, 24 h, no stiff nodes) | ~0.8 s per trial (existing) | Slightly higher due to two extra derivative evaluations per call (9 vs 7 states) |
| IVP throughput (Radau, 24 h, all nodes) | Not yet benchmarked | Expected ~5–15 s per trial; Optuna trials must be reduced to compensate |
| Multi-day parity test runtime | Not in suite | ~5 s per 72 h run at `rtol=1e-8`; acceptable for CI |
| Optuna recalibration (IVP path) | Not yet benchmarked | 50 trials × ~10 s/trial × 12 periods = ~100 min; within overnight budget |

---

## Sources

- `src/greenflux/systems/greenhouse_unit_ode.py` (738 lines) — full ODE derivative structure, pack/unpack, `_greenhouse_unit_derivative_context` (L354–576), `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES` (L28–36), `_surface_condensation_kg_m2_s` kink (L184)
- `src/greenflux/systems/greenhouse_unit.py` — `GreenhouseUnit.step` (L266), thermal-mass coupling (L360–379), moisture-buffer coupling (L445–474), saturation cap (L481–486), air temperature tendency (L397–400)
- `src/greenflux/analysis/greenlight_validation.py` — CO2 setpoint controller location (L577–582), sub-step loop structure (L556–583)
- `src/greenflux/simulators/scipy.py` — `ScipyIVPOptions`, `simulate_ivp` adapter
- `src/greenflux/projects/runs.py` — IVP result serialisation, `numerical_diagnostics` block
- `.planning/codebase/ARCHITECTURE.md` — layering constraints, anti-pattern list, component responsibilities
- `.planning/research/STACK.md` — Radau recommendation, per-state atol, parity test tolerances, CO2 controller placement rationale
- `.planning/research/FEATURES.md` — 9-state names, parity tolerances per state, CO2 setpoint controller continuous form
- `.planning/research/PITFALLS.md` — Pitfall 1–10 prevention strategies; build-order gate rules (parity before calibration, NotImplementedError before implementation)

---

*Architecture research for: GreenFlux IVP solver parity — shared derivative refactor*
*Researched: 2026-06-15*
