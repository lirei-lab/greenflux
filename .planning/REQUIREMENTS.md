# Requirements: GreenFlux — Full-Physics Adaptive (IVP) Solver Parity

**Defined:** 2026-06-15
**Core Value:** The IVP/ODE path reproduces the explicit-step physics correctly (parity-verified) so the adaptive solver delivers the validated climate accuracy without the fixed-step artifacts.

## v1 Requirements

Requirements for this milestone. Each maps to a roadmap phase.

### Solver Foundation

- [x] **SOLV-01**: `ScipyIVPOptions` accepts a per-state `atol` vector (`float | NDArray`) and passes it unchanged to `solve_ivp`; existing scalar-`atol` callers are unaffected
- [x] **SOLV-02**: Calling the IVP path with `thermal_mass_node_enabled` or `moisture_buffer_node_enabled` raises `NotImplementedError` with an actionable message (replacing today's silent drop) until DERIV support lands

### Derivative Physics

- [x] **DERIV-01**: The ODE derivative integrates the thermal-mass node — `thermal_mass_temperature_k` state plus `thermal_mass_air_heat_w_m2` in the sensible tendency — matching the explicit form
- [x] **DERIV-02**: The ODE derivative integrates the moisture-buffer node — `moisture_buffer_vapour_pressure_pa` state plus `moisture_buffer_air_flux_kg_m2_s` in the vapour tendency — matching the explicit form
- [x] **DERIV-03**: Supersaturation is capped in the derivative via a smooth relaxation sink (`(vp − svp(T)) / tau_sat_s`, default 60 s), not a hard `min()`, so the adaptive step controller does not stall
- [x] **DERIV-04**: The climate state vector is extended to nine states atomically across all five `greenhouse_unit_ode.py` locations (state names, derivatives dataclass, pack, unpack, derivative-context); the SOLV-02 guards are removed in the same change
- [x] **DERIV-05**: `unpack_*` applies the non-negativity floor only at reported time points and accumulates a clip count — no clamps inside the derivative

### Parity Verification

- [x] **PAR-01**: An automated test verifies the IVP path agrees with a fine-step (≤1 s) explicit gold standard on a 24 h smooth window across all nine states within tight per-state tolerances
- [x] **PAR-02**: The parity test includes a 72 h multi-day window (relaxed tolerances) to catch slow drift the 24 h window misses
- [x] **PAR-03**: The parity test asserts clip/conservation counts are zero on both paths for the smooth windows
- [x] **PAR-04**: The smooth saturation sink is audited against a high-humidity stress window — `tau_sat_s` chosen so RH never materially exceeds 100% and VP parity holds

### Path Wiring

- [x] **WIRE-01**: `simulate_greenlight_open_loop` accepts an IVP option and integrates each record interval through the adaptive solver, on both HPS and LED Bleiswijk
- [x] **WIRE-02**: The CO2 setpoint-tracking dosing controller runs in the IVP input-schedule closure (continuous, open-loop to the derivative), reproducing the explicit controller
- [x] **WIRE-03**: `greenflux project-run --solver ivp` carries full node physics and writes the two new buffer-state columns to the timeseries CSV
- [x] **WIRE-04**: The IVP path reports conservation/clipping diagnostics in `numerical_diagnostics` with explicit zero counts (never absent keys)

### Recalibration & Promotion

- [x] **CAL-01**: Parameters are recalibrated through the IVP replay path via multi-period staged Optuna (≥12 periods), gated on the parity test passing
- [x] **CAL-02**: A pre-recalibration drift check confirms the IVP path (with existing params) tracks the explicit OOS within a documented threshold before Optuna runs
- [x] **CAL-03**: The adaptive-accuracy gain vs the coarse 300 s explicit is measured and documented (e.g. venting-needle / supersaturation reduction on the 14-window audit)
- [x] **CAL-04**: IVP is promoted to the recommended default (CLI default + docs updated) once recalibration completes and OOS RMSE is documented for both paths

## v2 Requirements

Deferred to future work. Tracked but not in current roadmap.

### Adaptive Solver Enhancements

- **EVT-01**: `solve_ivp` event functions for condensation onset and actuator switching
- **EVT-02**: Analytical Jacobian for the climate + crop state vector to cut implicit-solver evaluation cost

## Out of Scope

Explicitly excluded. Documented to prevent scope creep.

| Feature | Reason |
|---------|--------|
| `max(0.0, …)` / hard saturation cap inside the ODE derivative | C0 discontinuity stalls the adaptive step controller — clamps live in `unpack_*`/projection only (DERIV-03/05) |
| CO2 dosing as a calibrated constant rate | Reintroduces the structural CO2 inversion — dosing stays a setpoint controller in the input schedule |
| Removing the explicit fixed-step path | Required for deterministic dataset generation; IVP is added alongside, then promoted |
| Lumped heat-balance structural fix (temp-vs-gradient residual) | Separate, larger structural milestone; not blocked by IVP parity |
| New installations / datasets, MPC / RL / ML dataset generation | Adjacent capabilities, not this milestone |

## Traceability

Which phases cover which requirements. Finalized during roadmap creation.

| Requirement | Phase | Status |
|-------------|-------|--------|
| SOLV-01 | Phase 1 | Complete |
| SOLV-02 | Phase 1 | Complete |
| DERIV-01 | Phase 2 | Complete |
| DERIV-02 | Phase 2 | Complete |
| DERIV-03 | Phase 2 | Complete |
| DERIV-04 | Phase 2 | Complete |
| DERIV-05 | Phase 2 | Complete |
| PAR-01 | Phase 3 | Complete |
| PAR-02 | Phase 3 | Complete |
| PAR-03 | Phase 3 | Complete |
| PAR-04 | Phase 3 | Complete |
| WIRE-01 | Phase 4 | Complete |
| WIRE-02 | Phase 4 | Complete |
| WIRE-03 | Phase 4 | Complete |
| WIRE-04 | Phase 4 | Complete |
| CAL-01 | Phase 5 | Complete (05-03) |
| CAL-02 | Phase 5 | Complete (05-02) |
| CAL-03 | Phase 5 | Complete (05-04) |
| CAL-04 | Phase 5 | Complete (05-05) |

**Coverage:**

- v1 requirements: 19 total
- Mapped to phases: 19
- Unmapped: 0 ✓

---
*Requirements defined: 2026-06-15*
*Last updated: 2026-06-15 after initial definition*
