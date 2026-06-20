# Phase 4: Replay and Project-Run Wiring - Research

**Researched:** 2026-06-20
**Domain:** Integration / wiring of an already-verified nine-state SciPy IVP derivative into two production entry points (GreenLight replay + `project-run` CLI), with CO2 setpoint dosing in the input-schedule closure and conservation diagnostics emitting explicit counts.
**Confidence:** HIGH (all claims verified against live source this session; this is an internal-codebase wiring phase with no external packages)

<user_constraints>
## User Constraints (from CONTEXT.md)

### Locked Decisions

- **D-01 (WIRE-02):** Extract ONE shared CO2 dosing helper; BOTH paths call it. The dose law —
  `dose = gain × (measured_setpoint_ppm − current_ppm)`, then `max(0.0, …)`, then clamp to
  `[0, capacity]` — currently inline in the explicit replay substep loop
  (`greenlight_validation.py:577-582`). Extract into a single pure helper that BOTH the explicit
  substep loop AND the IVP input-schedule closure call. **Rejected:** reimplementing the law
  inside the IVP closure (two copies that can silently diverge). The closure receives
  `(time_s, state)`; the setpoint for an interval is that interval's measured `indoor_co2_ppm`
  (piecewise-constant per record). The capacity cap is resolved the same way the explicit path
  does it (`co2_source.dose(1.0)` when no explicit cap supplied).
- **D-02 (WIRE-01):** Per-interval `solve_ivp`, forcing held constant per record interval; state
  threaded interval to interval. Mirrors the explicit substep semantics and the Phase-3 gold
  standard exactly. Use `max_step_s ≤ dt` to keep the step controller honest within an interval.
  Emit one sample at each interval end → sample-per-record cadence matches the explicit path, so
  metrics format is identical (SC-1). **Rejected:** a single continuous `solve_ivp` over the whole
  horizon with a record-lookup closure.
- **D-03 (WIRE-04):** IVP clip counts come from the real per-interval IVP accumulator. Do **not**
  read clip counts off the recomputed diagnostic `unit.step` (single re-evaluation, under-reports).
- **D-04 (WIRE-04):** `moisture_buffer_clipping_pa` needs a NEW non-negativity accumulator. State 8
  (`moisture_buffer_vapour_pressure_pa`) is not clip-tracked today. Add a moisture-buffer
  non-negativity floor + count, surfaced into `numerical_diagnostics`. Floor only at reported
  points, count the event — no clamp inside the derivative (DERIV-05 policy).
- **D-05 (WIRE-04):** Supersaturation key = honest hard-clip count (~0 on IVP). On the IVP path
  supersaturation is absorbed by the smooth relaxation sink (DERIV-03), not a hard clip, so
  `vapour_pressure_supersaturation_clipping_pa` is the actual hard-clip events (~0). Key is
  **always present** (zero is valid) and stays semantically comparable to the explicit path's
  same-named key. **Optionally** add a SEPARATE sink-integral diagnostic — but never repurpose the
  clip key to carry the sink integral. **Rejected:** reporting the sink integral under the clip key.
- **D-06 (WIRE-03):** Both buffer columns (`thermal_mass_temperature_k`,
  `moisture_buffer_vapour_pressure_pa`) written for fixed AND ivp. Blank/empty when a node is
  disabled (matching the existing absent-flux pattern). **Rejected:** IVP-only columns.

### Claude's Discretion

- The exact module home for the shared CO2 dose helper (small helper in
  `analysis/greenlight_validation.py` vs a shared `equipment`/`flows` location) — pick the one that
  keeps the layering acyclic and lets both the replay and the IVP closure import it.
- Whether the optional sink-integral diagnostic (D-05) is added now or deferred to Phase 5 — not
  required by SC-4.
- Whether the bundled `project.json` cases need explicit `thermal_mass_node_enabled` /
  `moisture_buffer_node_enabled` flags for `--solver ivp`, or whether the shipped profiles already
  enable them — verify against the SC-3 acceptance case and enable if absent.
  **RESEARCH RESOLUTION: both bundled GreenLight projects already enable both nodes (verified —
  see Environment / project.json section).** No flag changes needed for the GreenLight cases.

### Deferred Ideas (OUT OF SCOPE)

- **Dynamic cover-condensation in the ODE derivative** — OUT of Phase 4. The replay IVP path runs
  with `dynamic_condensation_enabled=False`. Bringing dynamic condensation states into the
  derivative is unverified by the Phase-3 gate; a later phase.
- **Phase 5 (CAL-01…04)** — recalibration through the IVP path, accuracy-gain measurement, and
  promotion of IVP to the recommended default (CLI default flip + docs). Out of Phase 4. The
  optional sink-integral diagnostic (D-05) is the natural feeder for the Phase-5 accuracy audit.
- **No hard cap inside the derivative; CO2 dosing stays a setpoint controller** (REQUIREMENTS
  Out-of-Scope table).
</user_constraints>

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| WIRE-01 | `simulate_greenlight_open_loop` accepts an IVP option and integrates each record interval through the adaptive solver, on both HPS and LED Bleiswijk | Verified replay signature (`greenlight_validation.py:447-482`), substep loop (`533-593`), `_sample_from_state` (`1601-1650`) and `_metrics` (`1653-1673`) shapes — Architecture Patterns §1 gives the exact reuse points |
| WIRE-02 | CO2 setpoint-tracking dosing controller runs in the IVP input-schedule closure, reproducing the explicit controller | Verified dose law lines (`577-582`), params (`co2_setpoint_gain_mg_m2_s_per_ppm`/`co2_setpoint_capacity_mg_m2_s`), cap resolution (`530-532`), closure signature `(time_s, state)` (`greenhouse_unit_ode.py:45,759,801`) — Architecture Patterns §2 |
| WIRE-03 | `project-run --solver ivp` carries full node physics and writes the two new buffer-state columns to the timeseries CSV | Verified CSV writer header/rows (`runs.py:702-763`); both buffer fields are `GreenhouseUnitState` fields (`greenhouse_unit.py:156-157`); IVP dispatch already wired (`builder.py:213-243`) — Architecture Patterns §3 |
| WIRE-04 | IVP path reports conservation/clipping diagnostics in `numerical_diagnostics` with explicit zero counts (never absent keys) | Verified the four required key names are NOT present today (key-naming gap, see Pitfall 1), IVP clip counts are dropped before reaching the aggregator (see Pitfall 2), moisture-buffer clip does not exist (D-04) — Architecture Patterns §4 |
</phase_requirements>

## Summary

This is a **pure wiring phase inside a single Python codebase** — no external packages, no new
physics. The nine-state IVP derivative (`greenhouse_unit_climate_derivatives` /
`greenhouse_unit_state_derivatives`) and its adaptive entry points
(`simulate_greenhouse_unit_climate_ivp`, `simulate_greenhouse_unit_ivp`) already exist and are
parity-gated by `tests/test_ivp_parity.py`. Phase 4 connects that verified derivative to (a) the
GreenLight replay (`simulate_greenlight_open_loop`) and (b) the `project-run` CLI, adds the CO2
setpoint controller into the IVP input-schedule closure, and makes the conservation diagnostics
emit explicit numeric counts.

The single most important finding is a **diagnostics key-naming contract gap**: SC-4 / WIRE-04
require four keys named **exactly** `vapour_pressure_clipping_pa`,
`vapour_pressure_supersaturation_clipping_pa`, `co2_clipping_mg_m3`, and
`moisture_buffer_clipping_pa` in the summary `numerical_diagnostics` block. Today the aggregator
(`runs.py:803-832`) emits differently-named keys (`vapour_pressure_clipping_event_count`,
`vapour_pressure_clipping_total_pa`, `vapour_pressure_clipping_max_pa`, …) and **no
moisture-buffer key at all**. The four bare-named keys do not currently exist in any summary. The
planner must ADD them without breaking the existing keys (an existing test asserts
`numerical_diagnostics["vapour_pressure_clipping_event_count"] == 0`).

The second structural finding is that on the IVP path the per-interval clip counts the IVP
accumulator produces (`GreenhouseUnitClimateIVPResult` / `GreenhouseUnitIVPResult`
`*_clipping_event_count` fields) are **dropped** before reaching the diagnostics aggregator:
`_greenhouse_unit_ivp_to_simulation_result` (`builder.py:257-285`) forwards only
`solver_diagnostics`, and `_greenhouse_unit_numerical_diagnostics` reads clip counts off
`record.step.fluxes` — which on the IVP path is the *recomputed* diagnostic `unit.step`, exactly
the wrong source per D-03. The wiring must thread the accumulator counts through.

**Primary recommendation:** Implement in four cohesive task groups matching the four WIRE
requirements: (1) a shared pure CO2-dose helper (D-01); (2) an IVP option on
`simulate_greenlight_open_loop` that builds a per-interval `(time_s, state)` closure calling the
helper, runs one `solve_ivp` per interval with `max_step_s = dt`, and reuses the existing
`_sample_from_state` + `_metrics` to emit identical-format metrics (D-02); (3) the two CSV columns
for both solvers (D-06); (4) the diagnostics plumbing — new moisture-buffer clip accumulator
(D-04), routing IVP accumulator counts into the result (D-03), and the four bare-named summary keys
(D-05). Keep `tests/test_ivp_parity.py` green throughout — it is the Phase-3 hard gate and must not
regress.

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| CO2 setpoint dose computation | `equations`/helper (pure scalar) | — | Pure `gain·(setpoint−current)` clamp law; per CONVENTIONS belongs with scalar physics or a small analysis-level helper — kept out of the derivative (WIRE-02 / Out-of-Scope) |
| CO2 dose application into inputs | `analysis` (replay closure) + `systems` IVP closure | — | The dose enters as `GreenhouseUnitInputs.co2_injection_mg_m2_s` in the input-schedule closure, NOT inside `_greenhouse_unit_derivative_context` (locked) |
| Per-interval IVP integration | `systems/greenhouse_unit_ode.py` → `simulators/scipy.py` | — | `simulate_greenhouse_unit_ivp` already owns pack/unpack + `solve_ivp`; replay/project-run call it |
| Replay metrics assembly | `analysis/greenlight_validation.py` | — | `_sample_from_state` + `_metrics` own the metrics-format contract; both solvers must funnel through them |
| Clip/conservation accumulation | `systems/greenhouse_unit_ode.py` (`unpack_*` / `_climate_clip_event_counts`) | `projects/runs.py` (surface to JSON) | Counts are produced in the ODE layer; runs.py only formats them into `numerical_diagnostics` |
| Timeseries CSV write | `projects/runs.py` | — | Single shared writer; gains two state columns for both solvers |

## Standard Stack

This phase introduces **no new libraries**. It wires existing internal modules. The only runtime
dependency touched is `scipy` (already present via the `simulation` extra, lazy-imported and
feature-gated per CLAUDE.md).

### Core (existing, in-repo — no install)
| Module / symbol | Location | Purpose | Why used |
|---------|----------|---------|----------|
| `simulate_greenlight_open_loop` | `analysis/greenlight_validation.py:447` | Canonical GreenLight replay entry | WIRE-01 target — gains the IVP option |
| `simulate_greenhouse_unit_ivp` | `systems/greenhouse_unit_ode.py:784` | Full-state adaptive IVP entry (climate+crop) | Replay/project-run call it per interval (D-02) |
| `simulate_greenhouse_unit_climate_ivp` | `systems/greenhouse_unit_ode.py:742` | Climate-only IVP entry (crop fixed) | Used by the parity gate; relevant background, see Pitfall 4 |
| `ScipyIVPOptions` | `simulators/scipy.py:20` | Solver options (rtol, per-state atol vector, `max_step_s`) | WIRE-01 `ivp_options`; set `max_step_s = dt` per D-02 |
| `ScipyIVPResult` | `simulators/scipy.py:48` | Wraps `solve_ivp` result; `.status` property (line 72) | SC-2: assert `status != -1` |
| `_inputs_from_record` | `analysis/greenlight_validation.py:1487` | Per-interval forcing builder (explicit path) | Reuse its *shape* for the IVP input-schedule closure |
| `_sample_from_state` | `analysis/greenlight_validation.py:1601` | Builds a `GreenLightSimulationSample` from state+inputs+**fluxes** | Reuse so IVP metrics format == fixed-step (SC-1) |
| `_metrics` | `analysis/greenlight_validation.py:1653` | `dict[str,RegressionMetrics]` over samples | The exact metrics-format contract (SC-1) |
| `run_project_greenhouse_unit_case` | `projects/runs.py:263` | project-run orchestration | WIRE-03/04 entry (CLI calls it) |
| `_write_greenhouse_unit_timeseries` | `projects/runs.py:696` | CSV writer (header 702-730, rows 731-763) | WIRE-03 — add two columns (D-06) |
| `_greenhouse_unit_numerical_diagnostics` | `projects/runs.py:803` | Diagnostics aggregator | WIRE-04 — add four bare-named keys + moisture-buffer (D-03/04/05) |
| `co2_mg_m3_to_ppm` / `co2_ppm_to_mg_m3` | `constants.py:40,44` | CO2 unit conversion | Dose law needs ppm↔mg/m³ (already used at `577-582`) |

### Alternatives Considered
| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| Per-interval `solve_ivp` (D-02) | Single continuous `solve_ivp` over the horizon | Rejected by D-02 — introduces interval-boundary forcing-discontinuity handling and diverges from the parity gate's gold standard |
| Reuse `_sample_from_state`+`_metrics` | New IVP-specific sampling/metrics | Reuse guarantees identical metrics format (SC-1); a parallel path risks silent format drift |
| Shared CO2 helper (D-01) | Reimplement dose law in the IVP closure | Rejected — two copies can silently diverge (the exact failure parity exists to prevent) |

**Installation:** none. To run the relevant code/tests, layer the extras on `uv run`:
```bash
uv run --extra dev --extra simulation --extra data python -m pytest -q tests/
```

## Package Legitimacy Audit

> Not applicable. This phase installs **no external packages**. All work is internal to the
> `greenflux` package. `scipy` (the only third-party dependency exercised) is already declared in
> `pyproject.toml` under the `simulation` extra and is unchanged by this phase.

**Packages removed due to [SLOP] verdict:** none.
**Packages flagged as suspicious [SUS]:** none.

## Architecture Patterns

### System Architecture Diagram

```text
                          WIRE-01 (replay)                         WIRE-03/04 (project-run)
                          ────────────────                         ────────────────────────
 records[] (Bleiswijk)                                   CLI: greenflux project-run --solver ivp
        │                                                          │  (cli.py:_project_run)
        ▼                                                          ▼
 simulate_greenlight_open_loop(..., ivp_options=…)        run_project_greenhouse_unit_case
        │                                                          │
        │ for each record interval [t, t+dt):                      ▼
        │   build input_schedule closure (time_s,state)    simulate_project_greenhouse_unit(solver="ivp")
        │     ├─ _inputs_from_record SHAPE (record-only)           │ (builder.py:213-243)
        │     └─ SHARED CO2 dose helper  ◄── WIRE-02 (D-01)        ▼
        │        dose = clamp(gain·(setpoint−ppm(state)))   simulate_greenhouse_unit_ivp(input_schedule)
        ▼                                                          │  (ode.py:784)
   simulate_greenhouse_unit_ivp (1 solve_ivp / interval)          │  per-interval forcing via
        │  max_step_s = dt   ◄── D-02                              │  greenhouse_unit_weather_input_schedule
        ▼                                                          ▼
   per-interval states + clip-event counts          GreenhouseUnitIVPResult(states, *_clip counts)
        │  thread state forward                                    │
        ▼                                                          ▼
   recompute fluxes via unit.step  ─► _sample_from_state   _greenhouse_unit_ivp_to_simulation_result
        │  (needs fluxes: sensor_co2, transpiration…)              │  (builder.py:257-285)
        ▼                                                          │  ⚠ today forwards ONLY solver_diagnostics
   samples[] ─► _metrics ─► GreenLightValidationResult            │     → clip counts DROPPED (Pitfall 2)
        (SAME format as fixed-step, SC-1)                          ▼
                                                          SimulationResult(records, diagnostics)
                                                                   │
                                          ┌────────────────────────┴────────────────────────┐
                                          ▼                                                  ▼
                              _write_greenhouse_unit_timeseries                _greenhouse_unit_numerical_diagnostics
                              + thermal_mass_temperature_k                     + vapour_pressure_clipping_pa
                              + moisture_buffer_vapour_pressure_pa             + vapour_pressure_supersaturation_clipping_pa
                                (both solvers, D-06)  ◄── WIRE-03              + co2_clipping_mg_m3
                                                                              + moisture_buffer_clipping_pa  ◄── WIRE-04
                                                                                (bare-named keys, D-03/04/05)
```

File-to-responsibility mapping is in the Component Responsibilities table below.

### Component Responsibilities

| Component | Responsibility | File:line (verified) |
|-----------|----------------|----------------------|
| Replay entry | Gains `ivp_options` param; branches to per-interval IVP driver | `analysis/greenlight_validation.py:447-624` |
| Explicit dose law (extract source) | `gain·(setpoint−ppm)` → `max(0,·)` → `min(·,cap)` | `analysis/greenlight_validation.py:577-582` |
| Cap resolution | `co2_source.dose(1.0).co2_flow_mg_m2_s` when no explicit cap | `analysis/greenlight_validation.py:530-532` |
| Per-interval forcing shape | `_inputs_from_record` builds `GreenhouseUnitInputs` from a record | `analysis/greenlight_validation.py:1487-1533` |
| Sample/metrics contract | `_sample_from_state` (needs fluxes) → `_metrics` | `analysis/greenlight_validation.py:1601-1673` |
| Full-state IVP entry | pack/unpack + `solve_ivp`; returns clip-event counts | `systems/greenhouse_unit_ode.py:784-824` |
| Climate-only IVP entry (parity gate) | nine climate states, crop fixed | `systems/greenhouse_unit_ode.py:742-781` |
| Input-schedule closure type | `Callable[[float, GreenhouseUnitState], GreenhouseUnitInputs]` | `systems/greenhouse_unit_ode.py:45` |
| Clip-event counter (current) | post-hoc `count_nonzero(raw_states[i] < 0)` for indices 1,2,3 | `systems/greenhouse_unit_ode.py:724-739` |
| `unpack_*` non-negativity floor | floors indices 1–3 (`max(0,·)`); indices 4-8 pass through unfloored | `systems/greenhouse_unit_ode.py:264-278` |
| Project-run solver dispatch | fixed vs ivp; ivp branch builds options w/ `max_step_s=case.dt_s` | `projects/builder.py:213-243` |
| IVP→SimulationResult conversion | recomputes diagnostic `unit.step` per point; ⚠ forwards only `solver_diagnostics` | `projects/builder.py:257-285` |
| CSV writer | header + per-record rows | `projects/runs.py:696-763` |
| Diagnostics aggregator | reads clip values off `record.step.fluxes`; emits `*_event_count`/`*_total`/`*_max` | `projects/runs.py:803-832` |
| Summary assembly | builds `numerical_diagnostics` + `solver_diagnostics` | `projects/runs.py:766-800` |
| CLI flags | `--solver`, `--ivp-method`, `--ivp-rtol`, `--ivp-atol` (default `fixed`) | `cli.py:32-35` |

### Pattern 1: WIRE-01 — Per-interval IVP replay that reuses the explicit metrics contract

**What:** Add an `ivp_options: ScipyIVPOptions | None = None` parameter to
`simulate_greenlight_open_loop`. When supplied, replace the explicit substep loop (lines 559-584)
with: build a per-interval `(time_s, state)` input-schedule closure (record-only forcing via the
`_inputs_from_record` shape + the shared CO2 helper), call `simulate_greenhouse_unit_ivp` for that
one interval (`start_s=record.time_s`, `stop_s=next_record.time_s`,
`t_eval_s=(next_record.time_s,)`, `options` with `max_step_s = dt_s`), thread `final_state`
forward, and at interval end recompute fluxes (one `unit.step` at the interval-end state, as
`_greenhouse_unit_ivp_to_simulation_result` already does) so `_sample_from_state` can be called
**unchanged**.

**When to use:** Whenever `ivp_options` is passed; the default (`None`) keeps the explicit path
byte-for-byte unchanged.

**Why fluxes are required:** `_sample_from_state` (verified `1601-1650`) reads
`fluxes.sensor_co2_mg_m3`, `fluxes.crop_transpiration_kg_m2_s`, `fluxes.crop_co2_exchange_mg_m2_s`,
`fluxes.cover_condensation_kg_m2_s`, etc. The IVP returns states only — a flux record must be
recomputed (the established pattern at `builder.py:278`: `unit.step(prev_state, inputs, dt_s, time_s)`
then take `.fluxes`). `_metrics` then produces the identical
`{air_temperature_c, relative_humidity_percent, vapour_pressure_pa, co2_ppm}` dict (verified
`1653-1673`). This is what makes SC-1 ("same format") true by construction.

```python
# Reference shape (NOT literal — planner adapts). Source: greenlight_validation.py:559-593 (explicit) +
# systems/greenhouse_unit_ode.py:784 (simulate_greenhouse_unit_ivp) + builder.py:269-283 (flux recompute)
options = replace(ivp_options, max_step_s=dt_s)         # D-02: honest step controller within interval
schedule = _ivp_input_schedule(project, record, next_record, ...)   # (time_s, state) -> GreenhouseUnitInputs
ivp = simulate_greenhouse_unit_ivp(
    unit, initial_state=state, input_schedule=schedule,
    start_s=record.time_s, stop_s=next_record.time_s,
    t_eval_s=(next_record.time_s,), options=options,
)
state = ivp.final_state
inputs = schedule(record.time_s, state)                 # interval-constant forcing for the sample
diagnostic = unit.step(state, inputs, dt_s=dt_s, time_s=record.time_s)   # fluxes for _sample_from_state
samples.append(_sample_from_state(next_record, state, inputs, diagnostic.fluxes,
                                  crop_lai=unit.crop_model.lai(state.crop)))
# accumulate ivp.vapour_pressure_clipping_event_count / co2_clipping_event_count / ... per interval
```

### Pattern 2: WIRE-02 — Shared pure CO2 dose helper called by both closures

**What:** Extract the dose law into ONE pure function. Verified explicit form
(`greenlight_validation.py:577-582`):
```python
# Source: analysis/greenlight_validation.py:577-582 (the law to extract verbatim, D-01)
dose = co2_setpoint_gain_mg_m2_s_per_ppm * (next_record.indoor_co2_ppm - co2_mg_m3_to_ppm(state.co2_mg_m3))
dose = max(0.0, dose)
if setpoint_dose_cap_mg_m2_s is not None:
    dose = min(dose, setpoint_dose_cap_mg_m2_s)
```
Proposed signature (kw-only, unit-suffixed, per CONVENTIONS):
```python
def co2_setpoint_dose_mg_m2_s(
    *,
    gain_mg_m2_s_per_ppm: float,
    setpoint_co2_ppm: float,
    current_co2_mg_m3: float,
    capacity_mg_m2_s: float | None,
) -> float:
    """Proportional CO2 dose toward a measured setpoint, floored at 0 and capped at capacity."""
    dose = gain_mg_m2_s_per_ppm * (setpoint_co2_ppm - co2_mg_m3_to_ppm(current_co2_mg_m3))
    dose = max(0.0, dose)
    if capacity_mg_m2_s is not None:
        dose = min(dose, capacity_mg_m2_s)
    return dose
```
The explicit substep loop (582) and the IVP closure both call this; the explicit path's behaviour
is unchanged because the extracted body is identical.

**Cap resolution (verified `530-532`):** when `gain > 0` and no explicit cap supplied,
`cap = project.equipment_inventory().co2_source.dose(1.0).co2_flow_mg_m2_s`. Resolve once outside
the loop (as the explicit path does) and close over it.

**Module home (Claude's discretion, D-01):** Recommended — a small pure helper in
`analysis/greenlight_validation.py` (module-private `_co2_setpoint_dose_mg_m2_s`) imported by the
IVP closure builder in the same module. Rationale: both call sites already live in this module; it
imports `co2_mg_m3_to_ppm` from `constants` (acyclic); no new cross-package edge. A `controls/` or
`equipment/` home is also acyclic-safe but adds an import edge for no benefit. **Verify against**
`tests/test_architecture.py::test_internal_import_graph_has_no_cycles` if a non-`analysis` home is
chosen.

**Closure contract (verified `greenhouse_unit_ode.py:45,759,801`):** the input schedule is
`Callable[[float, GreenhouseUnitState], GreenhouseUnitInputs]`. The IVP derivative calls
`input_schedule(time_s, state)` on **every** derivative evaluation (line 759/801). The dose
therefore uses the *live integrating* `state.co2_mg_m3` — this is the intended continuous,
open-loop-to-the-derivative behaviour (WIRE-02). The setpoint is the interval's measured
`indoor_co2_ppm` (piecewise-constant). **Do not** put the dose inside
`_greenhouse_unit_derivative_context` (locked).

### Pattern 3: WIRE-03 — Two CSV state columns for both solvers

**What:** Add `thermal_mass_temperature_k` and `moisture_buffer_vapour_pressure_pa` to the CSV
header (`runs.py:702-730`) and a matching value per row (`731-763`). Both are `GreenhouseUnitState`
fields that are `float | None` (verified `greenhouse_unit.py:156-157`). Follow the existing
absent-flux blank pattern (`value if value is not None else ""`).

```python
# Source pattern: runs.py:747 (existing None-guard convention)
state.thermal_mass_temperature_k if state.thermal_mass_temperature_k is not None else "",
state.moisture_buffer_vapour_pressure_pa if state.moisture_buffer_vapour_pressure_pa is not None else "",
```
Header columns are added for **both** solvers (writer is shared; D-06). On the IVP path with both
nodes enabled (the bundled GreenLight projects), these are populated; for a project with a node
disabled, the field is `None` → blank cell.

### Pattern 4: WIRE-04 — Four bare-named diagnostics keys, sourced correctly per solver

**What:** The summary `numerical_diagnostics` block must contain, **always present with numeric
values**: `vapour_pressure_clipping_pa`, `vapour_pressure_supersaturation_clipping_pa`,
`co2_clipping_mg_m3`, `moisture_buffer_clipping_pa`. These names do **not** exist today (see Pitfall
1). Three sub-tasks:

1. **New moisture-buffer non-negativity accumulator (D-04).** Index 8
   (`moisture_buffer_vapour_pressure_pa`) is currently passed through **unfloored** in `unpack_*`
   (verified `greenhouse_unit_ode.py:276-277`, comment explicitly states the floor is *not*
   extended to node states). D-04 asks for a non-negativity floor + count at reported points only.
   Extend `_climate_clip_event_counts` (`724-739`) to also count `raw_states[8] < 0` and add a
   `moisture_buffer_clipping_event_count` field to `GreenhouseUnitClimateIVPResult` (`77-88`) and
   `GreenhouseUnitIVPResult` (`112-122`). Floor at output only — **no clamp in the derivative**
   (DERIV-05). Note: the post-hoc counting approach (`count_nonzero(raw_states[i] < 0)`) is the
   actual mechanism in the code today — see Pitfall 3 (CONTEXT.md's "accumulator inside `unpack_*`"
   wording describes intent; the realized design counts from `ivp_result.states`).

2. **Route IVP accumulator counts into the result (D-03).** `_greenhouse_unit_ivp_to_simulation_result`
   (`builder.py:257-285`) currently passes only
   `diagnostics={"solver_diagnostics": …}`. Add the IVP clip-event counts (from the
   `GreenhouseUnitIVPResult` returned by `simulate_greenhouse_unit_ivp` at `builder.py:228-236`)
   into that diagnostics dict (e.g. a `clip_event_counts` sub-dict), so they survive to the summary.
   `_greenhouse_unit_numerical_diagnostics` must, on the IVP path, read counts from this dict rather
   than off `record.step.fluxes` (which is the recomputed diagnostic step — wrong source per D-03).

3. **Emit the four bare-named keys (D-05).** In `_greenhouse_unit_numerical_diagnostics`
   (`runs.py:803-832`) add the four keys alongside (not replacing) the existing `*_event_count` /
   `*_total` / `*_max` keys. The bare keys carry an explicit numeric value (event count or
   magnitude — pick one convention and document it; the SC text says "explicit numeric values, zero
   counts are valid", so an integer event count is the natural choice and matches the IVP
   accumulator's `*_event_count` semantics). For the fixed-step path the same keys are derived from
   the existing `record.step.fluxes.*_clipping_*` magnitudes. The supersaturation key stays the
   honest hard-clip count (~0 on IVP because the smooth sink absorbs it — D-05); do **not** put the
   sink integral under it.

```python
# Required keys (verified ABSENT today). Source contract: ROADMAP SC-4 / REQUIREMENTS WIRE-04
"vapour_pressure_clipping_pa": <int|float>,                 # always present, 0 valid
"vapour_pressure_supersaturation_clipping_pa": <int|float>, # honest hard-clip count (~0 on IVP)
"co2_clipping_mg_m3": <int|float>,
"moisture_buffer_clipping_pa": <int|float>,                 # NEW (D-04)
```

### Anti-Patterns to Avoid
- **Diverging fixed-step / IVP physics** (CLAUDE.md named anti-pattern): never reimplement the CO2
  dose law in the IVP closure (D-01). One shared helper only.
- **Dose inside the derivative:** never compute the CO2 dose inside
  `_greenhouse_unit_derivative_context`; it belongs in the input-schedule closure (WIRE-02 / locked).
- **Reading IVP clip counts off the recomputed `unit.step`:** under-reports (D-03). Source from the
  IVP accumulator.
- **Repurposing the supersaturation key for the sink integral:** breaks explicit-vs-IVP
  comparability (D-05). Use a separate optional key if the sink integral is wanted.
- **Absent diagnostic keys:** zero counts must be emitted explicitly; an absent key fails WIRE-04.
- **Mutating frozen dataclasses / module-level mutable state** (CLAUDE.md): use `dataclasses.replace`
  and the existing post-hoc count-from-`states` approach (no module globals).

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Replay metrics format | A new IVP metrics dict | `_sample_from_state` + `_metrics` (`greenlight_validation.py:1601,1653`) | Reuse guarantees SC-1 format equality; a parallel builder silently drifts |
| Per-interval forcing | A fresh inputs builder | The `_inputs_from_record` shape (`1487`) + shared CO2 helper | The replay already encodes pipe-heating, vents, screens, lighting, condensation exposure correctly |
| Adaptive integration | A manual RK loop | `simulate_greenhouse_unit_ivp` (`ode.py:784`) | Already does pack/unpack, `solve_ivp`, clip counting, state threading |
| CO2 dose | Two copies of the law | One pure helper (D-01) | The named "diverging physics" anti-pattern; parity exists to prevent this |
| Clip counting | A clamp inside the derivative | `_climate_clip_event_counts` post-hoc on `ivp_result.states` (`724`) | DERIV-05 forbids derivative clamps (C0 discontinuity stalls the step controller) |

**Key insight:** Almost every building block already exists and is tested. The risk in this phase
is *plumbing* (routing accumulator counts through three layers, adding exactly-named keys, reusing
the sample/metrics path) — not algorithm design. Favor reuse and exact-name contracts over new code.

## Runtime State Inventory

> This is a wiring/refactor phase touching the diagnostics/CSV contract. The grep-vs-runtime audit
> below covers stored/registered state the file edits do not capture.

| Category | Items Found | Action Required |
|----------|-------------|------------------|
| Stored data | **None** — no databases/datastores keyed on the changed strings. project-run writes to `projects/<id>/results/<case>/<run_id>/{timeseries.csv,summary.json}` (verified `runs.py:356-357`); these are regenerated each run, not migrated. | None — new CSV columns/JSON keys appear on next run |
| Live service config | **None** — offline simulator; no external services hold config (verified: no web/service framework per CLAUDE.md). | None |
| OS-registered state | **None** — no Task Scheduler / launchd / systemd / pm2 registrations. CLI is a console script `greenflux` (`pyproject.toml [project.scripts]`). | None |
| Secrets / env vars | **None** — no secret keys or env vars reference the changed symbols. | None |
| Build artifacts / installed packages | Editable install `.venv/` present; `greenflux` is `pip install -e`. Adding params/functions needs no reinstall (src layout, editable). No egg-info rename. | None — editable install picks up source edits |
| **Test/doc contracts (project-specific)** | `tests/test_projects.py:573` asserts `numerical_diagnostics["vapour_pressure_clipping_event_count"] == 0`; `tests/test_projects.py:568-570` assert CSV header contains `crop_transpiration_kg_m2_s`, `sensor_co2_mg_m3`, `vapour_pressure_clipping_pa`. | **Keep existing keys/columns; ADD new ones.** New CSV columns must not break the substring asserts (they check `assertIn`, so appended columns are safe). New summary keys must be additive. |

**Canonical git note:** real git lives in `.git-local` (`GIT_DIR=.git-local`); a bare `.git` is
stray/empty. Use `GIT_DIR=.git-local git …` (or the project's wrapper) for any status/commit, and
the project `Co-Authored-By` trailer on commits (CLAUDE.md / MEMORY).

## Common Pitfalls

### Pitfall 1: The four WIRE-04 key names do not exist today
**What goes wrong:** A plan that "routes the existing diagnostics to the IVP path" will satisfy
nothing — SC-4 requires keys literally named `vapour_pressure_clipping_pa`,
`vapour_pressure_supersaturation_clipping_pa`, `co2_clipping_mg_m3`, `moisture_buffer_clipping_pa`.
The current aggregator (`runs.py:821-832`) emits `vapour_pressure_clipping_event_count`,
`vapour_pressure_clipping_total_pa`, `vapour_pressure_clipping_max_pa`,
`vapour_pressure_supersaturation_clipping_event_count`, …, `co2_clipping_event_count`, … — and **no
moisture-buffer key**. The four bare names are absent (verified by grep across `src/`).
**Why it happens:** The flux *fields* on `GreenhouseUnitFluxes` ARE named
`vapour_pressure_clipping_pa` / `co2_clipping_mg_m3` / `vapour_pressure_supersaturation_clipping_pa`
(`greenhouse_unit.py:206,232,242`), so it's easy to assume the same names reach the summary — they
don't; the aggregator renames them.
**How to avoid:** Add the four bare-named summary keys explicitly. Decide the value semantics
(event count vs magnitude) and document it; keep existing keys for back-compat.
**Warning sign:** A summary JSON missing any of the four bare keys → WIRE-04 fail.

### Pitfall 2: IVP clip counts are dropped before the aggregator sees them
**What goes wrong:** `simulate_greenhouse_unit_ivp` returns clip-event counts on the result
(`ode.py:817-824`), but `_greenhouse_unit_ivp_to_simulation_result` (`builder.py:237-243,257-285`)
forwards only `{"solver_diagnostics": …}`. The counts never reach
`_greenhouse_unit_numerical_diagnostics`, which then reads off the *recomputed* `record.step.fluxes`
(the diagnostic `unit.step`, single re-evaluation) — exactly the wrong source per D-03.
**Why it happens:** The IVP→SimulationResult conversion was built for Phase 2/3 before WIRE-04
existed; it deliberately recomputes a per-point diagnostic step for the CSV flux columns, which
*looks* like a clip source but is not the integration.
**How to avoid:** Thread the `GreenhouseUnitIVPResult.*_clipping_event_count` fields into the
`diagnostics` dict in `builder.py`, and branch the aggregator on solver/availability so the IVP path
uses the accumulator counts.
**Warning sign:** IVP-path clip counts that exactly equal the fixed-step diagnostic-step counts (a
sign you're reading the recomputed step, not the integration).

### Pitfall 3: "Accumulator in `unpack_*`" vs the realized post-hoc counter
**What goes wrong:** CONTEXT.md (D-03/D-04) and Phase-2 context describe clip counts as an
"accumulator that `unpack_*` records on each interval." The **realized** Phase-2 design instead
counts events *post-hoc* from the raw `solve_ivp` output:
`_climate_clip_event_counts(raw_states)` does `count_nonzero(raw_states[i] < 0)` for indices 1,2,3
(`ode.py:724-739`), keeping `unpack_*` pure (no mutable accumulator, no module state — DERIV-05).
A plan that hunts for a mutable accumulator inside `unpack_*` will not find one.
**Why it happens:** The Phase-2 "Claude's discretion" note offered "closure-captured accumulator OR
recompute clips post-hoc at output points" — the implementers chose the post-hoc recompute.
**How to avoid:** For D-04, extend `_climate_clip_event_counts` to also count index 8 and add the
field to the two IVP result dataclasses. Match the existing post-hoc pattern, not a new accumulator.
**Warning sign:** Adding a mutable counter inside `unpack_*` would violate the "no module-level
mutable state" rule and diverge from the established pattern.

### Pitfall 4: Parity gate uses CLIMATE-ONLY IVP; production replay uses FULL-state IVP
**What goes wrong:** The Phase-3 gate (`tests/_parity_harness.py`) drives
`simulate_greenhouse_unit_climate_ivp` with a **state-independent** closure (`schedule(time_s,
_state)` ignores state; `_parity_harness.py:277`) and a **crop-fixed** gold standard, because the
climate-only IVP keeps the crop at the initial template. The production replay (WIRE-01) uses the
**full-state** `simulate_greenhouse_unit_ivp` (crop evolving) and a **state-dependent** CO2 closure
(the dose reads `state.co2_mg_m3`). These are intentionally different integrators. Confusing them —
e.g. wiring the replay to the climate-only entry, or expecting the parity harness's crop-fixed
behaviour in production — produces wrong CO2/transpiration coupling.
**Why it happens:** Both entries live in the same module with near-identical signatures.
**How to avoid:** Replay/project-run call `simulate_greenhouse_unit_ivp` (full state). The parity
gate stays on `simulate_greenhouse_unit_climate_ivp` and must remain untouched/green.
**Warning sign:** Crop pools frozen across a replay run, or the parity test changing behaviour.

### Pitfall 5: per-state `atol` vector length must match the FULL state size
**What goes wrong:** `simulate_ivp` validates an array `absolute_tolerance` against the integrated
state size (`scipy.py:143-146`). The full-state IVP vector is 9 climate states **plus** crop states
(`greenhouse_unit_state_names`), not 9. Passing a 9-length atol vector to the full-state replay/
project-run path raises a length error.
**Why it happens:** The nine-state climate count is salient; the crop dimension is easy to forget.
**How to avoid:** For the production paths, prefer scalar `atol` (CLI default `1e-9`) or build the
vector against `len(greenhouse_unit_state_names(unit))`. The 9-vector is only valid for the
climate-only entry (the parity gate).
**Warning sign:** `absolute_tolerance vector length N must match state size M` at run start.

### Pitfall 6: Keep the explicit replay path byte-for-byte unchanged
**What goes wrong:** Refactoring the explicit substep loop while extracting the CO2 helper could
shift explicit-path results, breaking the deterministic dataset-generation guarantee and the
calibration baseline (CLAUDE.md constraint; OOS CO2 RMSE 688→57 / 710→82 was earned on this path).
**How to avoid:** Extract the helper as a behaviour-preserving move (identical body), gate the IVP
branch behind `ivp_options is not None`, and confirm `tests/test_greenlight_validation.py` is
unchanged-green.
**Warning sign:** Any explicit-path metric shifting after the helper extraction.

## Code Examples

### Verifying CO2 oscillation / no `status=-1` (SC-2 observable)
```python
# Source: simulators/scipy.py:72 (ScipyIVPResult.status). Per-interval IVP returns status on each
# solve; the replay driver should surface the worst status. SC-2: assert it is never -1 on dosing windows.
assert ivp.ivp_result.status != -1   # -1 == solve_ivp integration step failed
```

### The metrics-format contract that must match (SC-1)
```python
# Source: analysis/greenlight_validation.py:1656-1673 (verified). IVP path MUST funnel through _metrics
# so the returned GreenLightValidationResult.metrics has EXACTLY these keys for both HPS and LED:
#   "air_temperature_c", "relative_humidity_percent", "vapour_pressure_pa", "co2_ppm"  (each RegressionMetrics)
```

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|--------------|--------|
| IVP carries only canopy+transpiration; nodes silently dropped | Nine-state derivative (thermal-mass + moisture-buffer + smooth sat sink + clip counts) | Phase 2 (2026-06-18) | Phase 4 can now wire the full derivative |
| No correctness gate on IVP | 24h+72h parity gate vs fine-step gold standard | Phase 3 (2026-06-19) | Phase 4 must keep this green; no accuracy claims here |
| Hard `min(vp,svp)` clip everywhere | Explicit path keeps `min()`; IVP uses smooth relaxation sink (`tau_sat_s=60`) | Phase 2 | Supersaturation key on IVP is ~0 hard-clip events (D-05) |

**Deprecated/outdated:** none introduced or removed by this phase.

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | The four WIRE-04 bare keys should carry **event counts** (vs magnitudes). SC-4 says "explicit numeric values; zero counts are valid" — "counts" implies integers; the IVP accumulator is event-count based. | Pattern 4 / Pitfall 1 | If the gate expects magnitudes, the value type is wrong (but presence + numeric + zero-valid all still hold). Planner/discuss-phase should confirm the intended value semantics. |
| A2 | The shared CO2 helper's best home is a module-private fn in `analysis/greenlight_validation.py`. | Pattern 2 | If a `controls/equipment` home is preferred for reuse, an extra import edge is added — verify acyclic via `test_architecture.py`. (Explicitly a Claude's-discretion item.) |
| A3 | The SC-3 acceptance `project-run` uses one of the bundled GreenLight projects (both nodes enabled, verified). | Environment | If a *different* project.json (e.g. `bleiswijk_tomato`) is chosen for the acceptance run and has nodes disabled, the two columns would be blank — verify the chosen case has both nodes enabled. |

## Open Questions

1. **WIRE-04 value semantics for the four bare keys (event count vs total magnitude).**
   - What we know: SC-4 requires the keys present, numeric, zero-valid; the IVP accumulator counts
     events; the explicit path has per-step magnitudes (`*_clipping_pa`).
   - What's unclear: whether the gate/consumer wants an integer event count or a summed magnitude.
   - Recommendation: emit the **event count** under the bare key (matches IVP accumulator + "counts"
     wording) and keep the existing `*_total_*`/`*_max_*` magnitude keys for detail. Flag for the
     planner to confirm (A1).

2. **Whether SC-3 acceptance is exercised against a GreenLight project or `bleiswijk_tomato`.**
   - What we know: both GreenLight projects enable both nodes; `bleiswijk_tomato` not verified here.
   - Recommendation: run SC-3 against `projects/greenlight_hps_bleiswijk` (or `_led_`), where the
     columns are populated. Verify the case's node flags if a different project is selected (A3).

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| Python | all | ✓ (assumed per repo) | 3.10–3.13 | — |
| `numpy` | core / pack-unpack | ✓ (hard dep) | ≥1.24 | — |
| `scipy` (`simulation` extra) | `solve_ivp` IVP path | ✓ declared; lazy-imported | ≥1.8 | none — IVP requires it; gate behind the extra |
| `pandas`/`xarray` (`data` extra) | loading Bleiswijk records (`load_greenlight_raw_records`) | ✓ declared | pandas≥2.0 | none for replay tests |
| `pytest` (`dev` extra) | test suite | ✓ declared | ≥7 | — |
| Bleiswijk measured dataset under `data/raw/` | WIRE-01 HPS+LED replay acceptance + parity gate | ⚠ uncommitted (local) | — | Tests that need it skip if absent (per TESTING.md "Data-dependent tests") |

**Missing dependencies with no fallback:** none structurally; `scipy` is the only hard requirement
for the IVP path and is declared.
**Missing dependencies with fallback:** the measured `data/raw/` Bleiswijk dataset is uncommitted —
data-dependent acceptance runs/tests skip (don't fail) when it's absent; state this explicitly in
the PR per CONTRIBUTING/TESTING conventions.

**Bundled project node flags (verified):**
`projects/greenlight_hps_bleiswijk/project.json` and `projects/greenlight_led_bleiswijk/project.json`
both set `thermal_mass_node_enabled: true` (line 76) and `moisture_buffer_node_enabled: true`
(line 50). → The Claude's-discretion node-flag item is resolved: no flag edits needed for the
GreenLight cases; the new CSV columns will be populated under `--solver ivp`.

## Validation Architecture

> Nyquist validation is enabled (no `workflow.nyquist_validation: false` found). Section included.

### Test Framework
| Property | Value |
|----------|-------|
| Framework | `pytest>=7` (tests are `unittest.TestCase`; pytest discovers them). Verified `pyproject.toml [tool.pytest.ini_options]` registers the `slow` marker (line 79-81). |
| Config file | `pyproject.toml` (`[tool.pytest.ini_options]`, markers only; no `conftest.py`) |
| Quick run command | `uv run --extra dev --extra simulation --extra data python -m pytest -q tests/ -m "not slow"` |
| Full suite command | `uv run --extra dev --extra simulation --extra data python -m pytest -q tests/` (includes `slow` 72 h parity) |
| Scope note | Always scope to `tests/` — bare `pytest` collects `vendor/` and fails (TESTING.md). |

### Phase Requirements → Test Map
| Req / SC | Observable signal that proves it | Test type | Automated command | File exists? |
|----------|----------------------------------|-----------|-------------------|--------------|
| SC-1 / WIRE-01 | `simulate_greenlight_open_loop(..., ivp_options=…)` returns `result.metrics` with keys `{air_temperature_c, relative_humidity_percent, vapour_pressure_pa, co2_ppm}` (same as fixed-step) on **both** HPS and LED; runs to completion | integration | `uv run --extra dev --extra simulation --extra data python -m pytest -q tests/test_greenlight_validation.py -k ivp` | ❌ Wave 0 (new test; module exists `tests/test_greenlight_validation.py`) |
| SC-2 / WIRE-02 | CO2 trajectory has no sub-300 s oscillation; `ivp.ivp_result.status != -1` on dosing windows; dose helper called by both paths gives identical explicit-path result | unit + integration | `... pytest -q tests/test_greenlight_validation.py -k "co2_setpoint or ivp_dosing"` | ❌ Wave 0 (extends existing `test_co2_setpoint_dosing_*`) |
| SC-2 (no-drift of explicit) | Explicit-path metrics unchanged after helper extraction | regression | `... pytest -q tests/test_greenlight_validation.py` (existing suite green) | ✅ exists |
| SC-3 / WIRE-03 | `project-run --solver ivp` completes; CSV header contains `thermal_mass_temperature_k` and `moisture_buffer_vapour_pressure_pa` | integration | `... pytest -q tests/test_projects.py -k "ivp and (timeseries or columns)"` | ❌ Wave 0 (extend `test_project_run_writes_results...` / `test_project_run_summary_records_ivp_solver`) |
| SC-4 / WIRE-04 | summary `numerical_diagnostics` contains all four bare keys with numeric values (zero valid) on the IVP path; IVP counts sourced from accumulator, not recomputed step | integration | `... pytest -q tests/test_projects.py -k "ivp and diagnostics"` | ❌ Wave 0 (new assertions; module exists) |
| Parity gate (must stay green) | 24 h per-state parity HPS+LED + zero-clip | gate | `... pytest -q tests/test_ivp_parity.py -m "not slow"` | ✅ exists |
| Parity gate (slow, pre-merge) | 72 h drift + convergence proof | gate | `... pytest -q tests/test_ivp_parity.py -m slow` | ✅ exists |
| Import acyclicity | shared CO2 helper home keeps graph acyclic | structural | `... pytest -q tests/test_architecture.py` | ✅ exists |

### Sampling Rate
- **Per task commit:** `uv run --extra dev --extra simulation --extra data python -m pytest -q tests/test_greenlight_validation.py tests/test_projects.py tests/test_greenhouse_unit_ode.py -m "not slow"`
- **Per wave merge:** full fast suite `... pytest -q tests/ -m "not slow"` **plus** the parity gate
  fast windows `... pytest -q tests/test_ivp_parity.py -m "not slow"`.
- **Phase gate (before `/gsd-verify-work`):** full suite including `slow`:
  `uv run --extra dev --extra simulation --extra data python -m pytest -q tests/` — the 72 h parity
  must be green before any accuracy/promotion is even discussed (it is the Phase-3 hard gate and a
  Phase-4 entry condition per CONTEXT.md).

### Sub-300 s CO2 oscillation check (SC-2 concrete assertion)
The observable for "not oscillating at sub-300 s frequency" + "no `status=-1`": run the IVP replay
on a dosing window, then assert (a) `status != -1` for every interval solve, and (b) the simulated
CO2 series (sampled per record, 300 s cadence) is monotone-or-smooth within a dosing window — e.g.
no sign-flip in consecutive first differences exceeding a tolerance that a 60-300 s limit cycle
would produce. With `max_step_s = dt` (D-02) and the dose in the input schedule (piecewise-constant
setpoint), a sub-300 s limit cycle should not appear; the assertion guards against accidental
in-derivative dosing.

### Wave 0 Gaps
- [ ] New IVP-replay metrics-format test in `tests/test_greenlight_validation.py` (SC-1, HPS+LED) —
      covers WIRE-01.
- [ ] New shared-CO2-dose-helper unit test (explicit-equivalence) + IVP dosing `status != -1` /
      no-sub-300 s-oscillation test (SC-2) — covers WIRE-02.
- [ ] Extend `tests/test_projects.py` with `--solver ivp` CSV-column assertions for
      `thermal_mass_temperature_k` / `moisture_buffer_vapour_pressure_pa` (SC-3) — covers WIRE-03.
- [ ] Extend `tests/test_projects.py` with IVP `numerical_diagnostics` four-bare-key presence +
      numeric + accumulator-sourced assertions (SC-4) — covers WIRE-04.
- [ ] Regression: confirm existing `test_project_run_writes_results...` (`vapour_pressure_clipping_event_count == 0`)
      and CSV substring asserts still pass (additive change).
- Framework install: none (pytest + extras already declared).

## Security Domain

> `security_enforcement` is not configured `false` in `.planning/config.json` (config not present);
> treat as enabled. This phase is an **offline scientific simulator** with no auth, no network, no
> session, no user-supplied untrusted input in the wired paths — the standard web ASVS surface does
> not apply.

### Applicable ASVS Categories
| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | no | offline CLI; no auth |
| V3 Session Management | no | no sessions |
| V4 Access Control | no | local filesystem only |
| V5 Input Validation | partial | CLI/project inputs already validated via `ValueError` guards (CONVENTIONS); the new `ivp_options`/dose params should validate `gain ≥ 0` (the existing replay already does, `greenlight_validation.py:487-488`) |
| V6 Cryptography | no | none |

### Known Threat Patterns for this stack
| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| Invalid numeric params (negative gain/tolerances) producing NaN/garbage states | Tampering (data integrity) | Top-of-function `ValueError` guards (existing pattern); `ScipyIVPOptions.__post_init__` already validates rtol/atol/max_step (`scipy.py:36-42`) |
| Untrusted `project.json` path | n/a (local, operator-supplied) | Out of scope; operator-trusted input |

No new external attack surface is introduced (no network, no deserialization of untrusted data, no
new dependencies).

## Sources

### Primary (HIGH confidence — verified against live source this session)
- `src/greenflux/analysis/greenlight_validation.py` (read 440-624, 1487-1673) — replay signature,
  CO2 dose law, `_inputs_from_record`, `_sample_from_state`, `_metrics`.
- `src/greenflux/systems/greenhouse_unit_ode.py` (read 76-360, 720-834) — IVP entries, closure type,
  pack/unpack, clip-event counter, result dataclasses.
- `src/greenflux/systems/greenhouse_unit.py` (grep) — node flags (122,126), node state fields
  (156-157), flux clip fields (206,232,242).
- `src/greenflux/projects/builder.py` (read 150-308) — solver dispatch, IVP→SimulationResult
  conversion, solver diagnostics.
- `src/greenflux/projects/runs.py` (read 263-392, 690-832) — orchestration, CSV writer, summary,
  diagnostics aggregator.
- `src/greenflux/simulators/scipy.py` (grep) — `ScipyIVPOptions`/`ScipyIVPResult.status`,
  atol-length validation.
- `src/greenflux/cli.py` (read 1-90) — project-run flags.
- `tests/test_ivp_parity.py`, `tests/_parity_harness.py`, `tests/test_projects.py`,
  `tests/test_greenlight_validation.py` (grep + read) — existing coverage, marker registration,
  key-name assertions, climate-only-vs-full IVP distinction.
- `pyproject.toml` (grep) — `slow` marker registration, extras.
- `projects/greenlight_{hps,led}_bleiswijk/project.json` (grep) — both nodes enabled.

### Secondary (MEDIUM confidence)
- `.planning/codebase/CONVENTIONS.md`, `TESTING.md` — repo conventions, run commands, marker scope.

### Tertiary (LOW confidence)
- none.

## Metadata

**Confidence breakdown:**
- Standard stack / integration surface: HIGH — every symbol, signature, and line referenced was
  read or grepped in the live tree this session.
- Architecture patterns / data flow: HIGH — traced end-to-end (replay → IVP → sample/metrics;
  CLI → builder → runs → CSV/summary).
- Pitfalls (key-name gap, dropped IVP counts, post-hoc-vs-accumulator, climate-vs-full IVP, atol
  length): HIGH — each verified directly against source.
- WIRE-04 value semantics (event count vs magnitude): MEDIUM — A1 flagged for confirmation.

**Research date:** 2026-06-20
**Valid until:** 2026-07-20 (stable internal codebase; re-verify line numbers if Phase 4 edits land
before planning completes — symbols are stable, exact lines may shift).
