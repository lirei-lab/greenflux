---
phase: 04-replay-and-project-run-wiring
verified: 2026-06-20T00:00:00Z
status: passed
score: 4/4 must-haves verified
overrides_applied: 0
re_verification:
  previous_status: none
gaps: []
---

# Phase 4: Replay and Project-Run Wiring Verification Report

**Phase Goal:** The verified IVP derivative is connected to the canonical GreenLight replay path and the project-run CLI, with CO2 setpoint dosing in the input-schedule closure and conservation diagnostics emitting explicit counts.
**Verified:** 2026-06-20
**Status:** passed
**Re-verification:** No — initial verification

## Goal Achievement

This is a *wiring* phase (no new physics; physics landed Phase 2, gated Phase 3). The
goal-backward question is: do the two production entry points (GreenLight replay and
`project-run`) actually drive the parity-verified nine-state IVP derivative, with the CO2
controller in the input schedule (never the derivative) and the four conservation-diagnostic
keys always emitted? Every claim below is checked against source, not SUMMARY narrative.

### Observable Truths (ROADMAP Success Criteria = WIRE-01..04)

| # | Truth | Status | Evidence |
| --- | ----- | ------ | -------- |
| 1 (WIRE-01) | `simulate_greenlight_open_loop(..., ivp_options=ScipyIVPOptions(...))` runs to completion on HPS+LED and produces metrics in the same format as the fixed-step path | ✓ VERIFIED | `greenlight_validation.py:514` adds `ivp_options` param; `:636-644` per-interval `simulate_greenhouse_unit_ivp` (FULL state) with `max_step_s=dt_s`, `t_eval_s=(next_record.time_s,)` (one sample/record, D-02); `:668-678` funnels interval-end state through the shared `_sample_from_state`→`_metrics`. Test `test_ivp_metrics_format_matches_fixed_step_hps_and_led` asserts `set(ivp.metrics)==set(fixed.metrics)==expected_keys` for HPS and LED (PASS). |
| 2 (WIRE-02) | CO2 setpoint controller runs in the `input_schedule` closure (never inside `_greenhouse_unit_derivative_context`); no sub-300 s oscillation; no `status=-1` on dosing windows | ✓ VERIFIED | Single dose helper `_co2_setpoint_dose_mg_m2_s` (`greenlight_validation.py:458-476`) is the only dose computation; called only from the `_interval_inputs` closure (`:620-626`), which is passed as `input_schedule=_interval_inputs` (`:639`). The derivative (`greenhouse_unit_ode.py:607`) only *reads* `inputs.co2_injection_mg_m2_s` — it never computes the dose. Tests `test_ivp_dosing_window_no_status_failure_and_no_sub300s_oscillation` (asserts `-1 not in ivp_solve_statuses` and no sub-300 s sign-flip), `test_ivp_closure_uses_shared_dose_helper_in_input_schedule`, `test_ivp_uses_full_state_entry_not_climate_only` (PASS). |
| 3 (WIRE-03) | `project-run --solver ivp` completes and writes `thermal_mass_temperature_k` + `moisture_buffer_vapour_pressure_pa` CSV columns alongside existing climate states | ✓ VERIFIED | Shared writer `runs.py:_write_greenhouse_unit_timeseries` header `:729-730`, None-guarded rows `:764-765` — both solvers (D-06). Test `test_project_run_ivp_writes_buffer_columns` runs an actual IVP project run with both nodes enabled (`_project_with_buffer_nodes()`), asserts both columns in the header AND non-blank populated cells (`thermal>0`). `test_project_run_fixed_writes_buffer_columns` confirms the schema is solver-independent (PASS). |
| 4 (WIRE-04) | Summary `numerical_diagnostics` contains `vapour_pressure_clipping_pa`, `vapour_pressure_supersaturation_clipping_pa`, `co2_clipping_mg_m3`, `moisture_buffer_clipping_pa` with explicit numeric values (zero valid, absent never) | ✓ VERIFIED | All four keys returned unconditionally in `runs.py:862-867`. IVP path sources from the per-interval accumulator (`result.diagnostics["clip_event_counts"]`, `:838-842`, D-03) threaded in `builder.py:247-251`; fixed path derives from fluxes with explicit `0` for moisture-buffer (`:844-848`). Supersaturation key is the honest hard-clip event count (`:865`), never the relaxation-sink integral (D-05). Tests `test_project_run_summary_records_ivp_solver` and `test_project_run_summary_emits_four_bare_keys_on_fixed_solver` assert all four keys present, `int`, `>=0`, and that IVP bare counts equal the accumulator counts (PASS). |

**Score:** 4/4 truths verified

### Parity Bar (CLAUDE.md correctness gate)

| Check | Status | Evidence |
| ----- | ------ | -------- |
| No silent `max(0.0,…)` guard in the IVP derivative | ✓ VERIFIED | All `max(0.0,…)` in `greenhouse_unit_ode.py` are in `unpack_*` at the reported output point (`:269-283`), or physical quantities (irradiance `:456`, ppm `:465`), or surface condensation flow (`:208`) — none clamp a state inside a derivative function. Index 8 floor (`:283`) is paired with a post-hoc `count_nonzero` (`:748`), so the clip event is surfaced, not silent. Index 7 (a temperature) correctly stays unfloored (`:282`). |
| Supersaturation handled by smooth sink (DERIV-03), not hard `min()` | ✓ VERIFIED | `greenhouse_unit_ode.py:598-599` subtracts `saturation_relaxation_flux(vp, svp, tau_sat_s)` — C0-continuous, no hard `min(vp, svp)` on state. |
| No tendency term added without a surfaced flux | ✓ VERIFIED | Moisture-buffer / thermal-mass tendencies were added in Phase 2; this phase adds only the clip-count field + diagnostics routing. The new `moisture_buffer_clipping_event_count` is surfaced on both IVP result dataclasses (`:90`, `:125`) and routed to the summary key. |
| Fixed-step and IVP physics do not diverge (CO2 controller) | ✓ VERIFIED | One `_co2_setpoint_dose_mg_m2_s` helper + one `_interval_inputs` closure feed BOTH the explicit substep loop (`:665`) and the IVP solver (`:639`) — structurally a single source; the paths cannot drift. |
| Phase-3 parity gate stays green | ✓ VERIFIED | `tests/test_ivp_parity.py` included in the run below — green. |

### Required Artifacts

| Artifact | Expected | Status | Details |
| -------- | -------- | ------ | ------- |
| `src/greenflux/analysis/greenlight_validation.py` | shared dose helper + `ivp_options` per-interval driver + input-schedule closure | ✓ VERIFIED | `_co2_setpoint_dose_mg_m2_s` (`:458`), `ivp_options` (`:514`), `_interval_inputs` closure (`:601`), IVP branch (`:629-654`), statuses+clips surfaced on result (`:707-711`). Wired + data flowing. |
| `src/greenflux/systems/greenhouse_unit_ode.py` | moisture-buffer clip count field + index-8 floor + 4-tuple counter | ✓ VERIFIED | `moisture_buffer_clipping_event_count` field on both IVP results (`:90`,`:125`); `_climate_clip_event_counts` 4-tuple with `count_nonzero(raw_states[8]<0.0)` (`:730-748`); unpack floor `max(0.0, values[8])` (`:283`). |
| `src/greenflux/projects/builder.py` | thread IVP clip counts into `SimulationResult.diagnostics` | ✓ VERIFIED | `clip_event_counts` sub-dict (`:247-251`) carrying all four counts incl. moisture_buffer. |
| `src/greenflux/projects/runs.py` | 2 CSV buffer columns (both solvers) + 4 bare diagnostics keys per solver | ✓ VERIFIED | CSV header/rows (`:729-730`,`:764-765`); four bare keys (`:862-867`) sourced per solver (`:838-848`). |

### Key Link Verification

| From | To | Via | Status |
| ---- | -- | --- | ------ |
| IVP replay branch | `simulate_greenhouse_unit_ivp` (full state) | `input_schedule=_interval_inputs`, `max_step_s=dt_s` | ✓ WIRED (`greenlight_validation.py:636-644`) |
| input-schedule closure | `_co2_setpoint_dose_mg_m2_s` | dose from live `state.co2_mg_m3` + interval setpoint | ✓ WIRED (`:620-626`) |
| `GreenhouseUnitIVPResult.*_clipping_event_count` | `SimulationResult.diagnostics["clip_event_counts"]` | builder dict thread | ✓ WIRED (`builder.py:247-251`) |
| `clip_event_counts` | four bare `numerical_diagnostics` keys | branch on sub-dict presence | ✓ WIRED (`runs.py:838-867`) |
| IVP result | `_sample_from_state`→`_metrics` | one diagnostic `unit.step` per interval | ✓ WIRED (`greenlight_validation.py:651-675`) |

### Data-Flow Trace (Level 4)

| Artifact | Data | Source | Real Data | Status |
| -------- | ---- | ------ | --------- | ------ |
| CSV buffer columns | `thermal_mass_temperature_k`, `moisture_buffer_vapour_pressure_pa` | threaded `state` from the IVP integration | Yes — test asserts populated non-blank cells `>0` on a real IVP run | ✓ FLOWING |
| four diagnostics keys (IVP) | clip event counts | per-interval `unpack_*` accumulator (not recomputed step) | Yes — test asserts bare key == accumulator count | ✓ FLOWING |

### Behavioral Spot-Checks / Test Execution

Ran (non-slow): `tests/test_greenlight_validation.py tests/test_greenhouse_unit_ode.py tests/test_projects.py tests/test_ivp_parity.py tests/test_architecture.py`

| Behavior | Result | Status |
| -------- | ------ | ------ |
| Full targeted phase suite (incl. parity gate + acyclic-imports) | **94 passed, 5 deselected (slow)**, exit 0, 188 s | ✓ PASS |

(Context note confirms the broader suite is also green: 462 passed, 1 skipped. `vendor/energydatamodel/tests/` collection errors are out of scope and ignored per the brief.)

### Requirements Coverage

| Requirement | Source Plan | Description | Status | Evidence |
| ----------- | ----------- | ----------- | ------ | -------- |
| WIRE-01 | 04-03 | IVP option on `simulate_greenlight_open_loop`, HPS+LED, same metrics format | ✓ SATISFIED | Truth 1 |
| WIRE-02 | 04-01, 04-03 | CO2 setpoint controller in input-schedule closure, reproducing explicit controller | ✓ SATISFIED | Truth 2 |
| WIRE-03 | 04-04 | `project-run --solver ivp` writes the two buffer-state CSV columns | ✓ SATISFIED | Truth 3 |
| WIRE-04 | 04-02, 04-04 | IVP conservation diagnostics with explicit zero counts (never absent) | ✓ SATISFIED | Truth 4 |

No orphaned requirements: REQUIREMENTS.md maps exactly WIRE-01..04 to Phase 4, all claimed by plans.

### Anti-Patterns Found

| File | Pattern | Severity | Impact |
| ---- | ------- | -------- | ------ |
| (touched source) | TBD/FIXME/XXX/HACK/PLACEHOLDER debt markers | — | None found |

The `max(0.0,…)` occurrences in the touched files were each inspected: all are either output-point
floors paired with a surfaced clip count, physical-quantity guards, or the controller-output floor on
an INPUT (the dose helper) — none is a silent state-derivative clamp. No anti-patterns flagged.

### Human Verification Required

None. All four success criteria are codebase-observable and asserted by passing automated tests
(metrics-format equality, status!=-1, no sub-300 s oscillation, CSV column population, four-key
presence + accumulator-sourcing). No visual/real-time/external-service behavior is in scope for this
wiring phase.

### Gaps Summary

No gaps. All four WIRE requirements are implemented, wired, and data-flowing in the codebase, with
the parity bar structurally preserved (single shared CO2 dose source; smooth supersaturation sink;
post-hoc clip counts; no silent derivative clamps). The full targeted suite including the Phase-3
parity gate is green.

---

_Verified: 2026-06-20_
_Verifier: Claude (gsd-verifier)_
