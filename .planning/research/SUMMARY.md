# Project Research Summary

**Project:** GreenFlux — Full-Physics Adaptive (IVP) Solver Parity
**Domain:** Stiff multi-state physical ODE simulation — greenhouse climate with coupled thermal/vapour/CO2/surface nodes
**Researched:** 2026-06-15
**Confidence:** HIGH

## Executive Summary

GreenFlux already ships two integration paths: an explicit fixed-step Euler solver (the validated, authoritative path) and a SciPy `solve_ivp` IVP adapter. The IVP path today carries only canopy + transpiration terms and silently drops the thermal-mass node, the moisture-buffer node, CO2 setpoint dosing, and the smooth saturation sink that the explicit path has. This milestone's single job is to close that gap so the adaptive solver integrates the same full-physics system as the explicit path, then confirm it with a rigorous parity test, recalibrate parameters, and promote IVP to the recommended default.

The recommended approach is a strict build-order gate enforced by correctness checks at each step: extend `ScipyIVPOptions` for per-state `atol` vectors first (no physics yet); add `NotImplementedError` guards to expose the current silent drop; extend the state vector to nine entries atomically across all five code locations in `greenhouse_unit_ode.py`; verify the derivative with a fine-step (dt=1 s) explicit gold standard on a 72 h window; only then wire IVP into the GreenLight replay and project-run paths; only then recalibrate through Optuna; only then promote. Every gate is a hard stop — no skipping, no recalibrating through a derivative that has not passed parity.

The dominant risk is silent physics errors that look like numerical noise: the two missing tendency terms (`thermal_mass_air_heat_w_m2` absent from the sensible sum, `moisture_buffer_air_flux_kg_m2_s` absent from the vapour tendency) cause systematic drift that is invisible at 24 h but compounds to several degrees C over 72 h and poisons calibration. The saturation cap is the one structurally new physics term in the IVP derivative — it must be a smooth relaxation sink (τ ~ 60 s), not the hard `min(vp, svp(T))` clip that stalls the adaptive step controller. The CO2 setpoint controller must live in the `input_schedule` closure, never inside the ODE derivative. Conservation diagnostics must emit explicit zero counts, never absent keys.

## Key Findings

### Recommended Stack

The project runs on Python 3.10+, `uv`, NumPy (core), SciPy `>=1.8` (installed 1.17.1, behind the `simulation` extra), and Optuna (behind the `optimization` extra). The IVP adapter (`simulators/scipy.py`) and derivative assembly (`systems/greenhouse_unit_ode.py`) are already present; all stack work is configuration and extension, not new libraries.

The key solver decision: keep `RK45` as the `ScipyIVPOptions` default for backward compatibility, but document and recommend `Radau` for full-node runs. Benchmarks on scipy 1.17.1 show RK45 degrades 70× under stiff condensation transients (7 484 vs 94 nfev) while Radau stays flat. `ScipyIVPOptions` must be extended to accept `atol: float | NDArray[np.float64]` because a scalar `1e-9` wastes solver effort on a 290 K temperature state. Per-state recommended tolerances: `1e-3` K for temperatures, `0.1` Pa for vapour pressures, `0.1` mg/m3 for CO2.

**Core technologies:**
- `scipy.integrate.solve_ivp` with `Radau` — stiff-safe implicit RK order 5, smooth dense output; keep RK45 for non-stiff fallback and parity verification
- Per-state `atol` vector (`NDArray[np.float64]`) — eliminates wasted precision budget on large-valued physical states; API extension required in `ScipyIVPOptions`
- `max_step_s=300.0` or per-record interval chaining — prevents the solver from striding across forcing-schedule discontinuities

### Expected Features

The four research files converge on the same feature list. All items below are P1 table stakes; the milestone has no value if any is missing.

**Must have (table stakes):**
- Thermal-mass node in ODE derivative — `thermal_mass_air_heat_w_m2` added to the sensible sum; `thermal_mass_temperature_k_s` as a new derivative field; halves night-time OOS temperature RMSE (6.26 → 3.44 C HPS)
- Moisture-buffer node in ODE derivative — `moisture_buffer_air_flux_kg_m2_s` added to the vapour net flux; `moisture_buffer_vapour_pressure_pa_s` as a new derivative field; halves RH RMSE (HPS 15.5 → 9.0 pp)
- CO2 setpoint-tracking dosing as a continuous controller in the `input_schedule` closure — not inside the ODE derivative; essential because raw binary GreenLight dosing is structurally inverted (OOS CO2 RMSE 688 → 57 ppm HPS with setpoint dosing)
- Smooth excess-vapour condensation sink in the ODE derivative — `max(0.0, (vp - svp(T)) / tau_sat_s)` with `tau_sat_s` defaulting to 60 s; replaces the hard `min(vp, svp(T))` post-step clip that cannot live inside the derivative (this is the only structurally new physics term)
- Five-location atomic state-vector extension: `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES`, `GreenhouseUnitClimateDerivatives`, `pack_*`, `unpack_*`, and `_greenhouse_unit_derivative_context` all updated in one commit
- Explicit-vs-IVP parity test against fine-step (dt=1 s) gold standard on a 24 h + 72 h smooth window; all nine states; clip counts zero on both paths
- Conservation/clipping diagnostics on the IVP path — explicit zero counts in `numerical_diagnostics` JSON, never absent keys
- IVP wired into `simulate_greenlight_open_loop` (via `ivp_options: ScipyIVPOptions | None`) and into the project-run CSV/JSON output for both new buffer states
- Multi-period staged Optuna recalibration through the IVP path — 12+ periods, staged parameter order, gated on passing parity

**Should have (competitive):**
- Accuracy gain measurement and documentation — venting needles eliminated, condensation ringing reduced; quantified against 14-window audit
- IVP promoted to recommended default — CLI default change + docs update; trigger: recalibration complete and OOS RMSE documented

**Defer (v2+):**
- `solve_ivp` event functions for condensation onset and actuator switching — high complexity, low urgency given current benchmarks
- Targeted BDF/Radau for condensation-onset windows — marginal gain; RK45 adequate for current calibrated replay

**Anti-features (must not do):**
- `max(0.0, ...)` inside the ODE derivative — C0 discontinuity stalls the adaptive step controller
- Hidden clamps without diagnostic emission — violates the repo conservation policy
- CO2 setpoint controller inside the derivative — creates closed-loop stiffness and step-count spikes
- Accuracy claims before parity test passes — numbers are meaningless with the crippled seven-state derivative
- Removing the explicit fixed-step path — required for deterministic dataset generation

### Architecture Approach

All changes are within four existing files; no new top-level directories. The architectural target is a single-source-of-truth derivative: `_greenhouse_unit_derivative_context` in `greenhouse_unit_ode.py` becomes the canonical tendency assembly for both paths; `GreenhouseUnit.step` delegates to it, then applies post-step projections (saturation cap, non-negative floor, clipping diagnostics) that are exclusive to the explicit path. The IVP adapter hands the derivative context to `solve_ivp` without projections.

**Major components:**
1. `_greenhouse_unit_derivative_context` (`greenhouse_unit_ode.py`) — single-source-of-truth pure tendency function; extended to nine states; no clipping, no saturation cap
2. `GreenhouseUnitClimateInputSchedule` closure (`greenlight_validation.py`) — only permitted entry point for external signals (weather, CO2 setpoint controller, actuator positions) into the ODE
3. `ScipyIVPOptions` + `simulate_ivp` (`simulators/scipy.py`) — extended to accept `atol: float | NDArray`; solver-agnostic adapter with no greenhouse-domain knowledge
4. `pack_*` / `unpack_*` (`greenhouse_unit_ode.py`) — exclusive translation boundary between `GreenhouseUnitState` and the flat float vector; `unpack_*` applies `max(0.0, ...)` floor at reported time points only, with clip accumulator
5. `runs.py` / `greenlight_validation.py` — post-hoc flux reconstruction at `t_eval` points for conservation diagnostics; only non-`systems/` callers that know the state-vector shape

### Critical Pitfalls

1. **Silent physics drop for thermal-mass and moisture-buffer nodes** — add `NotImplementedError` guards before any implementation; extend the ODE state vector to nine entries atomically across all five locations; write a failing parity test first, then implement to make it pass (Pitfall 4)
2. **Saturation cap inside the ODE derivative stalls the adaptive step controller** — use a smooth relaxation sink (`tau_sat_s=60`) in the derivative; keep the hard `min(vp, svp(T))` clip exclusively in `GreenhouseUnit.step`; verify against high-humidity stress windows (Pitfall 2)
3. **CO2 setpoint controller inside the derivative creates closed-loop stiffness** — keep the controller in the `input_schedule` closure; the derivative sees `inputs.co2_injection_mg_m2_s` as a given constant per solver evaluation; `max(0.0, dose)` clamp inside the schedule is acceptable (Pitfall 3)
4. **Parity test passes for the wrong reason** — the gold standard must be fine-step explicit at `dt_s=1` (`integration_substeps=300`), not the 300 s single-step explicit; include a 72 h multi-day window; per-state tolerances tight enough to detect a missing `thermal_mass_air_heat` term; clip counts checked (Pitfall 5)
5. **Recalibration overfits to IVP numerics** — gate Optuna on passing parity; use 12-period staged calibration; confirm explicit-path OOS RMSE degrades by no more than 15% after IVP calibration; maintain separate IVP parameter sets until both paths validated OOS (Pitfall 6)

## Implications for Roadmap

Based on research, the build order is locked by hard correctness gates. Phases 1–2 can proceed immediately; each subsequent phase is gated on the prior one passing its verification criterion.

### Phase 1: Solver API Foundation
**Rationale:** The per-state `atol` API extension is a pure infrastructure change with no physics risk; it must exist before any IVP run can use the correct tolerances. `NotImplementedError` guards convert the current silent contract violation into a loud failure — this must ship before any derivative work begins so the asymmetry is visible. Both items have no dependencies and proceed in parallel.
**Delivers:** `ScipyIVPOptions(atol=np.array([...]))` reaches `solve_ivp` unchanged; existing scalar-atol callers unaffected. Calling IVP with `thermal_mass_node_enabled=True` raises `NotImplementedError` with an actionable message.
**Addresses:** Per-state atol API; correctness guard for node-asymmetry
**Avoids:** Wasting solver effort on large-valued physical states; silent wrong results during implementation (Pitfall 4)

### Phase 2: Nine-State Derivative Extension (Atomic)
**Rationale:** All five locations in `greenhouse_unit_ode.py` must be updated in one atomic commit to prevent a transient state where the vector length mismatches the unpack function. The two new tendency terms — `thermal_mass_air_heat_w_m2` added to the sensible sum, `moisture_buffer_air_flux_kg_m2_s` added to the vapour net flux — plus the smooth saturation-relaxation sink are the only structurally new physics. The `NotImplementedError` guards from Phase 1 are removed in this same commit.
**Delivers:** Nine-state `greenhouse_unit_ode.py`; two new derivative fields; two new tendency terms in sensible and vapour sums; smooth saturation sink with `tau_sat_s=60`; clip accumulator in `unpack_*`; guards removed; test suite green.
**Addresses:** Thermal-mass node, moisture-buffer node, smooth saturation sink, conservation diagnostics instrumentation
**Avoids:** Partial state extension that raises `ValueError` at runtime; saturation cap discontinuity in the derivative (Pitfall 2); silent physics drop (Pitfall 4)

### Phase 3: Parity Harness (Hard Gate)
**Rationale:** The parity test is the explicit hard gate in PROJECT.md. It gates Phase 4 and all downstream work. Fine-step (dt=1 s) explicit is the gold standard — not 300 s single-step. Both a 24 h and a 72 h window are required; 24 h alone misses thermal-mass drift.
**Delivers:** `tests/test_greenhouse_unit_ivp_parity.py` with (a) 24 h smooth window: all nine states, tolerances T ≤ 0.05 K, VP ≤ 5 Pa, CO2 ≤ 5 mg/m3, thermal-mass T ≤ 0.1 K, buffer VP ≤ 5 Pa, clip counts zero on both paths; (b) 72 h multi-day window, tolerances relaxed 3×. IVP run at `rtol=1e-8, atol=1e-10`. Saturation-sink audit against high-humidity stress windows.
**Addresses:** Parity correctness gate; 72 h drift detection; condensation sink verification
**Avoids:** Parity passing for the wrong reason (Pitfall 5); multi-day horizon drift (Pitfall 10); recalibration on unverified derivative (Pitfall 6)

### Phase 4: Replay and Project-Run Wiring
**Rationale:** Once the derivative is verified, wire the IVP path into the canonical validation paths. Replay first because it validates physics against measured data; project-run wiring is simpler (IVP adapter already called, needs new buffer-state columns).
**Delivers:** `simulate_greenlight_open_loop(..., ivp_options=ScipyIVPOptions(...))` on HPS and LED Bleiswijk; `make_ivp_input_schedule` factory with left-continuous record interpolation and CO2 setpoint controller closure; `runs.py` with new buffer-state CSV columns and `numerical_diagnostics` with explicit zero clip counts; `greenflux project-run --solver ivp` completes without error.
**Addresses:** IVP wired into GreenLight replay; IVP wired into project-run; conservation diagnostics on IVP path; CO2 setpoint controller as continuous open-loop input
**Avoids:** CO2 setpoint controller inside derivative (Pitfall 3); piecewise-forcing boundary chatter via left-continuity convention (Pitfall 8); silent clipping diagnostics (Pitfall 9)

### Phase 5: Recalibration and Promotion
**Rationale:** With verified IVP derivative and replay path in place, recalibrate through the adaptive solver using the existing 12-period staged Optuna infrastructure. Gate on Phase 3 parity confirmed before starting Optuna. Measure the accuracy gain, document it, promote IVP to recommended default.
**Delivers:** IVP-specific `project.json` parameter set; IVP OOS RMSE reported separately from explicit OOS; accuracy gain measurement on 14-window audit; explicit OOS degrades no more than 15% with new params; CLI default updated; `docs/numerical_solvers.md` updated with final benchmark.
**Addresses:** Recalibration through IVP path; accuracy gain measurement; IVP promotion to recommended default
**Avoids:** Recalibration overfitting to IVP numerics (Pitfall 6); single-window calibration; quoting accuracy before parity verified

### Phase Ordering Rationale

- Phase 1 before Phase 2: the `atol` API must exist before any IVP tolerance configuration; guards must be loud before implementation begins.
- Phase 2 before Phase 3: parity is only meaningful when the derivative carries full physics; testing the seven-state derivative would pass against the wrong reference.
- Phase 3 before Phase 4: PROJECT.md explicitly gates wiring on parity; wiring before parity passes allows accuracy claims against a potentially biased derivative.
- Phase 4 before Phase 5: recalibration requires a functional replay path; a pre-recalibration drift check (IVP with existing params within 115% of explicit OOS) must confirm the derivative has no systematic error that Optuna would absorb.

### Research Flags

Phases with standard patterns (skip research-phase):
- **Phase 1** — pure API extension; scipy `atol` array support confirmed on 1.17.1; straightforward dataclass field addition
- **Phase 4 (replay wiring)** — left-continuity convention and CO2 schedule factory are well-defined; architecture patterns documented in ARCHITECTURE.md Pattern 5

Phases likely needing deeper attention during planning:
- **Phase 3 (parity harness)** — window selection matters: must be smooth, non-clipping; use `diagnose_project_clipping_stress.py` tooling to identify qualifying windows before writing the test fixture
- **Phase 5 (recalibration)** — IVP trial cost is 5–15 s/trial vs 0.2 s/trial explicit; Optuna trial budget must be reduced; staged parameter order must be confirmed against the IVP derivative's sensitivity; pre-recalibration drift check is a manual step not yet in the existing tooling

## Confidence Assessment

| Area | Confidence | Notes |
|------|------------|-------|
| Stack | HIGH | scipy 1.17.1 API verified live; per-state atol confirmed; Radau vs RK45 vs BDF benchmark reproduced in project venv |
| Features | HIGH | Based on direct code inspection of all four source files; node-asymmetry confirmed at line level; accuracy numbers from prior session experiments |
| Architecture | HIGH | Derived entirely from production codebase inspection; five-location atomicity requirement verified by tracing all callsites; component boundaries confirmed against existing layering constraints |
| Pitfalls | HIGH | Each pitfall grounded in a specific code location and a specific failure mode; recovery strategies tied to the existing diagnostic tooling |

**Overall confidence:** HIGH

### Gaps to Address

- **Smooth saturation sink `tau_sat_s` value**: research recommends 30–120 s, defaulting to 60 s; the correct value may require calibration on high-humidity stress windows (Phase 2 implementation + Phase 3 saturation audit will resolve)
- **IVP trial cost for Optuna**: estimated 5–15 s/trial but not benchmarked on the nine-state derivative; confirm before setting the Phase 5 Optuna trial budget
- **Pre-recalibration drift check threshold**: the 115% threshold (IVP OOS ≤ 115% of explicit OOS before recalibration) is a reasonable heuristic; confirm on the actual Phase 4 replay output before Phase 5 starts
- **`GreenhouseUnit.step` shared-derivative refactor scope**: `step` currently mirrors tendency inline rather than delegating to `_greenhouse_unit_derivative_context`; the full refactor is the cleanest approach but carries risk of breaking the explicit path; may be scoped to a PR checklist item rather than a required Phase 2 deliverable

## Sources

### Primary (HIGH confidence)
- `src/greenflux/systems/greenhouse_unit_ode.py` — ODE derivative structure, `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES`, pack/unpack, `_greenhouse_unit_derivative_context`, surface condensation kink
- `src/greenflux/systems/greenhouse_unit.py` — explicit-step thermal-mass coupling (L360–379), moisture-buffer coupling (L445–474), saturation cap (L481–486), air temperature tendency (L395–400)
- `src/greenflux/analysis/greenlight_validation.py` — CO2 setpoint controller (L577–582), sub-step loop
- `src/greenflux/simulators/scipy.py` — `ScipyIVPOptions`, `simulate_ivp`
- `src/greenflux/projects/runs.py` — IVP result serialisation, `numerical_diagnostics` block
- [scipy.integrate.solve_ivp — SciPy v1.17 Manual](https://docs.scipy.org/doc/scipy/reference/generated/scipy.integrate.solve_ivp.html) — method list, array `atol`, event functions, `max_step`
- Live benchmarks on scipy 1.17.1 in project venv — RK45/BDF/Radau/LSODA on stiff and smooth systems; fine-step Euler vs Radau parity (max T error ~1.5 mK, VP error ~0.18 Pa over 3600 s)
- `.planning/PROJECT.md`, `.planning/codebase/CONCERNS.md`, `docs/numerical_solvers.md`, `docs/uncertainty_and_residual_diagnostics.md`

### Secondary (MEDIUM confidence)
- Practical stiff-solver selection guidance (RK45→BDF/Radau) — consistent with primary benchmarks

---
*Research completed: 2026-06-15*
*Ready for roadmap: yes*
