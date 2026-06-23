---
gsd_state_version: 1.0
milestone: v1.0
milestone_name: milestone
status: executing
stopped_at: Phase 05 Plan 02 complete (CAL-02 drift gate PASSED HPS+LED within 115%, max ratio 1.0027; human-approved go/no-go) — Plan 05-03 recalibration unblocked
last_updated: "2026-06-23T00:00:00.000Z"
last_activity: 2026-06-23 -- Finalized 05-02 (drift gate approved; SUMMARY written); next is 05-03 staged Optuna
progress:
  total_phases: 5
  completed_phases: 4
  total_plans: 18
  completed_plans: 15
  percent: 83
---

# Project State

## Project Reference

See: .planning/PROJECT.md (updated 2026-06-15)

**Core value:** The IVP/ODE path reproduces the explicit-step physics correctly (parity-verified) so the adaptive solver delivers validated climate accuracy without fixed-step artifacts
**Current focus:** Phase 05 — Recalibration and Promotion

## Current Position

Phase: 05 (Recalibration and Promotion) — EXECUTING
Plan: 3 of 5
Status: Executing Phase 05 — Plan 02 complete (drift gate PASSED + human-approved); Plan 03 (staged Optuna) unblocked
Last activity: 2026-06-23 -- Finalized 05-02 (CAL-02 drift gate approved; HPS+LED within 115%, max ratio 1.0027)

Progress: [████░░░░░░] 40% (2 of 5 phase-5 plans complete; Plan 03 recalibration unblocked)

## Performance Metrics

**Velocity:**

- Total plans completed: 6
- Average duration: -
- Total execution time: 0 hours

**By Phase:**

| Phase | Plans | Total | Avg/Plan |
|-------|-------|-------|----------|
| 01 | 2 | - | - |
| 02 | 4 | - | - |

**Recent Trend:**

- Last 5 plans: none yet
- Trend: -

*Updated after each plan completion*
| Phase 01 P01 | 2 | 2 tasks | 2 files |
| Phase 01 P02 | 1m 50s | 2 tasks | 2 files |
| Phase 02 P01 | 10 min | 1 tasks | 3 files |
| Phase 02 P02 | 8 min | 2 tasks | 1 files |
| Phase 02 P03 | 22 min | 3 tasks | 1 files |
| Phase 02 P04 | 12 min | 2 tasks | 1 files |
| Phase 03 P01 | ~3h | 3 tasks | 2 files |
| Phase 03 P02 | ~20 min | 3 tasks | 1 files |
| Phase 03 P03 | ~1h | 2 tasks | 2 files |
| Phase 04 P01 | ~10 min | 1 tasks | 2 files |
| Phase 04 P02 | ~12 min | 1 tasks | 2 files |
| Phase 04 P03 | ~25 min | 1 tasks | 2 files |
| Phase 04 P04 | ~9 min | 2 tasks | 3 files |
| Phase 05 P01 | ~35 min | 3 tasks | 9 files |
| Phase 05 P02 | ~5 min | 2 tasks | 4 files |

## Accumulated Context

### Decisions

Decisions are logged in PROJECT.md Key Decisions table.
Recent decisions affecting current work:

- Roadmap: Build order is locked by hard correctness gates — Phase 3 parity test gates Phases 4 and 5; recalibration (Phase 5) must not start until parity passes
- Roadmap: Five-location atomic commit required for Phase 2 to prevent transient vector-length mismatch
- Prior session: CO2 setpoint dosing stays in `input_schedule` closure, never inside ODE derivative (closed-loop stiffness risk)
- Prior session: Saturation cap in ODE must be smooth relaxation sink (`tau_sat_s=60`), not hard `min(vp, svp(T))`
- [Phase ?]: SOLV-01: absolute_tolerance widened in place to float | NDArray; element-wise validation in __post_init__, array-length check at simulate_ivp y0 site
- [Phase ?]: SOLV-02: fail-fast NotImplementedError guard (_reject_unsupported_ivp_nodes) at top of both IVP entry points; names node and directs to --solver fixed; no soft escape hatch
- [Phase 3 / PAR-04, user decision 2026-06-19]: the locked 5% smooth-sink-vs-hard-clip integral match is NOT physically achievable — the two mechanisms differ ~20-30% at tau_sat_s=60. PAR-04 now gates RH<=1.02 (hard) + integral within 35% (SINK_CLIP_REL_TOL). Tightening requires lowering tau_sat_s (Phase 5 calibration) and re-validating.
- [Phase 3 finding]: the parity gold standard MUST hold the crop fixed (climate-only) to match the climate-only IVP; full unit.step evolves the crop and diverges CO2/vapour ~285/29 over 24h. See tests/_parity_harness.py _climate_stepper.
- [Phase 4 / 04-01, WIRE-02 / D-01]: the CO2 setpoint-dose law is now a single in-module pure helper `_co2_setpoint_dose_mg_m2_s` in greenlight_validation.py; the explicit replay loop calls it and the Wave-2 IVP closure (04-03) MUST import the same symbol — never reimplement the law (diverging-physics anti-pattern). The helper's `max(0.0,…)` is a controller-output floor on an INPUT, not a derivative clip.
- [Phase 4 / 04-02, WIRE-04 / D-04]: `moisture_buffer_clipping_event_count` (default 0) is now on `GreenhouseUnitClimateIVPResult` and `GreenhouseUnitIVPResult`; `_climate_clip_event_counts` returns a 4-tuple counting `raw_states[8] < 0` post-hoc; `unpack_greenhouse_unit_climate_state` floors index 8 at output (index 7 temperature stays unfloored). Plan 04-04 routes this field into the `moisture_buffer_clipping_pa` summary key. Post-hoc only — no derivative clamp, no mutable accumulator (DERIV-05).
- [Phase 4 / 04-04, WIRE-03 / WIRE-04 / D-03 / D-05 / D-06]: `project-run` now writes `thermal_mass_temperature_k` + `moisture_buffer_vapour_pressure_pa` CSV columns for BOTH solvers (shared writer, None-guarded blank when a node is disabled). The summary `numerical_diagnostics` always emits the four bare keys `vapour_pressure_clipping_pa`, `vapour_pressure_supersaturation_clipping_pa`, `co2_clipping_mg_m3`, `moisture_buffer_clipping_pa` as integer clip-event counts (zero valid, absent never). IVP counts are threaded from the per-interval accumulator into `SimulationResult.diagnostics['clip_event_counts']` (D-03) and the aggregator branches on its presence; fixed path derives from `record.step.fluxes` with `moisture_buffer_clipping_pa = 0`. The supersaturation bare key is the honest hard-clip count (~0 on IVP), never the sink integral (D-05). Existing `*_event_count`/`*_total`/`*_max` keys preserved. Phase 04 complete.
- [Phase 5 / 05-01, CAL-01..04]: One `ivp_options: ScipyIVPOptions | None = None` knob (default None = explicit, byte-stable) is now threaded through `validate_greenlight_periods` and the staged-Optuna chain (`calibrate_greenlight_multi_period` → `_optuna_objective`/`_evaluate_parameters`) straight into the `simulate_greenlight_open_loop` seam — never fork the loop. `greenlight_ivp_drift_check`/`GreenLightIVPDriftCheck` (CAL-02) compute a `within_115pct` gate (`IVP_DRIFT_RMSE_REL_TOL=1.15`) over two replay passes on the same OOS split (period[0] in-sample, period[1:] OOS), reading reported `metrics[var].rmse` only (no new `max(0.0,…)`). `ScipyIVPOptions` is a type-only import in the analysis modules; scipy/optuna stay lazy. Two strict-xfail scaffolds (CLI default-is-`ivp`, audit `needle_reduction`/`ringing_reduction` keys) assert the FUTURE state and auto-convert at the 05-05 / 05-04 flips. `examples/measure_ivp_trial_cost.py` sizes the Optuna budget (~4.3 s for a 600-record/2-period smoke run; measure a real ≥12-period trial before 05-03).
- [Phase 5 / 05-02, CAL-02 — GATE PASSED, human-approved 2026-06-23]: the pre-recalibration drift gate is GREEN on BOTH installations. `outputs/calibration/ivp_drift_check.json` (committed) shows per-variable IVP/explicit OOS RMSE ratios of ~0.994–1.003 (max 1.0027, LED relative humidity), so `within_115pct` is true for HPS and LED — Assumption A1 confirmed, no systematic derivative bias. `examples/run_ivp_drift_check.py` drives the Plan-05-01 `greenlight_ivp_drift_check` (RK45, rtol 1e-6/atol 1e-9, period 1.0 d, stride 8.0 d, ≤14 periods) reading existing `measured_replay` params immutably (explicit baseline untouched, T-05-02-02 intact); exit 0 iff both pass. `tests/test_greenlight_drift.py` asserts the artifact's gate (skips if absent). This gate is the HARD go/no-go for Plan 05-03 — staged Optuna recalibration is now UNBLOCKED.
- [Phase 4 / 04-03, WIRE-01 / WIRE-02 / D-01 / D-02]: `simulate_greenlight_open_loop(..., ivp_options=ScipyIVPOptions(...))` now runs a per-interval full-state `simulate_greenhouse_unit_ivp` (one `solve_ivp` per record, `max_step_s=dt_s`); `ivp_options=None` keeps the explicit dataset generator byte-for-byte unchanged. Both paths share ONE `_interval_inputs(time_s, state)` closure that calls `_co2_setpoint_dose_mg_m2_s` — CO2 controller in the input schedule, never in the derivative. Interval-end state is funnelled through one diagnostic `unit.step` -> `_sample_from_state` -> `_metrics` so metrics format is identical (SC-1). Per-interval `solve_ivp` statuses + four accumulated clip counts surfaced as default-valued fields on `GreenLightValidationResult` (SC-2 reads `ivp_solve_statuses`). Used scalar `atol` on the full path (Pitfall 5); full-state entry not climate-only (Pitfall 4).

### Pending Todos

None yet.

### Blockers/Concerns

- RESOLVED (03-01): smooth 24 h/72 h + high-humidity windows pinned for HPS and LED in `tests/_parity_harness.py` PINNED_WINDOWS, confirmed clip-free + parity-tight at dt=1
- NOTE (03-01): the parity gold standard must hold the crop FIXED (climate-only) to match the climate-only IVP; using full `unit.step` diverges CO2/vapour. See `_climate_stepper`.
- Phase 5 IVP trial cost: estimated 5–15 s/trial; confirm before setting Optuna trial budget

## Deferred Items

| Category | Item | Status | Deferred At |
|----------|------|--------|-------------|
| v2 | EVT-01: `solve_ivp` event functions for condensation onset | Deferred | Roadmap |
| v2 | EVT-02: Analytical Jacobian for climate + crop state vector | Deferred | Roadmap |

## Session Continuity

Last session: 2026-06-23T00:00:00.000Z
Stopped at: Phase 05 Plan 02 complete (CAL-02 drift gate PASSED + human-approved; 05-03 unblocked)
Resume file: None — continue with 05-03-PLAN.md (staged Optuna recalibration)
