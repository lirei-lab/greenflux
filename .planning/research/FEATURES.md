# Feature Research

**Domain:** Physical-simulation adaptive-ODE path for a greenhouse climate simulator (GreenFlux)
**Researched:** 2026-06-15
**Confidence:** HIGH — based on direct code inspection of the production codebase, existing tests, and docs

---

## Feature Landscape

### Table Stakes (Users Expect These)

Features that a credible adaptive-ODE path must have. Missing any of these means the IVP solver is not a real equal of the explicit path and the milestone has no value.

| Feature | Why Expected | Complexity | Notes |
|---------|--------------|------------|-------|
| Thermal-mass node in ODE derivative | The production projects ship with `thermal_mass_node_enabled=True`; running `--solver ivp` silently drops it today, producing materially worse night-time temperature (OOS RMSE halves with the node: 6.26 → 3.44 C HPS). The adaptive path is not an equal without it. | MEDIUM | Extend `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES` with `thermal_mass_temperature_k`, add the two exchange terms (`thermal_mass_air_heat_exchange_w_m2_k`, solar absorption) to `greenhouse_unit_climate_derivatives`. Explicit form is in `greenhouse_unit.py` L360-L379. State slot already exists on `GreenhouseUnitState` as an optional field. |
| Moisture-buffer node in ODE derivative | Same reasoning: `moisture_buffer_node_enabled=True` in production; dropping it gives RH RMSE HPS 15.5 vs 9.0. | MEDIUM | Add `moisture_buffer_vapour_pressure_pa` to state vector and compute the exchange flux (`moisture_buffer_air_exchange_kg_m2_s_pa * (buffer_vp - air_vp)`) in the derivative, mirroring explicit form at L445-462. The vapour derivative already adds this flux on the explicit path; the same addition is needed in `greenhouse_unit_climate_derivatives`. |
| CO2 setpoint-tracking dosing as a continuous controller in the IVP path | The raw binary GreenLight dosing signal is structurally inverted (r = -0.24 HPS); setpoint dosing cut OOS CO2 RMSE 688→57 ppm (HPS). Without it the IVP replay is CO2-useless. | MEDIUM | Convert the step-discrete proportional controller in `simulate_greenlight_open_loop` (L577-582) to a continuous-time form: inside the IVP derivative, compute `dose = gain * (measured_setpoint_ppm - co2_ppm_from_state)`, clamp to `[0, capacity]`, and pass as `co2_injection_mg_m2_s`. The measured-CO2 trace must be accessible from the input schedule (interpolated between records). This is not a state — it is a time-varying but externally forced term; the schedule closure captures it. |
| Dynamic cover-condensation states in ODE derivative | Already partially present: `cover_temperature_k`, `screen_temperature_k`, `floor_temperature_k` are integrated states in the current ODE path. The `_surface_temperature_derivative` helper exists. The gap is that `dynamic_condensation_enabled` in the explicit path calls `CondensationSurface.step` (which has a lag time constant), whereas the ODE path uses `_surface_temperature_derivative`, which is already the continuous analogue. Parity must be confirmed, not assumed. | LOW-MEDIUM | Audit `_surface_temperature_derivative` vs `CondensationSurface.step` for the lag/RC-filter form and add a test that the two match on smooth windows. |
| Conservation/clipping diagnostics reported on the IVP path — no silent guards | The repo convention: `vapour_pressure_clipping_pa`, `vapour_pressure_supersaturation_clipping_pa`, `co2_clipping_mg_m3` must appear in IVP output too. Today, IVP flux reconstruction (`numerical_diagnostics` block in the project summary JSON) exists but must extend to the two new buffer-node states. No `max(0.0, …)` guard is allowed to be silent. | MEDIUM | Post-hoc reconstruction: after `solve_ivp` delivers the dense state trajectory, call `unit.step` (or `greenhouse_unit_climate_derivatives` augmented with the buffer nodes) at each reported timestep to recover fluxes and their clipping fields. Report into the same `numerical_diagnostics` structure already present in `runs.py`. |
| Explicit-vs-IVP parity test (automated, in the test suite) | The PROJECT.md correctness bar: "IVP must pass an explicit-vs-fine-step parity test before any accuracy or default-promotion claims." Without this, the derivative implementation is unverified. | MEDIUM | Parity test structure (see Parity Test section below). Must cover at minimum: air temperature, vapour pressure, CO2, thermal-mass temperature, moisture-buffer vapour pressure — the five states where the nodes add physics. |
| IVP wired into the GreenLight replay (`simulate_greenlight_open_loop` gains an IVP option) | The canonical validation path is the GreenLight replay. Parity must hold there, not only in unit tests. | MEDIUM | Add an `ivp_options: ScipyIVPOptions | None = None` parameter; when set, integrate each record interval with `simulate_greenhouse_unit_climate_ivp` instead of the fixed substep loop. The input schedule interpolates forcing within the 300 s interval. |
| Recalibration of parameters through the IVP path | Shipped params were fit on the 300 s explicit Euler replay. IVP truncation error is different; the adaptive path deserves its own parameter set. A claim that "IVP is better" is only valid with IVP-fit params. | HIGH | Pass `solver="ivp"` into `calibrate_greenlight_multi_period` / `_evaluate_parameters`. The multi-period Optuna infrastructure already exists; the only change is routing the trial simulations through the IVP replay path. Cost is higher per trial (adaptive solver vs Euler). |

---

### Differentiators (Competitive Advantage)

Features that go beyond parity and exploit what an adaptive solver can actually do.

| Feature | Value Proposition | Complexity | Notes |
|---------|-------------------|------------|-------|
| Adaptive step-size diagnostics in project output | Expose `evaluation_count`, `jacobian_evaluation_count`, `lu_decomposition_count` in the project summary JSON's `solver_diagnostics` block. Already in `ScipyIVPResult`; partially plumbed in `runs.py`. Makes solver behavior inspectable without re-running. | LOW | Already partially present. Confirm buffer-node inclusion doesn't change the existing schema. |
| Removal of fixed-step venting needles and condensation ringing as documented accuracy gain | The explicit-Euler substep workaround (integration_substeps=4 → 75 s) was needed to tame saturation oscillation. The adaptive solver should eliminate this by adapting the step size near rapid transients. Quantify and document it. | MEDIUM | Run the 14-window audit with IVP (buffer nodes included) vs fixed (substeps=4) and record vapour clip counts and increment RMSE. The existing `compare_project_solvers.py` example covers this. |
| Event detection for condensation onset and actuator switching | Lets the solver recognize discontinuities (vent opening, saturation crossing) and restart cleanly instead of integrating through a discontinuity with tiny steps. | HIGH | Requires scipy `events` parameter in `simulate_ivp`. The adapter already accepts `events=None`. Implementing requires identifying the zero-crossing conditions. Marked as a future gap in `docs/numerical_solvers.md` "Remaining Gap". |
| OOS accuracy gain measurement and IVP promotion to recommended default | After parity is confirmed and params are recalibrated, measure OOS RMSE vs fixed-step coarse and document the win. Then update the CLI default and docs. | MEDIUM | Depends on: all table stakes complete + recalibration complete. The step of changing `--solver` default is small (one default kwarg change in `runs.py`); the prerequisite work is the bulk of the milestone. |

---

### Anti-Features (Things to Deliberately NOT Do)

| Feature | Why Requested | Why Problematic | Alternative |
|---------|---------------|-----------------|-------------|
| Silent `max(0.0, …)` guards in the ODE derivative | "Easy" fix to prevent negative states during adaptive step-size exploration | Violates the repo conservation policy. Hides non-physical excursions. Makes clipping diagnostics meaningless. The existing `unpack_greenhouse_unit_climate_state` already does a silent floor — this is the debt that must not grow. | Report clipping explicitly via a diagnostic counter that propagates out through `numerical_diagnostics`. For the derivative itself, do NOT clamp: let the solver see the true gradient and let RK45 error control handle the transient. Clamping in `unpack` at t_eval points is acceptable only if the clipping amount is recorded. |
| Folding the CO2 setpoint controller into a fitted parameter | "Just calibrate the CO2 dosing rate as a free parameter" looks like it simplifies calibration | CO2 is explicitly documented as a forcing problem, not a parameter problem. Encoding dosing as a calibrated constant rate loses the time-varying setpoint tracking and would reintroduce the structural inversion. OOS CO2 RMSE would explode on any window where the controller behaves differently. | Keep setpoint dosing as a physics-correct continuous controller (gain + cap), and treat `co2_setpoint_gain_mg_m2_s_per_ppm` as a single calibrated scalar. Quote CO2 results only as controlled-tracking diagnostic, not as predictive accuracy. |
| Removing the explicit fixed-step path | "IVP is better, so delete the old solver" | The explicit path is deterministic and essential for reproducible dataset generation. Removing it breaks downstream ML/dataset workflows. PROJECT.md explicitly puts this out of scope. | Keep both paths. Promote IVP to recommended default for human-facing replay; keep fixed for deterministic dataset generation. |
| Using stiff methods (BDF/Radau) by default | "BDF is more accurate for stiff systems" | Per `docs/numerical_solvers.md` benchmarks: BDF uses 6.3k–8.3k function evaluations per 24 h window (vs RK45's adaptive count), Radau uses 20.8k–29.1k, and neither materially improves metrics on measured replay. The dominant errors are model-structure, not solver truncation. | Default to RK45. Reserve BDF/Radau for targeted event-gated windows where condensation stiffness is the bottleneck, once event detection is implemented. |
| Quoting IVP accuracy before parity is verified | "IVP already improves VP increment RMSE by 5 Pa, let's promote it" | Any accuracy claim made before the buffer-node parity test passes is comparing a crippled IVP (missing thermal-mass/moisture-buffer) against a full explicit path. Numbers will change after nodes are added. | Lock claims behind the automated parity gate. Document the pre-node IVP numbers separately as baseline only. |
| Single-window calibration on the IVP path | "Calibrate IVP params on one 24 h window, it's faster" | Single-window calibration is severely overfit on the explicit path (OOS 15 C vs in-sample 2 C HPS). The IVP path has the same problem. | Use the existing multi-period Optuna infrastructure (12+ periods). Cost is higher per trial; use fewer Optuna trials or a coarser grid search first. |
| Recalibrating all parameters jointly in one pass | "Optimize all parameters simultaneously with Optuna" | More parameters = larger search space = more overfitting risk + higher compute. The existing staged Optuna calibration exists for a reason. | Use the staged approach from `calibrate_greenlight_multi_period` with `backend="optuna-staged"`: fix structural parameters first, then thermal, then vapour. |

---

## Feature Dependencies

```
[Thermal-mass node in ODE derivative]
    └──enables──> [Parity test covering thermal-mass state]
    └──enables──> [IVP wired into GreenLight replay]

[Moisture-buffer node in ODE derivative]
    └──enables──> [Parity test covering moisture-buffer state]
    └──enables──> [IVP wired into GreenLight replay]

[CO2 setpoint controller as continuous ODE term]
    └──enables──> [IVP wired into GreenLight replay]
    └──enables──> [Recalibration through IVP path]

[Dynamic cover-condensation states — parity confirmed]
    └──enables──> [IVP wired into GreenLight replay]

[Parity test (all states)]  ← requires all four nodes above
    └──gates──> [Recalibration through IVP path]
    └──gates──> [IVP promoted to recommended default]

[IVP wired into GreenLight replay]  ← requires all nodes + setpoint CO2
    └──enables──> [Recalibration through IVP path]
    └──enables──> [Accuracy gain measurement]

[Recalibration through IVP path]
    └──enables──> [Accuracy gain measurement]
    └──enables──> [IVP promoted to recommended default]

[Conservation/clipping diagnostics on IVP path]
    └──required-for──> [IVP promoted to recommended default]
    └──required-for──> [Reliable accuracy claims]
```

### Dependency Notes

- **Thermal-mass + moisture-buffer nodes require completing before the parity test:** The parity test is only meaningful when the IVP derivative carries the same physics as the explicit path. A parity test run before the nodes are added will pass against the wrong reference (it tests the crippled IVP, not the full-physics IVP).
- **CO2 setpoint controller requires access to measured CO2 inside the input schedule:** The schedule closure must capture the interpolated measured-CO2 trace. This is an interface contract that the IVP replay wiring must satisfy before setpoint dosing can work.
- **Parity test gates accuracy claims:** The PROJECT.md constraint is explicit: "IVP must pass an explicit-vs-fine-step parity test before any accuracy or default-promotion claims." The parity test is therefore a hard gate, not a parallel track.
- **Recalibration blocks on parity:** Recalibrating params through a crippled or unverified IVP derivative would produce meaningless parameter sets.
- **Conservation diagnostics do not gate parity but do gate promotion:** Clipping diagnostics on the IVP path are required before the IVP can be claimed as a production-quality default.

---

## Parity Test: What a Credible Implementation Looks Like

The existing parity tests (`test_adaptive_climate_ivp_tracks_fixed_step_for_smooth_window`, `test_full_state_derivatives_match_short_fixed_step_increment`) cover only the seven current climate states (no buffer nodes) and use isolated units with no forcing variation. The new parity test must be more demanding.

### Reference trajectory

Use a **fine-step explicit run at dt_s=1 s** (not 300 s) as the reference. The 1 s explicit Euler is close enough to the true ODE solution on a smooth window that the truncation error is negligible compared to the tolerance being tested. This is the existing pattern: `test_full_state_derivatives_match_short_fixed_step_increment` already uses dt_s=1.0 for this purpose. For the full parity test, extend the window to 3600 s (one hour) so thermal-mass lag is visible.

### Window selection

Use a **smooth, non-clipping window** — no rapid vent opening, no condensation onset, no sharp CO2 pulse. This confirms the derivative algebra is correct without introducing discontinuity artifacts that are solver-method differences, not physics errors. The existing `diagnose_project_clipping_stress.py` tooling can select such windows.

### States to compare

All nine states after node addition:

| State | Tolerance | Rationale |
|-------|-----------|-----------|
| `air_temperature_k` | 0.05 K | Thermal-mass time constant ~8 h; 1 h window means slow drift; 0.05 K loose enough for Euler truncation |
| `vapour_pressure_pa` | 5 Pa | ~0.1% of typical 1800 Pa; moisture-buffer time constant ~hours; accumulation small over 1 h |
| `co2_mg_m3` | 5 mg/m3 | ~1 ppm equivalent; CO2 dynamics are smooth with setpoint controller |
| `local_co2_mg_m3` | 5 mg/m3 | Local mixing is fast; matches global within 1 h |
| `cover_temperature_k` | 0.1 K | Cover has short RC time constant; tighter than air |
| `screen_temperature_k` | 0.1 K | Same |
| `floor_temperature_k` | 0.1 K | Same |
| `thermal_mass_temperature_k` | 0.1 K | Long time constant; 1 h window means very small change |
| `moisture_buffer_vapour_pressure_pa` | 5 Pa | Long time constant; small change over 1 h |

**IVP tolerances to use:** `rtol=1e-8, atol=1e-10` (tighter than production defaults of `rtol=1e-6, atol=1e-9`) to ensure the parity failure, if any, is the derivative, not the solver tolerance. The production defaults are sufficient for accuracy claims but not for parity verification.

### What the test does NOT need to prove

The parity test does not need to show IVP is better than fixed-step on measured replay. That is the accuracy gain measurement (a differentiator). The parity test only proves the derivative algebra is consistent with the explicit physics. Do not conflate these.

---

## Conservation/Clipping Reporting: Recommended Approach

The existing approach is post-hoc flux reconstruction: after `solve_ivp` produces the state trajectory at `t_eval` points, call `unit.step` at each timestep to recover the full `GreenhouseUnitFluxes` object, which carries `vapour_pressure_clipping_pa`, `vapour_pressure_supersaturation_clipping_pa`, and `co2_clipping_mg_m3`. This is already done on the IVP project path in `runs.py`.

The extension needed for buffer nodes:
- Add `thermal_mass_temperature_k` and `moisture_buffer_vapour_pressure_pa` reconstruction from the IVP state vector — these are new columns in the timeseries CSV.
- Add corresponding clipping diagnostics if the buffer states underflow (negative moisture-buffer pressure is non-physical but could be produced by large vent-open transients). Report as `moisture_buffer_clipping_pa`.
- The `numerical_diagnostics` block in the summary JSON already aggregates clipping by variable; add entries for the two new states.

**In-derivative accounting vs post-hoc reconstruction:** Do NOT add clipping inside the ODE derivative. The derivative must be smooth and physically faithful — clamping inside it creates a non-smooth right-hand side that defeats the adaptive step-size controller. Post-hoc reconstruction at the t_eval points is the correct pattern. The existing production code follows this already (clipping is applied in `unpack_greenhouse_unit_climate_state` only at state-reconstruction time, not inside the derivative computation).

---

## CO2 Setpoint Controller: Representation in a Continuous ODE

The controller in the explicit path (`greenlight_validation.py` L577-582) is a discrete-time proportional controller: each 300 s record interval gets a constant dose computed from `gain * (setpoint_ppm - current_ppm)`. In a continuous ODE, the equivalent is:

```
co2_injection_mg_m2_s(t) = clamp(gain * (co2_setpoint(t) - co2_mg_m3_to_ppm(state.co2_mg_m3)), 0, capacity)
```

where `co2_setpoint(t)` is the measured CO2 value interpolated between records. This is already a smooth, continuous function of state and time — there is no need for a separate integrator state for the controller. The gain is small enough (`co2_setpoint_gain_mg_m2_s_per_ppm = 0.03` typical) that the controller term is not stiff.

Implementation: the input schedule closure passed to `simulate_greenhouse_unit_climate_ivp` computes this term using the current state (unpacked from the ODE vector) and the interpolated setpoint. The schedule already receives `(time_s, state)` — so the setpoint CO2 at `time_s` comes from the records array (linear interpolation by timestamp), and the simulated CO2 from `state.co2_mg_m3`. No architectural change is needed; only the schedule factory must be updated to produce this term.

The non-negativity clamp (`max(0.0, dose)`) inside the schedule is acceptable (it is not inside the derivative itself) because the dose is an external forcing signal, not a state.

---

## Recalibration Without Overfitting: Expected Workflow

The existing overfitting trap is documented in `CONCERNS.md`: single-window calibration gives OOS 15 C vs in-sample 2 C. The IVP path has the same trap. Expected safe workflow:

1. **Use the existing multi-period infrastructure.** `calibrate_greenlight_multi_period` with `backend="optuna-staged"` already implements 12-period staged calibration. Route it through the IVP replay path by passing an `ivp_options` argument that flows into `simulate_greenlight_open_loop` (or its IVP variant).

2. **Reuse the staged parameter order.** Fix structural parameters (envelope U-value, vent geometry, CO2 capacity) first; those should not change between solver paths because they govern the physics, not the truncation error. Then refine thermal and vapour parameters that interact with time-constant differences between explicit Euler and RK45.

3. **Validate out-of-sample after every calibration pass.** The existing `audit_calibration_out_of_sample.py` pattern: hold out at least 4 periods not used in calibration. Quote OOS RMSE, not in-sample RMSE.

4. **Do not free more parameters than the solver change warrants.** The adaptive solver changes truncation error, not model structure. Expect small parameter shifts (< 10% on most params) from explicit to IVP. A large shift signals that the derivative algebra is inconsistent with the explicit physics — the parity test would catch this.

5. **Compare IVP-calibrated vs fixed-calibrated OOS metrics** to document the accuracy gain. The IVP gain should be in the increment RMSE (venting transients, condensation onset), not in the level RMSE which is dominated by model structure.

---

## MVP Definition

### Launch With (v1 — the milestone)

- [x] Thermal-mass node in ODE derivative — why essential: without it, the IVP path is not equivalent to the production explicit path; all downstream claims are invalid
- [x] Moisture-buffer node in ODE derivative — same reasoning; RH parity requires it
- [x] CO2 setpoint-tracking dosing as continuous controller in IVP replay — without it, CO2 is structurally broken on the IVP path
- [x] Dynamic condensation states parity confirmed (audit, not new code) — low complexity, blocks confidence in the existing cover/screen/floor derivatives
- [x] Explicit-vs-IVP parity test (all nine states, automated) — the correctness gate for everything else
- [x] Conservation/clipping diagnostics extended to buffer-node states on IVP path — required before reliability claims
- [x] IVP wired into GreenLight replay — required for validation on the canonical path
- [x] Recalibration through IVP path (multi-period Optuna) — required before accuracy gain measurement

### Add After Validation (v1.x)

- [ ] Accuracy gain measurement and documentation — trigger: all table stakes passing + IVP-calibrated params available
- [ ] IVP promoted to recommended default (CLI default change + docs update) — trigger: accuracy gain documented, test suite green

### Future Consideration (v2+)

- [ ] Event detection for condensation onset and actuator switching — deferred: high complexity, low urgency per current benchmarks
- [ ] Targeted BDF/Radau for condensation windows — deferred: RK45 is adequate for current calibrated replay

---

## Feature Prioritization Matrix

| Feature | Implementation Value | Implementation Cost | Priority |
|---------|---------------------|---------------------|----------|
| Thermal-mass node in ODE derivative | HIGH (production parity) | MEDIUM | P1 |
| Moisture-buffer node in ODE derivative | HIGH (production parity) | MEDIUM | P1 |
| CO2 setpoint controller as continuous ODE term | HIGH (CO2 correctness) | MEDIUM | P1 |
| Parity test (all nine states) | HIGH (correctness gate) | MEDIUM | P1 |
| Conservation/clipping diagnostics on IVP path | HIGH (reliability) | LOW-MEDIUM | P1 |
| IVP wired into GreenLight replay | HIGH (validation path) | MEDIUM | P1 |
| Recalibration through IVP path | HIGH (accuracy claims) | HIGH | P1 |
| Dynamic condensation parity audit | MEDIUM (confidence) | LOW | P1 |
| Accuracy gain measurement + documentation | MEDIUM (milestone proof) | LOW | P2 |
| IVP promoted to default | MEDIUM (usability) | LOW | P2 |
| Event detection | LOW (future) | HIGH | P3 |
| Stiff methods (BDF/Radau) for targeted windows | LOW (marginal gain) | HIGH | P3 |

---

## Sources

- Direct code inspection: `src/greenflux/systems/greenhouse_unit_ode.py` (738 lines), `src/greenflux/systems/greenhouse_unit.py` (explicit-step physics), `src/greenflux/simulators/scipy.py`, `src/greenflux/analysis/greenlight_validation.py` L447-593, `src/greenflux/analysis/multiperiod_calibration.py`
- Test suite: `tests/test_greenhouse_unit_ode.py` (existing parity test patterns and tolerances), `tests/test_clipping_stress.py`
- Documentation: `docs/numerical_solvers.md` (conservation policy, solver benchmarks, remaining gaps), `docs/uncertainty_and_residual_diagnostics.md` (CO2 forcing problem, thermal-mass and moisture-buffer nodes)
- `.planning/PROJECT.md` (milestone requirements and constraints)
- `.planning/codebase/CONCERNS.md` (node-asymmetry analysis, clipping policy, calibration overfitting trap)

---

*Feature research for: GreenFlux adaptive-ODE path (IVP solver parity milestone)*
*Researched: 2026-06-15*
