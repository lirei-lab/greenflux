# Pitfalls Research

**Domain:** Coupling clamped fixed-step greenhouse physics into an adaptive `solve_ivp` ODE solver (GreenFlux IVP parity milestone)
**Researched:** 2026-06-15
**Confidence:** HIGH — derived directly from the GreenFlux codebase, the explicit/ODE source files, the `docs/numerical_solvers.md` conservation policy, `docs/uncertainty_and_residual_diagnostics.md`, and the `CONCERNS.md` audit. No speculative external sources used.

---

## Critical Pitfalls

### Pitfall 1: `max(0, ...)` clamps in `unpack_*` silently truncate the derivative and bias the solver's error estimator

**What goes wrong:**
`unpack_greenhouse_unit_climate_state` applies `max(0.0, ...)` to vapour, CO2, and local-CO2 after every solver evaluation (`greenhouse_unit_ode.py` L236–239). When the adaptive solver probes a trial step that drives a state transiently negative, the unpacker quietly projects it back to zero before computing the derivative. The derivative at the trial point is therefore evaluated at a different state than the solver believes it evaluated at. RK45's error estimator compares two stage evaluations; if both happen to land on the clamp boundary (both negative → projected to 0), the error estimate is spuriously tiny and the solver over-extends its next step. The solver does not know it crossed a non-smooth boundary.

**Why it happens:**
The clamps were inherited from the explicit path where they were needed to prevent Euler from taking a negative-mass step and propagating the error forward. In an adaptive solver the "fix" is applied inside the derivative call rather than after the full step, so the solver integrates an implicit, non-smooth dynamical system that it was not told about.

**How to avoid:**
Three complementary approaches — use whichever tier matches the active window:
1. **State reparameterisation** (preferred for states that must stay non-negative): integrate `log(vapour_pressure_pa)` and `log(co2_mg_m3)`; the exponential map is always positive, eliminating the kink. Only worthwhile if clips are observed (current calibrated stress windows show zero clips).
2. **`solve_ivp` event functions** (`dense_output=True`, terminal/non-terminal events for `vapour_pressure == 0` and `co2 == 0`): let the solver find the zero-crossing exactly, restart from the boundary, and log the clip as a diagnostic. This is the lowest-risk structural change.
3. **Project on the boundary, emit a diagnostic, continue**: if (2) is impractical for a first pass, keep the `max(0.0, ...)` but emit a `vapour_pressure_clipping_pa` diagnostic from the ODE path in the same way the explicit path does. Never count zero-clip results from a path that does not instrument the clip.

**Warning signs:**
- Solver returns `status=0` (success) with step counts that are unreasonably low (< 500 evaluations for a 24 h window) in humidity-stress scenarios — the error estimate is being fooled.
- `vapour_pressure_pa` in the IVP trajectory shows a suspicious flat segment at exactly 0 Pa that the explicit path does not produce.
- Parity test passes but the vapour trajectory differs from the fine-step explicit by more than `atol` at exactly the times where the explicit path clips.

**Phase to address:** Derivatives phase — before wiring, instrument the ODE unpacker to count and accumulate clips and expose them on the result object. Add a parity assertion that clip counts on both paths are equal on calibrated windows.

---

### Pitfall 2: The saturation cap (`min(vp, svp(T))`) is step-size dependent and has no analogue in the ODE derivative

**What goes wrong:**
In the explicit path (`greenhouse_unit.py` L482), after advancing the vapour state, any supersaturation above `saturated_vapour_pressure(next_air_T)` is condensed out in a single hard clip. This "instantaneous condensation" is intentional — it removed the Euler oscillation where vapour rang across the saturation line. In the ODE derivative function, there is no equivalent: the derivative is computed at the current state without imposing the saturation ceiling. If the solver ever takes a step that lands above saturation, the unpacker does **not** clip to saturation (only the non-negative floor is clipped in `unpack_*`). The two paths then disagree not because of truncation error but because of a structurally missing physics term.

Conversely, if a saturation clamp *is* introduced inside the ODE derivative (as a `min(svp(T), vp)` guard), it creates a `C0` discontinuity at the saturation boundary — the derivative has a kink, the solver misestimates the local truncation error, and the step size control chatters near the boundary.

**Why it happens:**
The saturation cap was added to the explicit path as an explicit post-step correction, not as a flow term in the tendency equation. When porting to ODE, developers naturally look only at tendency terms and miss the post-step corrections.

**How to avoid:**
Model supersaturation condensation as a **continuous excess-vapour sink term** in the derivative, not a hard post-step cap. Use a smooth approximation: `condensation_excess_kg_m2_s = max(0.0, (vp - svp(T)) / tau_sat)` where `tau_sat` is a short but finite relaxation time (e.g. 30–120 s). This keeps the ODE smooth while enforcing saturation in finite time. Alternatively, use a `solve_ivp` event for `vapour_pressure - svp(air_T) == 0` to detect onset precisely, then restart on the saturation manifold. The parity test must verify that the two paths agree on total supersaturation condensate removed, not just final vapour pressure.

**Warning signs:**
- IVP trajectory shows `RH > 100%` segments; the explicit path does not.
- Parity test on a high-humidity stress window (the existing `tests/test_clipping_stress.py` cases) passes on absolute RMSE but fails on `vapour_pressure_supersaturation_clipping_pa` sum (non-zero on explicit, zero on IVP).
- Solver step count spikes near periods of maximum transpiration + low ventilation (the solver is fighting the kink).

**Phase to address:** Derivatives phase. The smooth-sink formulation must be in the derivative before parity testing begins. Verify with the existing high-humidity stress windows (`examples/diagnose_project_clipping_stress.py`).

---

### Pitfall 3: The CO2 setpoint controller re-evaluated per sub-step becomes a discrete feedback loop in the ODE — causing stiffness or chattering

**What goes wrong:**
In `simulate_greenlight_open_loop`, the CO2 setpoint proportional controller doses `gain * (measured_co2_ppm - simulated_co2_ppm)` and is re-evaluated at each of the `integration_substeps` sub-steps (`greenlight_validation.py` L577–578). When this is translated into the ODE derivative, the controller error `(setpoint - state.co2_mg_m3)` appears inside the derivative function, creating a first-order closed-loop ODE: `dco2/dt = gain * (setpoint - co2) / capacity - losses`. The closed-loop time constant is `1 / gain_effective`. If the gain is large relative to the ODE solver's step size, the solver must resolve the closed-loop dynamics, adding stiffness. If the gain is small but the setpoint jumps (piecewise-constant measured CO2 schedule), the derivative has a discontinuity at every schedule boundary — the solver misestimates the local error and either takes very small steps or misses the discontinuity entirely.

**Why it happens:**
The sub-step loop in the explicit path makes the feedback feel like a continuous proportional controller, but it is actually a sampled-data controller at `sub_dt_s` intervals. Porting it verbatim to the ODE derivative ignores the difference between sampled-data and continuous control.

**How to avoid:**
Two options:
1. **Keep the setpoint controller outside the ODE derivative** and provide it as a piecewise-constant input schedule (the `input_schedule` callable). Each interval uses the measured setpoint from the forcing record; the ODE integrates with that constant injection rate. This matches the explicit path's sub-step structure and keeps the ODE problem open-loop (no feedback inside the derivative).
2. If continuous feedback is desired: bound the effective gain so the closed-loop time constant is at least 5× the solver's `max_step`, and register a `solve_ivp` event for each setpoint jump so the solver restarts cleanly at discontinuities.

Option 1 is the right default for parity with the explicit path.

**Warning signs:**
- BDF or Radau Jacobian evaluation count jumps by 10×+ compared to a run without CO2 setpoint dosing — the solver is detecting high effective stiffness.
- CO2 trajectory shows high-frequency oscillation in the 60–300 s range on the IVP path that is absent on the explicit path.
- `solve_ivp` returns `status=-1` (step size too small) on CO2-dosing windows.

**Phase to address:** Derivatives phase (controller form decision), then wiring phase (input_schedule construction). The parity test must be run with and without CO2 setpoint dosing enabled.

---

### Pitfall 4: Thermal-mass and moisture-buffer node states absent from the ODE vector — silent physics drop

**What goes wrong:**
This is the documented node-asymmetry concern (`CONCERNS.md` "Thermal-mass / moisture-buffer node path asymmetry"). The `GreenhouseUnitClimateDerivatives` struct and the ODE state vector (`GREENHOUSE_UNIT_CLIMATE_STATE_NAMES`) contain seven elements and have **zero references** to `thermal_mass_temperature_k` or `moisture_buffer_vapour_pressure_pa`. When IVP runs with `thermal_mass_node_enabled=True` or `moisture_buffer_node_enabled=True`, the derivative function reads `state.thermal_mass_temperature_k` as `None` (the `GreenhouseUnitState` optional field default), falls through to the disabled-node branch (zero contribution), and the adaptive solver integrates a different physical system than the explicit path — silently, with no error or warning.

**Why it happens:**
The two nodes were added to the explicit path after the ODE path was originally structured. Because the ODE state vector and derivative struct are frozen dataclasses, adding states requires coordinated changes to five locations: the state vector names, the pack function, the unpack function, the derivative struct, and the derivative computation. The coupling in `greenhouse_unit.py` is in the `step` method, not factored out into a shared tendency function that both paths call.

**How to avoid:**
Before implementing the ODE extensions:
1. Add a guard at `_greenhouse_unit_derivative_context` entry: `if unit.parameters.thermal_mass_node_enabled or unit.parameters.moisture_buffer_node_enabled: raise NotImplementedError(...)`. This prevents silent wrong results while the implementation is incomplete.
2. Extend the ODE state vector by two elements (`thermal_mass_temperature_k`, `moisture_buffer_vapour_pressure_pa`) and update all five locations atomically in one commit.
3. Write the parity test before the implementation — a failing test that checks the thermal-mass temperature trajectory against the fine-step explicit. Let the test drive the implementation.

**Warning signs:**
- Running `--solver ivp` on a project with `thermal_mass_node_enabled: true` gives RMSE identical to a project with the node disabled — the node has been silently dropped.
- IVP vs explicit night-time temperature trajectories diverge by more than 1 C but no error is raised.
- The `GreenhouseUnitState` returned by `unpack_*` has `thermal_mass_temperature_k=None` at every reported time step.

**Phase to address:** Derivatives phase (guard + implementation). Parity phase (parity test added before merging the implementation).

---

### Pitfall 5: Parity test passes for the wrong reason — both paths wrong identically, or tolerance masking a diverging offset

**What goes wrong:**
A fixed-vs-IVP parity test that compares trajectories at the 300 s reporting grid can pass even when the IVP derivative is incorrect because:
- The explicit path at 300 s step already contains the node-asymmetry error (thermal-mass absent) and the test compares IVP-without-node vs explicit-without-node — both wrong, agreement is coincidental.
- The tolerance (`atol` / `rtol` in the parity assert) is set to match the existing 300 s explicit RMSE (~2 C), which is large enough to hide a 0.5–1 C ODE error that compounds over 24 h.
- The parity test uses the same forcing records as calibration, so the parameters were tuned to absorb errors of the fixed-step path. The IVP path with the same parameters may appear to pass because the absorbed errors are similar in magnitude.

**Why it happens:**
Parity tests are often written after the implementation "looks right" and the tolerance is chosen to make the test green rather than to detect meaningful physics errors.

**How to avoid:**
- The "gold standard" for parity is the **fine-step explicit run** (sub-step=60 or sub-step=120, i.e. 5 s steps), not the 300 s single-step explicit. The fine-step explicit has negligible truncation error and eliminates the clipping artifacts — it is what the IVP derivative should reproduce. Write the parity test to compare IVP vs fine-step explicit (`integration_substeps=60`).
- Use separate tolerances for each state variable, set independently from calibration error: `air_T` ≤ 0.1 C, `vapour_pressure` ≤ 20 Pa, `CO2` ≤ 5 mg/m3 over a 24 h smooth window (no actuator switching).
- Include a thermal-mass-enabled case and a moisture-buffer-enabled case as separate parity sub-tests. If either node is absent from the ODE vector, the test must fail loudly, not pass silently.
- Check that `vapour_pressure_clipping_pa` and `co2_clipping_mg_m3` are both zero on the parity window for both paths. A parity test that passes with non-zero clips on either side is not a clean parity test.

**Warning signs:**
- Parity test tolerance is `> 0.5 C` for temperature — this is likely masking real errors.
- Parity test only exercises windows without thermal mass or moisture buffer enabled.
- `integration_substeps` in the comparison run is ≤ 4 (the default). Parity against a 75 s sub-step run is not a reliable gold standard.

**Phase to address:** Parity phase (test design), but the criterion must be agreed before the derivatives phase ships.

---

### Pitfall 6: Recalibration overfitting to adaptive-solver numerics — parameters absorb IVP truncation artifacts

**What goes wrong:**
When Optuna is run through the IVP path, the calibrated parameters minimise loss on the IVP trajectory. If the IVP path has a structural error (e.g. missing thermal-mass coupling, or a mis-specified CO2 controller form), the optimiser compensates by adjusting other parameters — typically the envelope U-value, the ventilation discharge coefficient, or the CO2 capacity multiplier. The resulting parameter set then "works" on the IVP path but is physically wrong, and the explicit path with the same parameters degrades.

This is an extension of the existing "calibration overfitting trap" noted in `CONCERNS.md`, but it is amplified because the IVP path may have subtly different trajectory shapes (especially for clipped/saturated windows) that pull the optimiser into a different basin.

**Why it happens:**
Multi-period Optuna calibration on one solver path is always partially absorbing the numerical artifacts of that path. The effect is small when both paths are correct; it becomes large when the IVP path has a physics omission.

**How to avoid:**
- Run the parity test and confirm IVP matches fine-step explicit **before** starting recalibration. If the ODE derivative is wrong, do not calibrate through it.
- After recalibration, validate OOS on **both** solver paths using the same parameter set. If explicit OOS RMSE degrades by more than 15% relative to the pre-IVP calibration, the new parameters are absorbing IVP-specific artifacts.
- Report the IVP calibration as a separate parameter set with its own OOS metrics; do not silently replace the explicit-path parameters until the explicit OOS is confirmed to hold.
- Use the same 12-period staged Optuna structure as the existing calibration (not single-window). Single-window IVP calibration will overfit as severely as single-window explicit calibration (`CONCERNS.md`: in-sample 2.2 C → OOS 15.0 C on one window).

**Warning signs:**
- Recalibrated IVP `effective_envelope_u_w_m2_k` deviates from the explicit-path value by more than 20% — this is a large structural compensation.
- Explicit-path OOS RMSE after IVP calibration is worse than before.
- IVP in-sample loss is very low (≤ 1 C) but explicit OOS is high (≥ 4 C) — the optimiser found an IVP-specific parameter valley.

**Phase to address:** Recalibration phase. Must be gated on a passing parity test (parity phase completed first).

---

### Pitfall 7: Surface-condensation `max(0.0, flow)` in `_surface_condensation_kg_m2_s` creates a one-sided Lipschitz discontinuity at condensation onset

**What goes wrong:**
`_surface_condensation_kg_m2_s` (`greenhouse_unit_ode.py` L184) returns `max(0.0, flow_kg_s / floor_area_m2)`. When the surface temperature rises above the air dew point, the condensation rate transitions from a positive value to exactly zero through a kink — the first derivative of the condensation term with respect to `vapour_pressure_pa` jumps discontinuously from negative (condensing) to zero (not condensing). RK45 does not detect this kink and takes a step that straddles it, causing the error estimate to be inaccurate on both sides of the boundary. The solver may take many small steps trying to satisfy the tolerance near the boundary, or — more dangerously — may skip over it with a large step and then re-enter condensation from above with an incorrect state.

The explicit path handled this with a post-step saturation cap and by limiting the step size to `integration_substeps` sub-steps; the adaptive solver has no such implicit guard.

**Why it happens:**
Condensation onset is a physical discontinuity (the condensation flux is identically zero when surface T > dew point). This is inherent to the physics but the explicit path's fixed step size naturally limits how far it can drift across the boundary per step. The adaptive solver can take a 600 s step that crosses the boundary mid-step.

**How to avoid:**
Register a `solve_ivp` event function for condensation onset: `g(t, y) = surface_vapour_pressure(surface_T(y)) - air_vapour_pressure(y)`. Set `terminal=False` so the solver restarts cleanly at the boundary. This is the documented "required refactor" in `docs/numerical_solvers.md` (item 2). Until the event is registered, use `max_step` to limit step size to ≤ 300 s (matching the explicit path's sub-step interval) on windows known to contain condensation transitions.

**Warning signs:**
- Solver step count is unusually high (> 5000 evaluations for a 24 h window) near dawn/dusk or during vent-open transitions — these are typical condensation-onset windows.
- Cover or screen temperature trajectories show a kink or brief overshoot in the IVP output that is absent in the explicit path.
- `cover_condensation_kg_m2_s` in the IVP diagnostic reconstruction shows brief negative episodes (negative condensation — physically impossible, but can appear if the solver steps across the onset boundary in the wrong direction).

**Phase to address:** Derivatives phase (smooth reformulation or `max_step` guard), wiring phase (event function registration).

---

### Pitfall 8: Ventilation term produces step-change discontinuities when `roof_opening` crosses the flow-law threshold — solver chatters

**What goes wrong:**
The ventilation flow law (`ventilation_heat_and_vapour`) includes a `flow_reduction_factor` and responds to `roof_opening` with a non-linear flow-law shape. The CONCERNS.md documents the "ventilation over-exchange at vent-open" structural finding: the flow law over-cools/over-dries when vents open. In the ODE path, `roof_opening` is read from the `input_schedule` at the current solver time `t`. If the forcing schedule is piecewise-constant (one value per 300 s record), the solver can evaluate the derivative just before and just after a step-change in `roof_opening` at the same `t_eval` boundary, seeing two different derivative values for the same state. The adaptive solver's error estimator sees a large apparent change and tightens the step size around the discontinuity, causing a step-count spike without improving accuracy.

**Why it happens:**
Piecewise-constant input schedules are naturally discontinuous at every record boundary. The explicit path steps exactly at these boundaries so it never evaluates across them. The adaptive solver can evaluate at any time within the span and will hit the discontinuity mid-step.

**How to avoid:**
Implement the `input_schedule` to return the **left-continuous** forcing value at each schedule boundary: at time `t = t_record`, use the inputs from the record that started at `t_record` (not the next record). This is a left-limit convention. For `solve_ivp`, this means the schedule function should use `bisect_left` on the record times, ensuring a clean left-endpoint convention. Additionally, register a `solve_ivp` event for each record boundary time (or equivalently, split the integration into per-record intervals and chain them), so the solver restarts at each boundary rather than stepping across it.

**Warning signs:**
- Solver evaluation count is proportional to the number of forcing records (e.g. 288 records per 24 h × many evaluations per record boundary) rather than being driven by physical dynamics — boundary-chatter signature.
- Removing one forcing record and re-running reduces evaluation count disproportionately.
- Ventilation heat flux in the IVP reconstruction shows brief spikes at every 300 s boundary that the explicit path does not show.

**Phase to address:** Wiring phase (input_schedule construction with left-continuity convention and optional record-boundary restart).

---

### Pitfall 9: Conservation diagnostics absent from the IVP path — silent clipping never surfaces in reliability reports

**What goes wrong:**
The explicit path's `GreenhouseUnitFluxes` reports `vapour_pressure_clipping_pa`, `vapour_pressure_supersaturation_clipping_pa`, and `co2_clipping_mg_m3` as first-class fields that flow into the timeseries CSV and the `numerical_diagnostics` summary JSON block. The IVP path currently produces no equivalent diagnostics. When fluxes are "reconstructed" from the IVP trajectory (evaluating the derivative at each reported time step), the reconstruction uses the state *after* the solver has already moved past any clipping event. Clips that occur during the adaptive stepping are never recorded; the timeseries shows clean zeros for all diagnostic fields even if the underlying ODE trajectory violated conservation bounds.

**Why it happens:**
The explicit path instruments clips at each `.step()` call. The IVP path computes fluxes by post-processing the output trajectory, not by accumulating per-evaluation diagnostics during integration. There is no callback mechanism in the current IVP wrapper to accumulate per-evaluation clips.

**How to avoid:**
- If state-reparameterisation or event functions are used (Pitfall 1/2 fixes), the event detection itself provides the clip count.
- If the `max(0.0, ...)` guard is retained in `unpack_*`: add a mutable accumulator that is incremented each time the guard activates and is exposed on the `GreenhouseUnitClimateIVPResult`. Use a closure over the accumulator in the derivative function. SciPy does not prevent side effects in the derivative callback.
- At minimum: the IVP result summary JSON must emit `vapour_pressure_clipping_count: 0` (explicit zero, not absent) so reliability reports can distinguish "confirmed zero clips" from "diagnostic not instrumented."
- The acceptance rule in `docs/numerical_solvers.md` ("State clamping must not remain silent in reliability claims") applies equally to the IVP path.

**Warning signs:**
- IVP project result summary JSON has no `numerical_diagnostics` block, or the block is present but all fields are absent/null rather than zero.
- A high-humidity window that produces non-zero clips on the explicit path shows zero on the IVP path — not because clips were eliminated but because they were not counted.
- `examples/diagnose_project_clipping_stress.py` cannot compare IVP clip counts to explicit clip counts because the IVP result does not carry them.

**Phase to address:** Derivatives phase (instrumentation design), wiring phase (accumulator wiring into the result object).

---

### Pitfall 10: Silent derivative divergence over multi-day horizons — ODE and explicit agree at hour 1, differ by 3 C at hour 72

**What goes wrong:**
The explicit and IVP paths share the same forcing but compute the derivative in different code paths. Small differences — a missing `thermal_mass_air_heat_w_m2` term, a `max(0.0, ...)` guard evaluated at a slightly different state, or a CO2 dosing form mismatch — accumulate over long horizons into large trajectory offsets. A 24 h parity window may pass at `atol=0.1 C` while a 72 h multi-period window diverges by 3 C. Optuna calibration on 12 multi-day periods will then encounter an IVP trajectory that is qualitatively different from the explicit calibration reference, pulling parameters into a different region.

**Why it happens:**
Integrators amplify derivative errors linearly in time for dissipative systems. A 0.001 K/s systematic bias in the air temperature derivative produces 0.36 K/hour, 8.7 K/day drift.

**How to avoid:**
- Run the parity test on at minimum a **72 h continuous window** in addition to the 24 h smoke test. Use the same fine-step explicit as the gold standard (sub-step=60).
- Log the cumulative tendency discrepancy (`ivp_tendency - explicit_tendency` per state) during development, not just the trajectory RMSE. A systematic non-zero mean tendency discrepancy is a sign of a missing term, not numerical noise.
- When the thermal-mass and moisture-buffer nodes are added to the ODE, immediately run the 72 h drift test, because these nodes are the highest-impact source of multi-day drift (the night-time temperature RMSE halved from 6.26 → 3.44 C on HPS when the node was added).

**Warning signs:**
- 24 h parity test passes but the parity window was chosen on a daytime segment with moderate humidity — the thermal-mass effect is largest at night.
- Calibration Optuna trials on the IVP path converge to a different `thermal_mass_heat_capacity_j_m2_k` value than the explicit-path calibration, without any change in physical understanding.
- `temperature_24h_c` (the 24 h rolling-average crop state) diverges between IVP and explicit after 2–3 days — this state integrates the temperature trajectory and compounds derivative errors.

**Phase to address:** Parity phase (multi-day window test added to the parity suite), recalibration phase (drift check before starting Optuna).

---

## Technical Debt Patterns

| Shortcut | Immediate Benefit | Long-term Cost | When Acceptable |
|----------|-------------------|----------------|-----------------|
| Keep `max(0.0, ...)` in `unpack_*` without instrumentation | No code change needed | IVP clips are silent; parity tests may pass even when clips occur | Never — add instrumentation before the parity test |
| Compare IVP vs 300 s explicit (not fine-step explicit) in parity test | Easier to implement | Explicit path at 300 s already has truncation error, so the test compares two imperfect paths; hides ODE derivative errors up to ~0.2 C | Only for a smoke test, never for the acceptance criterion |
| Put CO2 setpoint controller inside ODE derivative instead of input_schedule | Simpler code | Creates closed-loop stiffness; calibrated gain is then solver-path-dependent | Never for parity work; acceptable only after IVP promotion if a continuous-control formulation is explicitly desired |
| Skip multi-day parity check | Saves test runtime | Derivative errors compound silently; calibration absorbs them | Never before promoting IVP to default |
| Run Optuna recalibration before parity test passes | Faster iteration | Parameters absorb ODE errors; explicit-path accuracy degrades | Never |
| Omit `numerical_diagnostics` from IVP result JSON | Less code | Reliability reports cannot distinguish "no clips" from "clips not counted" | Never — the existing policy requires explicit zero counts |

---

## Integration Gotchas

| Integration Point | Common Mistake | Correct Approach |
|-------------------|----------------|-----------------|
| `input_schedule` callable | Return next-record value at schedule boundary (right-continuous) | Use left-continuous convention: at `t = t_record`, return inputs from the record that **started** at `t_record` |
| `simulate_ivp` wrapper | Pass raw piecewise-constant schedule without boundary events | Chain per-record integrations or register boundary times as non-terminal events so the solver restarts cleanly |
| CO2 setpoint dosing in ODE | Pass `setpoint - state.co2` error into the derivative | Compute the dose from the forcing schedule **before** calling the ODE; pass it as a constant input for the interval |
| Thermal-mass state packing | Extend only the derivative struct, not the pack/unpack functions | All five locations must be updated atomically: state names, pack, unpack, derivative struct, derivative computation |
| Parity test fixture | Re-use the calibrated project.json parameters unchanged | Confirm ODE derivative matches fine-step explicit first; only then benchmark against measured data |
| `solve_ivp` event functions | Use `terminal=True` for condensation onset | Use `terminal=False` — restart at the boundary to continue integration rather than stopping |

---

## Performance Traps

| Trap | Symptoms | Prevention | When It Breaks |
|------|----------|------------|----------------|
| BDF/Radau on full 24 h replay without condensation events | 20k–29k function evaluations per day (documented in `docs/numerical_solvers.md`); 10–20× slower than RK45 | Keep RK45 as the default; use BDF/Radau only on targeted condensation-onset windows once events are registered | Immediately — BDF already confirmed expensive without benefit on current windows |
| Stiffness from CO2 setpoint gain inside derivative | `status=-1` (step too small), evaluation count > 20k on CO2-dosing days | Move controller to input_schedule (open-loop ODE) | When gain × capacity_m is large relative to ventilation loss rate |
| Dense output + long horizon for parity logging | Memory usage proportional to (evaluation count × state dimension); can exhaust RAM on 72 h windows | Use `t_eval` at the reporting grid only; avoid `dense_output=True` for long parity runs | At 72 h × 5000 evaluations × 9 states × 8 bytes ≈ manageable, but large if evaluation count spikes |
| Canopy equilibrium bisection inside ODE derivative | Each derivative evaluation runs 60 bisection iterations; evaluation count × 60 bisections ≈ 300k inner iterations per 24 h window | Use the existing `canopy_node_enabled=False` default for parity testing; enable canopy only when profiled | When RK45 takes > 2000 evaluations and canopy node is enabled |

---

## "Looks Done But Isn't" Checklist

- [ ] **Thermal-mass node in ODE:** State vector has 7 elements and does not include `thermal_mass_temperature_k` — verify the vector is extended to 9 elements and the parity test with `thermal_mass_node_enabled=True` passes before merging.
- [ ] **Moisture-buffer node in ODE:** Same check — `moisture_buffer_vapour_pressure_pa` absent from ODE state vector — verify extension and parity.
- [ ] **IVP clipping diagnostics in result JSON:** Verify `numerical_diagnostics` block in IVP project summary JSON contains `vapour_pressure_clipping_pa` and `co2_clipping_mg_m3` with explicit zero values, not absent keys.
- [ ] **CO2 controller form:** Verify the setpoint dosing gain is **not** evaluated against `state.co2_mg_m3` inside the `derivative` closure — it must be in the `input_schedule`.
- [ ] **Saturation term in derivative:** Verify the ODE `vapour_pressure_pa_s` computation includes a continuous excess-condensation sink term (or that an event function guards the saturation boundary) — not just the non-negative floor from `unpack_*`.
- [ ] **Parity test gold standard:** Verify the parity comparison is against a fine-step explicit run with `integration_substeps >= 60`, not the 300 s single-step explicit.
- [ ] **Multi-day parity:** Verify at least one parity test covers a 72 h window; 24 h only is insufficient for detecting thermal-mass drift.
- [ ] **Recalibration gated on parity:** Verify the Optuna run is not started until all parity tests pass with both nodes enabled.
- [ ] **Explicit path still passes tests after IVP changes:** Verify `pytest tests/` green after every derivative change — the explicit path must not be broken.
- [ ] **Left-continuity in input_schedule:** Verify that forcing schedule evaluation at a record boundary returns the value from the record whose interval **starts** at that time, not the next record.

---

## Recovery Strategies

| Pitfall | Recovery Cost | Recovery Steps |
|---------|---------------|----------------|
| Silent clip in ODE derivative discovered post-calibration | HIGH | Instrument clips in ODE derivative; re-run parity; re-run Optuna with corrected derivative; validate OOS on both paths |
| CO2 setpoint controller inside derivative — stiffness discovered | MEDIUM | Refactor to input_schedule; confirm CO2 RMSE unchanged on explicit path; re-run IVP parity on CO2-dosing windows |
| Thermal-mass node silent drop discovered after parity claimed | HIGH | Add NotImplementedError guard immediately; extend ODE state vector; re-run all parity and calibration |
| Parity test tolerance too loose — found only after promotion to default | HIGH | Revert default; tighten tolerances; identify which phase introduced the derivative error; patch derivative; re-validate |
| IVP recalibration overwrote explicit-path parameters | MEDIUM | Restore explicit-path `project.json` from git; maintain separate IVP parameter sets until both paths validated OOS |
| Saturation cap missing from ODE — IVP shows RH > 100% | MEDIUM | Add smooth excess-condensation sink term; check that high-humidity stress windows still show zero clips on corrected ODE |
| Ventilation boundary chatter discovered in solver evaluation count | LOW | Switch input_schedule to left-continuity convention; optionally split integration per record; re-check evaluation counts |

---

## Pitfall-to-Phase Mapping

| Pitfall | Prevention Phase | Verification |
|---------|------------------|--------------|
| 1 — `max(0.0, ...)` clamps fool error estimator | Derivatives | ODE unpack emits clip diagnostic; clip count zero on calibrated stress windows |
| 2 — Saturation cap absent from ODE derivative | Derivatives | `vapour_pressure_supersaturation_clipping_pa` sum matches fine-step explicit on high-humidity window |
| 3 — CO2 setpoint controller inside ODE causes stiffness | Derivatives (design) + Wiring (implementation) | Evaluation count on CO2-dosing days ≤ 2× non-dosing count; no `status=-1` |
| 4 — Thermal-mass / moisture-buffer nodes silently absent | Derivatives | NotImplementedError guard first; then parity test with both nodes enabled before merge |
| 5 — Parity test passes for wrong reasons | Parity | Gold standard is fine-step explicit (substeps=60); separate sub-tests for each node; clip counts checked |
| 6 — Recalibration overfits to IVP numerics | Recalibration | Explicit-path OOS RMSE after IVP calibration ≤ 115% of pre-IVP explicit OOS RMSE |
| 7 — Condensation onset kink causes solver chatter | Derivatives (max_step guard) + Wiring (event function) | Solver evaluation count on vent-transition windows ≤ 2000 for 24 h |
| 8 — Ventilation boundary chatter from piecewise forcing | Wiring | Evaluation count ≤ 500 × (number of forcing records) / 288 ratio |
| 9 — Clipping diagnostics absent from IVP results | Derivatives (instrumentation) + Wiring | IVP project summary JSON has `numerical_diagnostics` block with explicit clip counts |
| 10 — Derivative drift over multi-day horizon | Parity (72 h test) + Recalibration (drift check) | 72 h IVP vs fine-step explicit RMSE ≤ 3× the 24 h RMSE |

---

## Sources

- `src/greenflux/systems/greenhouse_unit_ode.py` — ODE derivative implementation, `unpack_*` clamp locations (L236–239), `_surface_condensation_kg_m2_s` kink (L184)
- `src/greenflux/systems/greenhouse_unit.py` — Explicit path saturation cap (L482), thermal-mass coupling (L360–374), moisture-buffer coupling (L445+)
- `src/greenflux/equipment/humidity.py` — `CondensationSurface.step` discrete surface-temperature integration
- `src/greenflux/analysis/greenlight_validation.py` — CO2 setpoint controller form (L577–578), sub-step loop (L556–583)
- `docs/numerical_solvers.md` — Conservation policy, stiff-method benchmarks, required refactor items
- `docs/uncertainty_and_residual_diagnostics.md` — CO2 inversion finding, thermal-mass accuracy impact
- `.planning/codebase/CONCERNS.md` — Node-asymmetry concern, calibration overfitting trap, clamping policy

---

*Pitfalls research for: GreenFlux adaptive IVP solver coupling (thermal-mass, moisture-buffer, CO2 setpoint, condensation)*
*Researched: 2026-06-15*
