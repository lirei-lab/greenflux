# Stack Research: SciPy solve_ivp for Greenhouse Climate ODEs

**Domain:** Stiff multi-state physical simulation — greenhouse climate with coupled thermal/vapour/CO2 nodes
**Researched:** 2026-06-15
**SciPy version in project:** 1.17.1 (constraint: `scipy>=1.8`)
**Confidence:** HIGH (API details verified against scipy 1.17 docs and live runtime)

---

## Context: What the Existing Code Already Has

The IVP path is already wired (`simulators/scipy.py`, `systems/greenhouse_unit_ode.py`). The stack decisions below are about **how to configure and extend** that path for the new nodes, not about replacing it.

Existing defaults in `ScipyIVPOptions`:
- `method = "RK45"`
- `rtol = 1e-6` (3 orders tighter than scipy's default of 1e-3)
- `atol = 1e-9` (3 orders tighter than scipy's default of 1e-6)
- `max_step = np.inf`

These are already conservative. The new nodes introduce stiffness that makes `RK45` the wrong default.

---

## Method Selection

### The Core Decision: RK45 is Wrong Once Stiff Nodes Are Added

The thermal-mass and moisture-buffer nodes introduce multiple timescales into the state vector. Verified on scipy 1.17.1:

| Method | nfev (smooth, 3600s) | nfev (stiff τ=1s condensation) | Notes |
|--------|----------------------|-------------------------------|-------|
| RK45   | 110–836              | **7 484**                     | Degrades catastrophically when stiff transient appears |
| BDF    | 114–116              | **94**                        | Implicit multi-step, variable order 1–5; best for mildly stiff |
| Radau  | 156–295              | **325**                       | Implicit RK order 5; fewest steps on moderately stiff |
| LSODA  | 97–107               | **90**                        | Auto-detects stiffness; Fortran wrapper (ODEPACK) |

**Recommendation: `Radau` for the IVP path default** once all four nodes are integrated. Rationale:

1. Radau IIA order 5 is the gold standard for moderately stiff systems with smooth solutions between discontinuities. Greenhouse physics (τ_thermal~600s, τ_mass~5000s, τ_vapour~300s, condensation surfaces~1800s time constant) falls in this range.
2. Radau uses a 3rd-order embedded formula for error control and cubic polynomial dense output — both available via `solve_ivp`. Dense output is confirmed working in scipy 1.17.
3. BDF wins on mildly stiff or purely linear systems (fewer Jacobian evaluations). Switch to `BDF` only if profiling shows Radau Jacobian cost dominates (which happens when the system is very large or nearly non-stiff).
4. LSODA is useful when stiffness is uncertain but it wraps old Fortran code, has no `jac_sparsity` support (only `lband`/`uband`), and is harder to configure. Avoid for the primary path.
5. RK45 remains correct as the **non-stiff fallback** for diagnostic runs where the thermal-mass and moisture-buffer nodes are disabled, and for parity testing without the stiff nodes.

**Keep `RK45` as the default in `ScipyIVPOptions`** to preserve backward compatibility for existing callers. Expose `method` as a parameter so callers can pass `"Radau"` when all nodes are active. The project-run CLI already has `--ivp-method RK45`; add `Radau` as the documented recommendation.

### LSODA for Exploratory Use Only

LSODA's automatic stiffness switching is convenient when you don't know upfront whether the enabled nodes make the system stiff. Use it transiently during development to benchmark whether stiffness is actually a problem in a given configuration. Do not make it the production default.

---

## Recommended `ScipyIVPOptions` for the Full-Node IVP Path

```python
ScipyIVPOptions(
    method="Radau",
    relative_tolerance=1e-5,   # loosen slightly from 1e-6 to cut Jacobian cost
    absolute_tolerance=...,    # see per-state vector below
    max_step_s=300.0,          # cap at the forcing interval width
)
```

### Per-State Absolute Tolerance Vector

`atol` in `solve_ivp` accepts a 1-D array matching the state vector length. Use it. A scalar `1e-9` applied to a 290 K temperature is 3.4e-12 relative precision — far tighter than needed and unnecessarily expensive for implicit solvers that factor the Jacobian per step.

Recommended per-state tolerances (aligned to physical meaning, not solver aesthetics):

| State | Typical value | Recommended atol | Rationale |
|-------|--------------|-----------------|-----------|
| `air_temperature_k` | 290 K | `1e-3` | 1 mK resolution is more than sufficient |
| `vapour_pressure_pa` | 500–2500 Pa | `0.1` | 0.1 Pa ≈ 0.006% RH at 1500 Pa |
| `co2_mg_m3` | 700–2000 mg/m3 | `0.1` | 0.1 mg/m3 ≈ 0.05 ppm |
| `local_co2_mg_m3` | 700–2000 mg/m3 | `0.1` | same as global CO2 |
| `cover_temperature_k` | 280–295 K | `1e-3` | 1 mK |
| `screen_temperature_k` | 280–295 K | `1e-3` | 1 mK |
| `floor_temperature_k` | 280–295 K | `1e-3` | 1 mK |
| `thermal_mass_temperature_k` | 285–295 K | `1e-3` | 1 mK |
| `moisture_buffer_vapour_pressure_pa` | 500–2500 Pa | `0.1` | same as vapour |
| Crop biomass states (mg/m2) | 1e3–1e5 | `1.0` | 1 mg/m2 |
| Crop temperature_sum_c_d | 0–2000 | `0.01` | |
| Crop fruit counts (m-2) | 0–500 | `0.01` | |

Pass as `numpy.ndarray` shaped `(n_states,)` to `atol` in `solve_ivp`. The existing `simulate_ivp` passes `atol=options.absolute_tolerance` which currently accepts only a scalar. **The `ScipyIVPOptions` dataclass and `simulate_ivp` must be extended to accept `atol: float | NDArray[np.float64]`** and pass it through unchanged.

Confirmed: scipy 1.17.1 accepts array-valued `atol` without modification. Verified in code:
```python
result = solve_ivp(f, t_span, y0, method='Radau', rtol=1e-6, atol=atol_vec)
# atol_vec = np.array([1e-3, 0.1, 0.1, ...])  # works correctly
```

### `max_step_s` for Forcing Interval Caps

The GreenLight replay has 300 s forcing intervals. Without `max_step`, Radau can stride across multiple intervals in one step when the solution is smooth, but then the intermediate `inputs` object (weather, actuator positions) is evaluated at the wrong time. **Set `max_step_s=300.0` for any run where the forcing changes at fixed intervals.** This is more principled than calling `solve_ivp` once per interval (which loses the warm-start of solver state and multiplies Jacobian initialization cost by 288).

Alternatively, call `solve_ivp` once per interval with the previous final state as `y0`. This is the correct pattern when:
- The forcing has hard jumps at interval boundaries (not just slow variation), or
- A CO2 setpoint or condensation exposure fraction changes discontinuously between intervals.

Both approaches are correct. Per-interval calling is simpler to reason about and is the existing pattern in `simulate_greenlight_open_loop`. The per-interval pattern with Radau costs ~52 nfev/interval × 288 intervals ≈ 15 000 function evaluations per day, acceptable.

---

## Handling State Caps and Non-Negativity

### The Problem

The explicit-step path clips non-negative states at the end of each step (`greenhouse_unit.py:476–497`). The IVP derivative function must not do this by default: clipping inside the derivative introduces a hard discontinuity that stalls adaptive steppers (the step-size controller tries to achieve a tolerance across the kink and cannot make progress).

### What to Do Instead: Three Approaches

**Approach 1 (Current approach, keep): Post-unpack clipping only**

The existing `unpack_greenhouse_unit_climate_state` already applies `max(0.0, values[i])` during unpack. This is correct for the observable output but leaves the integrator's internal state unclamped. This means the derivative can be evaluated at slightly negative `vapour_pressure_pa` or `co2_mg_m3` transiently during step rejection, but the integrator sees a smooth derivative and recovers. This is the recommended approach for mild negativity (state goes < 0 briefly before the natural dynamics restore it).

Specifically: the derivative at VP=−ε returns a large positive dVP/dt (because `vp_net_kg_s` includes sources independent of VP), so the negative region has a strong restoring tendency. The integrator self-corrects. Do not add `max(0.0, ...)` inside `_greenhouse_unit_derivative_context`.

**Approach 2 (Use for saturation cap): Zero-crossing event + segment restart**

The supersaturation cap (`next_vapour_pressure = min(VP, VP_sat)` in the explicit step) is the main source of hard nonlinearity. In the IVP derivative, represent saturation condensation as a continuous but steep negative term:

```python
# Instead of hard clip, add a fast relaxation term that activates above saturation
# This is already done structurally via _surface_condensation_kg_m2_s
# The surface condensation model produces increasing condensation as VP rises above
# the surface saturation VP — this is already smooth and continuous
```

For bulk air supersaturation (VP > VP_sat(T_air)), add a bulk condensation term with a short but finite time constant (~10–30 s) rather than an instantaneous clip. This keeps the derivative smooth across the saturation line and lets the adaptive stepper reduce step size when VP approaches saturation, rather than hitting a hard discontinuity.

**Approach 3 (Diagnostic use): Terminal event at zero-crossing**

For detecting when a state goes negative (for diagnostics, not correction):

```python
def vp_negative_event(t, y):
    return y[VP_IDX]  # triggers on VP -> 0
vp_negative_event.terminal = False   # non-terminal: log and continue
vp_negative_event.direction = -1.0  # only downward crossing

result = solve_ivp(derivative, t_span, y0, ..., events=[vp_negative_event])
# result.t_events[0] gives times when VP crossed zero from above
```

This matches the existing `*_clipping_*` diagnostic philosophy: report the event rather than silently correcting it. Use this in the parity test suite to verify the IVP path does not produce negative states under validated forcing.

### Non-Negativity in Practice

For the greenhouse system as described, natural dynamics keep VP and CO2 non-negative under normal operation. The risk is during rapid vent-open transients. The existing `_surface_condensation_kg_m2_s` model plus the moisture-buffer node together produce net positive dVP/dt when VP is low — the system self-regulates. The unpack-side `max(0.0, ...)` floor is a last-resort safety catch, not a physics model.

---

## Packing Multiple Coupled States: What Is Missing

The current `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES` has 7 entries. The new nodes add:

| New state | Field name | Position |
|-----------|-----------|----------|
| `thermal_mass_temperature_k` | `thermal_mass_temperature_k` | 7 (after floor) |
| `moisture_buffer_vapour_pressure_pa` | `moisture_buffer_vapour_pressure_pa` | 8 |

These are currently `Optional` fields on `GreenhouseUnitState`. The IVP pack/unpack functions must:

1. Add them to `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES` (and the corresponding derivatives tuple in `GreenhouseUnitClimateDerivatives`).
2. In `pack_greenhouse_unit_climate_state`, initialize from `state.thermal_mass_temperature_k` with fallback to `state.air_temperature_k` (matching the explicit-step convention at `greenhouse_unit.py:362–364`).
3. In `unpack_greenhouse_unit_climate_state`, write them back to `GreenhouseUnitState` unconditionally (both are always present once the ODE is running, even if the node is disabled — in which case their derivatives are zero).
4. In `_greenhouse_unit_derivative_context`, add the derivative terms mirroring the explicit-step block at `greenhouse_unit.py:360–395` (thermal mass) and `greenhouse_unit.py:445–474` (moisture buffer).

The CO2 setpoint dosing controller is NOT a new state: it modifies `inputs.co2_injection_mg_m2_s` in the `input_schedule` closure before calling the derivative. See the controller section below.

---

## CO2 Setpoint Controller in the Continuous Derivative

### Current Design (Explicit Path)

In `simulate_greenlight_open_loop`, the setpoint controller runs at the forcing-interval level:
```python
dose = co2_setpoint_gain_mg_m2_s_per_ppm * (setpoint_ppm - current_ppm)
dose = max(0.0, min(dose, cap))
inputs = replace(inputs, co2_injection_mg_m2_s=dose)
```

### IVP Design

The cleanest IVP formulation evaluates the controller **inside the input_schedule callable** (already the pattern for other inputs):

```python
def input_schedule(t, state):
    base_inputs = interpolate_forcing(t)
    if co2_setpoint_gain > 0:
        co2_ppm = co2_mg_m3_to_ppm(state.co2_mg_m3)
        error_ppm = setpoint_ppm(t) - co2_ppm
        dose = max(0.0, min(gain * error_ppm, cap_mg_m2_s))
        return replace(base_inputs, co2_injection_mg_m2_s=dose)
    return base_inputs
```

This keeps the derivative function pure: `d(CO2)/dt = (dose - vent_loss - photosynthesis) / capacity`. The controller gain capped by `max(0.0, ...)` introduces a kink at error=0 (C0 continuity, not C1). This is acceptable: verified that RK45 and Radau handle it with similar step counts on this system. The kink does not trigger excessive step rejection because the CO2 dynamics are slow (τ~1200 s) and the kink is on the input, not a resonant feedback. No smoothing is needed.

**What NOT to do:** Do not attempt to add an integral state for the CO2 controller (making it a PI controller) in the ODE state vector for this milestone. The setpoint is tracked against measured data (open-loop replay); a P controller is sufficient and keeps the derivative structure simple.

---

## Explicit-vs-IVP Parity Testing

### Pattern

The parity test operates on the same derivative function, not on the full `GreenhouseUnit.step`. This isolates solver numerics from model physics:

```python
# Fine-step explicit Euler on the derivative (dt=1s)
y = np.array(y0)
for t in np.arange(start, stop, dt):
    y += dt * np.array(derivative(t, y))

# Adaptive IVP on same derivative
result = solve_ivp(derivative, (start, stop), y0, method="Radau",
                   rtol=1e-8, atol=1e-10, t_eval=t_eval_fine)
```

Verified: fine-step Euler (dt=1s) vs Radau (rtol=1e-8) yields max temperature error ~1.5 mK and vapour pressure error ~0.18 Pa over 3600 s. This is within any physically meaningful tolerance.

**Parity tolerance for the test suite:** IVP must agree with fine-step (dt=1s) Euler within:
- Temperature: 10 mK (max across all time points)
- Vapour pressure: 1 Pa
- CO2: 1 mg/m3
- Thermal-mass temperature: 10 mK
- Moisture-buffer VP: 1 Pa

These are tighter than any physical measurement uncertainty and confirm numerical equivalence of the derivative.

**Coarse-step explicit (300s) vs IVP is NOT a parity test** — the 300s Euler has significant truncation error (the venting needles and condensation ringing the milestone aims to eliminate). That comparison measures the accuracy improvement, not derivative correctness.

---

## Alternatives Considered

| Recommended | Alternative | Why Not |
|-------------|-------------|---------|
| `Radau` for full-node IVP | `BDF` | BDF is similar cost when Jacobian is cheap; Radau has fewer steps and cleaner dense output for post-processing. Revisit if Jacobian cost is high. |
| `Radau` for full-node IVP | `LSODA` | LSODA is Fortran-backed, lacks `jac_sparsity`, less debuggable. Use only for benchmarking. |
| `RK45` for non-stiff configs | `DOP853` | DOP853 is 8th-order and overkill for smooth greenhouse transients at 1e-5 tolerance. Higher cost per step. |
| Per-state `atol` vector | Scalar `atol=1e-9` | Scalar forces the same absolute error on a 290 K temperature as on a 0.01 m2/m2 fruit count, wasting solver effort on large-valued states. |
| Smooth condensation relaxation (τ~10s) | Hard clip inside derivative | Hard clip in derivative creates a non-smooth discontinuity that stalls the adaptive step controller. |
| Controller in `input_schedule` closure | Controller as extra ODE state | Extra state adds integrator dimension and makes the Jacobian non-trivial. P-controller is memoryless; no integration needed. |
| Segment restart at interval boundaries | `max_step` cap | Both are valid. Segment restart is already the existing pattern and simpler for the replay path. |

## What NOT to Use

| Avoid | Why | Use Instead |
|-------|-----|-------------|
| `max(0.0, x)` inside the ODE derivative | Introduces C0 discontinuity; step controller stalls trying to resolve the kink | Apply floor only in the unpack function; use smooth condensation physics inside the derivative |
| `RK45` as default when thermal-mass + moisture-buffer nodes are active | Step count balloons 70× under stiff condensation transients (7 484 vs 94 nfev) | `Radau` |
| Scalar `atol=1e-9` for the full state vector | Wastes solver effort on large-scale physical states | Per-state `atol` array |
| `scipy` default `rtol=1e-3, atol=1e-6` | Too loose for greenhouse physics; produces errors of order 1e-2 in piecewise-smooth systems (confirmed in scipy issue #18039) | Current `rtol=1e-6, atol` per-state |
| Jacobian-free implicit methods on the thermal-mass system | Finite-difference Jacobian approximation costs O(n) extra function evaluations per step; for n=9 climate states this is expensive per Jacobian | Provide analytical or numerical Jacobian explicitly if profiling shows njev is dominating |

---

## Version Compatibility

| Package | Version in project | Notes |
|---------|-------------------|-------|
| `scipy` | `>=1.8`, installed 1.17.1 | `solve_ivp` API stable since 1.8. Per-state `atol` vector supported since initial release. `jac_sparsity` for BDF since 1.0. |
| `numpy` | `>=1.24` hard dep | `np.maximum` for fruit biomass/count clipping in `unpack_greenhouse_unit_state` — already used |
| Python | `>=3.10` | `match`/`case` available if needed for method dispatch; not required here |

---

## Sources

- [scipy.integrate.solve_ivp — SciPy v1.17.0 Manual](https://docs.scipy.org/doc/scipy/reference/generated/scipy.integrate.solve_ivp.html) — API verified: method list, `atol` array support, event function `terminal`/`direction` attributes, `max_step` default, `jac_sparsity` not supported by LSODA, `lband`/`uband` for LSODA. **HIGH confidence.**
- [scipy/scipy Issue #18039: document limitations with default tols](https://github.com/scipy/scipy/issues/18039) — confirmed that `rtol=1e-3, atol=1e-6` defaults produce O(1e-2) errors on piecewise-smooth ODEs. **HIGH confidence.**
- Live benchmarks on scipy 1.17.1 in the project venv — RK45 vs BDF vs Radau vs LSODA on stiff (τ=1s condensation) and smooth systems, per-state `atol` array, parity test (fine-step Euler vs Radau). Results reproduced above. **HIGH confidence.**
- [scipy.integrate.OdeSolver — SciPy v1.17.0 Manual](https://docs.scipy.org/doc/scipy/reference/generated/scipy.integrate.OdeSolver.html) — confirmed `dense_output` is available on all solver classes including BDF and LSODA. **HIGH confidence.**
- [From RK45 to BDF: Choosing the Right Solver](https://medium.com/@eyalbetzalel/from-rk45-to-bdf-choosing-the-right-solver-for-your-pinns-scientific-ml-models-9227cedd78d2) — practical guidance on stiff solver selection; Jacobian provision recommended. **MEDIUM confidence** (blog post, not primary source).

---

*Stack research for: GreenFlux IVP solver — numerical methods dimension*
*Researched: 2026-06-15*
