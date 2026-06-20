# Phase 4: Replay and Project-Run Wiring - Context

**Gathered:** 2026-06-20
**Status:** Ready for planning

<domain>
## Phase Boundary

Connect the **already-parity-verified nine-state IVP derivative** (shipped in Phase 2,
gated in Phase 3) to the two production entry points, with no new physics:

1. **GreenLight replay** — `simulate_greenlight_open_loop` gains an IVP option that integrates
   the record series through the adaptive solver on both HPS and LED Bleiswijk, producing
   metrics in the **same format** as the fixed-step path (WIRE-01).
2. **CO2 setpoint dosing in the IVP input-schedule closure** — the setpoint-tracking controller
   runs in the `input_schedule` closure (continuous, open-loop to the derivative), reproducing
   the explicit controller; **never** inside `_greenhouse_unit_derivative_context` (WIRE-02).
3. **`project-run --solver ivp`** carries full node physics and writes the two new buffer-state
   columns to the timeseries CSV (WIRE-03).
4. **Conservation/clipping diagnostics on the IVP path** — `numerical_diagnostics` carries
   explicit numeric counts (zero is valid; absent keys are not) for
   `vapour_pressure_clipping_pa`, `vapour_pressure_supersaturation_clipping_pa`,
   `co2_clipping_mg_m3`, and `moisture_buffer_clipping_pa` (WIRE-04).

**This is wiring, not physics.** Physics landed in Phase 2; correctness was gated in Phase 3.
No accuracy gains or default-promotion claims belong here — those are Phase 5 (CAL-01…04).
The Phase 3 parity gate must remain green.

</domain>

<decisions>
## Implementation Decisions

### CO2 setpoint controller (WIRE-02)

- **D-01: Extract ONE shared dosing helper; both paths call it.** The dose law —
  `dose = gain × (measured_setpoint_ppm − current_ppm)`, then `max(0.0, …)`, then clamp to
  `[0, capacity]` — is currently inline in the explicit replay substep loop
  (`greenlight_validation.py:577-582`). Extract it into a single pure helper that BOTH the
  explicit substep loop AND the IVP input-schedule closure call. Single source of truth →
  the two paths structurally cannot drift. Directly extends Phase 3's D-02 ("one shared
  closure feeds both paths"). **Rejected:** reimplementing the law inside the IVP closure
  (two copies that can silently diverge — the exact failure parity exists to prevent).
- The closure receives `(time_s, state)`; the setpoint for an interval is that interval's
  measured `indoor_co2_ppm` (piecewise-constant per record, consistent with D-02 below). The
  capacity cap is resolved the same way the explicit path does it (equipment `co2_source.dose(1.0)`
  when no explicit cap is supplied).

### Replay IVP integration shape (WIRE-01)

- **D-02: Per-interval `solve_ivp`, forcing held constant per record interval.** Drive the
  adaptive solver with **one `solve_ivp` call per record interval**; weather, actuator positions,
  and CO2 setpoint/dose are piecewise-constant over the interval; state is threaded interval to
  interval. This mirrors the explicit substep semantics (forcing fixed per interval, only
  state-driven flows re-evaluate) and the **Phase 3 gold standard exactly** → cleanest parity
  story. Use `max_step_s ≤ dt` to keep the step controller honest within an interval. Emit one
  sample at each interval end → sample-per-record cadence matches the explicit path, so the
  metrics format is identical (SC-1). **Rejected:** a single continuous `solve_ivp` over the whole
  horizon with a record-lookup closure (introduces interval-boundary forcing-discontinuity
  handling and diverges from the per-interval gold standard the gate validated).

### Diagnostics & CSV completeness (WIRE-03/04)

- **D-03: IVP clip counts come from the real per-interval `unpack_*` accumulator.** Accumulate
  the clip-event counts/magnitudes that `unpack_*` records on each interval's IVP result across
  the whole replay/run. Do **not** read clip counts off the recomputed diagnostic `unit.step`
  (which is a single re-evaluation, not the integration, and would under-report). The Phase-2
  accumulator (`GreenhouseUnitClimateIVPDiagnostics` clip-event counts) is the source.
- **D-04: `moisture_buffer_clipping_pa` needs a NEW non-negativity accumulator in `unpack_*`.**
  State 8 (`moisture_buffer_vapour_pressure_pa`) is not clip-tracked today (the accumulator only
  carries vapour / co2 / local-co2 counts). Add a moisture-buffer non-negativity floor + count in
  `unpack_*`, surfaced into `numerical_diagnostics`. Floor only at reported points, count the
  event — no clamp inside the derivative (DERIV-05 policy).
- **D-05: Supersaturation key = honest hard-clip count (~0 on IVP).** On the IVP path
  supersaturation is absorbed by the smooth relaxation sink (DERIV-03), not a hard clip, so
  `vapour_pressure_supersaturation_clipping_pa` is reported as the actual hard-clip events —
  structurally ~0 because the sink prevents the floor being hit. The key is **always present**
  (zero is valid per SC-4) and stays **semantically comparable** to the explicit path's
  same-named key. **Optionally** add a SEPARATE sink-integral diagnostic (e.g.
  `saturation_sink_removed_vapour_pa`) so the sink's work stays visible — but never repurpose the
  clip key to carry the sink integral (Phase 3 documented a 20–35% mechanism mismatch; conflating
  them makes explicit-vs-IVP diagnostics non-comparable). **Rejected:** reporting the sink integral
  under the clip key.
- **D-06: Both buffer columns written for fixed AND ivp.** Add `thermal_mass_temperature_k` and
  `moisture_buffer_vapour_pressure_pa` to the shared timeseries CSV writer for both solvers, so the
  CSV schema is stable regardless of `--solver`. Blank/empty when a node is disabled (matching the
  existing absent-flux pattern). **Rejected:** IVP-only columns (solver-dependent schema is a
  footgun for any timeseries parser).

### Claude's Discretion
The user picked the recommended (parity-preserving) option on every gray area — no items were
left fully open. Researcher/planner discretion on mechanics that don't affect parity:
- The exact module home for the shared CO2 dose helper (e.g. a small helper in
  `analysis/greenlight_validation.py` vs a shared `equipment`/`flows` location) — pick the one that
  keeps the layering acyclic and lets both the replay and the IVP closure import it.
- Whether the optional sink-integral diagnostic (D-05) is added now or deferred to Phase 5's
  accuracy-gain measurement — it is not required by SC-4.
- Whether the bundled `project.json` cases need explicit `thermal_mass_node_enabled` /
  `moisture_buffer_node_enabled` flags set for `--solver ivp` to exercise the new columns
  meaningfully, or whether the shipped calibration profiles already enable them — verify against
  the case used for the SC-3 acceptance run and enable if absent.

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Requirements & roadmap
- `.planning/ROADMAP.md` §"Phase 4: Replay and Project-Run Wiring" — goal + 4 success criteria
  (metrics-format parity on HPS+LED; CO2 controller in the input-schedule closure with no
  sub-300 s oscillation and no `status=-1`; CSV buffer columns; the four explicit
  `numerical_diagnostics` keys).
- `.planning/REQUIREMENTS.md` — WIRE-01…WIRE-04 (Path Wiring section); Out-of-Scope table
  (no hard cap inside the derivative; CO2 dosing stays a setpoint controller, not a constant rate).
- `.planning/PROJECT.md` — Core Value (parity-verified physics); Constraints (explicit path stays
  functional/deterministic; correctness bar — parity gate stays green).

### Code to wire
- `src/greenflux/analysis/greenlight_validation.py` — `simulate_greenlight_open_loop`
  (signature ~447-482; CO2 dosing inline at **577-582**; substep semantics mirrored by the IVP
  driver at **549-584**). `_inputs_from_record` builds per-interval forcing — reuse its shape to
  build the IVP input-schedule closure. `co2_setpoint_gain_mg_m2_s_per_ppm` /
  `co2_setpoint_capacity_mg_m2_s` are the existing controller params.
- `src/greenflux/projects/builder.py` — `run_project_greenhouse_unit_case` (solver dispatch
  **213-243**); the IVP branch already calls `simulate_greenhouse_unit_ivp` and
  `_greenhouse_unit_ivp_to_simulation_result` (**257-285**, where the per-point diagnostic
  `unit.step` is recomputed — note D-03: this is NOT the clip source).
- `src/greenflux/projects/runs.py` — timeseries CSV writer (header **702-730**, rows **731-763**;
  add the two buffer columns here, D-06); `_greenhouse_unit_numerical_diagnostics` (**803-831**,
  currently reads clip counts off `record.step.fluxes` — must be sourced from the IVP accumulator
  per D-03/D-04 for the IVP path) and the summary assembly (**774-797**,
  `numerical_diagnostics` + `solver_diagnostics`).
- `src/greenflux/systems/greenhouse_unit_ode.py` — `simulate_greenhouse_unit_ivp` (the IVP entry
  consumed by both the replay and project-run); `pack_*`/`unpack_*` (**211-360**) and the
  `GreenhouseUnitClimateIVPDiagnostics` clip-event counts (**83-122**) — add the moisture-buffer
  clip accumulator here (D-04); `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES` (state-8 name at **42**).
- `src/greenflux/simulators/scipy.py` — `simulate_ivp` / `ScipyIVPOptions` (per-state `atol`
  vector; `max_step_s`).
- `src/greenflux/cli.py` — `project-run` flags (**32-35**): `--solver fixed|ivp`, `--ivp-method`,
  `--ivp-rtol`, `--ivp-atol`. (Default stays `fixed` — promotion is Phase 5 / CAL-04.)

### Conventions & prior context
- `.planning/codebase/CONVENTIONS.md` — frozen dataclasses, kw-only flux fns, unit-suffixed names,
  no silent `max(0.0,…)`, `*_clipping_*` diagnostics, absolute `greenflux.` imports, acyclic layering.
- `.planning/codebase/TESTING.md` — test suite conventions; how to add/mark tests.
- `.planning/phases/03-parity-harness/03-CONTEXT.md` — D-02 "one shared closure feeds both paths"
  (the principle D-01/D-02 here extend); the climate-only-IVP / crop-fixed finding; the parity gate
  this phase must keep green.
- `.planning/phases/02-nine-state-derivative-extension/02-CONTEXT.md` — the nine-state derivative,
  `tau_sat_s=60` smooth sink, clip accumulator, seeding states 7–8.

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- **Existing CO2 dosing law** (`greenlight_validation.py:577-582`) — the exact controller to
  extract into the shared helper (D-01); already validated on the explicit path (688→57 / 710→82
  OOS CO2 RMSE).
- **`simulate_greenhouse_unit_ivp`** + `ScipyIVPOptions` — the IVP entry both the replay and
  project-run call; per-state `atol` vector and `max_step_s` already supported.
- **`_greenhouse_unit_ivp_to_simulation_result`** (`builder.py:257-285`) — already converts an IVP
  states tuple into the `SimulationResult` shape the CSV/summary writers consume. The replay's IVP
  option can reuse this conversion pattern (or its `_sample_from_state` analog) so metrics format
  matches the fixed-step path (SC-1).
- **`_greenhouse_unit_numerical_diagnostics`** (`runs.py:803-831`) — the diagnostics aggregator to
  extend with `moisture_buffer_clipping_pa` and to re-source from the IVP accumulator on the IVP path.
- **Phase-2 clip-event accumulator** (`GreenhouseUnitClimateIVPDiagnostics`,
  `greenhouse_unit_ode.py:83-122`) — the real clip source for the IVP path (D-03); add the
  moisture-buffer count alongside the existing vapour/co2/local-co2 counts.

### Established Patterns
- Two integration paths share the same physics by design; this phase institutionalizes that on the
  production entry points (replay + project-run), guarded by the "diverging fixed-step/IVP physics"
  anti-pattern from CLAUDE.md.
- Forcing is piecewise-constant per record interval; only state-driven flows re-evaluate per
  sub-step — the IVP driver preserves this (D-02).
- Conservation surfaced as named `*_clipping_*` fields; zero counts are explicit, never absent
  (DERIV-05 / WIRE-04). CSV blanks for absent fluxes is the existing convention (D-06).

### Integration Points
- **Replay → IVP:** a new IVP option on `simulate_greenlight_open_loop` builds a per-interval
  input-schedule closure (reusing `_inputs_from_record`'s shape + the shared CO2 helper) and calls
  `simulate_greenhouse_unit_ivp` per interval, threading state forward.
- **project-run → diagnostics:** the IVP branch's clip counts route from the per-interval `unpack_*`
  accumulator into `numerical_diagnostics`, not from the recomputed diagnostic `unit.step`.
- **CSV writer:** single shared writer in `runs.py` gains two columns for both solvers.

</code_context>

<specifics>
## Specific Ideas

- The replay IVP gold standard / forcing semantics must match Phase 3's: **forcing constant per
  record interval, per-interval `solve_ivp`** — so the replay's IVP path is consistent with the
  validated parity harness, not a new integration shape.
- The CO2 controller is the ONE place most at risk of silent divergence — keep it as a single
  shared helper, never two copies (D-01).
- `numerical_diagnostics` keys are a contract: all four required keys present with numeric values
  on the IVP path, zero valid, absent never (WIRE-04). The supersaturation key stays an honest
  hard-clip count, not the sink integral (D-05).

</specifics>

<deferred>
## Deferred Ideas

- **Dynamic cover-condensation in the ODE derivative** — explicitly OUT of Phase 4 (user decision).
  Phase 4 wires only the parity-verified nine-state physics; the replay IVP path runs with
  `dynamic_condensation_enabled=False`. Bringing the dynamic condensation states into the derivative
  is unverified by the Phase-3 gate and would need its own parity check first — a later phase /
  milestone, not this wiring phase.
- **Phase 5 (CAL-01…04)** — recalibration through the IVP path, adaptive-accuracy-gain measurement
  (venting-needle / supersaturation reduction), and promotion of IVP to the recommended default
  (CLI default flip + docs). Out of Phase 4; gated on the parity suite staying green. The optional
  sink-integral diagnostic (D-05) is the natural feeder for the Phase-5 accuracy audit.

</deferred>

---

*Phase: 4-Replay and Project-Run Wiring*
*Context gathered: 2026-06-20*
