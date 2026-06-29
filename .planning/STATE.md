---
gsd_state_version: 1.0
milestone: v1.0
milestone_name: milestone
status: completed
stopped_at: "Phase 05 Plan 05 complete (CAL-04 promotion: CLI default=ivp, docs benchmark rewritten with final recalibrated numbers, Rule-1 analysis import-cycle fix; full suite 482 passed + parity gate green). Phase 05 is 5/5 — milestone promotion criterion met."
last_updated: "2026-06-24T13:05:00.124Z"
last_activity: 2026-06-24
progress:
  total_phases: 5
  completed_phases: 5
  total_plans: 18
  completed_plans: 18
  percent: 100
---

# Project State

## Project Reference

See: .planning/PROJECT.md (updated 2026-06-15)

**Core value:** The IVP/ODE path reproduces the explicit-step physics correctly (parity-verified) so the adaptive solver delivers validated climate accuracy without fixed-step artifacts
**Current focus:** Phase 05 — Recalibration and Promotion

## Current Position

Phase: 5
Plan: Not started
Status: Phase 05 complete — Plan 05 (CAL-04 promotion) done: IVP is the recommended CLI default, docs benchmark rewritten with final recalibrated numbers, full suite + parity gate green; milestone promotion criterion met
Last activity: 2026-06-25 — Completed quick task 260625-r98: --calibration-profile flag + measured_replay_ivp profiles

Progress: [██████████] 100% (5 of 5 phase-5 plans complete)

## Performance Metrics

**Velocity:**

- Total plans completed: 16
- Average duration: -
- Total execution time: 0 hours

**By Phase:**

| Phase | Plans | Total | Avg/Plan |
|-------|-------|-------|----------|
| 01 | 2 | - | - |
| 02 | 4 | - | - |
| 5 | 5 | - | - |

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
| Phase 05 P03 | ~23.3 min (Optuna) + ~3 min final | 3 tasks | 6 files |
| Phase 05 P04 | ~12 min | 3 tasks | 4 files |
| Phase 05 P05 | ~45 min | 2 tasks | 5 files |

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
- [Phase 5 / 05-03, CAL-01 — GATE PASSED, human-accepted 2026-06-24]: staged TPE Optuna recalibration ran through the IVP replay path (`max_periods=12`, `trials=3` sized from the measured `seconds_per_trial=53.0` under a 25-min cap, 9 evals/installation, ~23.3 min wall-time) for HPS and LED. IVP-fit params written as SEPARATE artifacts `outputs/calibration/ivp_params_{hps,led}.json` (A4 — `projects/` untouched, `git diff --stat projects/` empty). The explicit-degradation gate `ivp_explicit_degradation.json` is `within_15pct: true` for BOTH: HPS ratios 0.83–0.98 (IVP-fit params IMPROVE the explicit path on all four variables); LED 0.975–1.043 (worst +4.3% air_temperature). CAVEAT (human-accepted "accept — document caveat, proceed"): the calibration's internal `reliability_accepted` is FALSE for both — a consequence of the tight 3-trial budget under the 25-min cap (Optuna kept baseline in several stages). CAL-01's success criterion (converged + IVP param set + ≤15% degradation) is met regardless; a larger trial budget would be needed to earn reliability acceptance. Feeds Plan 05-05 docs benchmark. The driver is `examples/recalibrate_greenlight_ivp.py` (`--skip-optuna-if-cached` re-verifies degradation from cached params without re-paying the Optuna budget); scipy/optuna stay lazy.
- [Phase 5 / 05-02, CAL-02 — GATE PASSED, human-approved 2026-06-23]: the pre-recalibration drift gate is GREEN on BOTH installations. `outputs/calibration/ivp_drift_check.json` (committed) shows per-variable IVP/explicit OOS RMSE ratios of ~0.994–1.003 (max 1.0027, LED relative humidity), so `within_115pct` is true for HPS and LED — Assumption A1 confirmed, no systematic derivative bias. `examples/run_ivp_drift_check.py` drives the Plan-05-01 `greenlight_ivp_drift_check` (RK45, rtol 1e-6/atol 1e-9, period 1.0 d, stride 8.0 d, ≤14 periods) reading existing `measured_replay` params immutably (explicit baseline untouched, T-05-02-02 intact); exit 0 iff both pass. `tests/test_greenlight_drift.py` asserts the artifact's gate (skips if absent). This gate is the HARD go/no-go for Plan 05-03 — staged Optuna recalibration is now UNBLOCKED.
- [Phase 5 / 05-04, CAL-03 — GATE APPROVED, human-approved 2026-06-24]: the 14-window strided OOS audit now runs a coarse 300 s explicit arm (`integration_substeps=1`) and an IVP arm (RK45, rtol 1e-6/atol 1e-9), quantifying per-variable venting-needle reduction (`dynamic_metrics().increments.rmse` coarse-minus-IVP) and condensation-ringing reduction (supersaturation coarse-minus-IVP). Approved real numbers (mean over 14 windows, relative reductions): venting-needle — HPS air_temp 28.5% / RH 60.4% / vapour 50.6% / CO2 22.0%; LED air_temp 18.6% / RH 42.4% / vapour 31.5% / CO2 4.1% (IVP reduces the needle on every variable, both installations). Condensation-ringing — HPS 68.4% (3403→82 Pa); LED 39.3% (486→79 Pa). HONESTY NOTE: the ringing metric was corrected mid-run (Rule 1) to be SYMMETRIC — it compares the explicit arm's accumulated supersaturation hard-clip magnitude (a reported `*_clipping_*` diagnostic, no new clamp) against the IVP residual excess above saturation, avoiding the hard-clip masking pitfall (Pitfall 3 / threat T-05-04-01). Diagnostic-only; explicit path byte-stable; Phase 3 parity gate re-verified green (6 passed). Artifacts `outputs/calibration/ivp_audit_14window.{json,md}` committed (`4eacfe9`, `70673b1`); `projects/` untouched. These numbers are the canonical SOURCE for Plan 05-05's `docs/numerical_solvers.md` benchmark rewrite. gsd-tools unavailable on PATH — STATE/ROADMAP/REQUIREMENTS updated by direct edit (05-02/05-03 fallback pattern).
- [Phase 5 / 05-05, CAL-04 — MILESTONE PROMOTION COMPLETE 2026-06-24]: `greenflux project-run` now defaults to `--solver ivp` (one-line argparse default flip in `cli.py`; help text "ivp recommended"). `--solver fixed` remains selectable and byte-stable — `run_project_greenhouse_unit_case` takes `solver` explicitly so dataset-generation call sites are unaffected (Pitfall 5 / T-05-05-01). The Plan-05-01 strict-xfail in `tests/test_cli_solver_default.py` auto-converted to a real pass. `docs/numerical_solvers.md` benchmark REPLACED (not appended) with the final committed numbers: drift gate (IVP 0.994–1.003× OOS, `within_115pct` both), recalibration explicit-degradation (≤15%; HPS improves all 4 vars 0.83–0.98×, LED worst +4.3% air-temp), 14-window audit (venting-needle HPS 22–60% / LED 4–42%; condensation-ringing HPS 68.4% / LED 39.3%). Reliability caveat (`reliability_accepted: false` under the tight trial budget) and the diagnostic-ringing (not sink/clip equivalence) caveat both cited; separate IVP param artifacts referenced (A4). DEVIATION (Rule 1): the full suite was failing on `tests/test_architecture.py::test_internal_import_graph_has_no_cycles` — Plan 05-01 introduced a `greenlight_periods ↔ greenlight_validation` import cycle (the test counts any `from greenflux…` at any scope as an edge, so the existing lazy import was insufficient once 05-01 added the reverse top-level edge; 05-01..05-04 gates ran only targeted subsets and missed it). Fixed by extracting the pure `split_greenlight_records_into_periods` into a new neutral module `greenflux.analysis.greenlight_period_windows` (depends only on `CalibrationClimateRecord`); `greenlight_periods` re-exports it (public path unchanged) and `greenlight_validation` imports it from the neutral module, removing the back-edge. No physics change, `projects/` untouched. Full suite 482 passed / 1 skipped; parity gate 6 passed. Phase 05 is 5/5 — milestone promotion criterion met.
- [Phase 4 / 04-03, WIRE-01 / WIRE-02 / D-01 / D-02]: `simulate_greenlight_open_loop(..., ivp_options=ScipyIVPOptions(...))` now runs a per-interval full-state `simulate_greenhouse_unit_ivp` (one `solve_ivp` per record, `max_step_s=dt_s`); `ivp_options=None` keeps the explicit dataset generator byte-for-byte unchanged. Both paths share ONE `_interval_inputs(time_s, state)` closure that calls `_co2_setpoint_dose_mg_m2_s` — CO2 controller in the input schedule, never in the derivative. Interval-end state is funnelled through one diagnostic `unit.step` -> `_sample_from_state` -> `_metrics` so metrics format is identical (SC-1). Per-interval `solve_ivp` statuses + four accumulated clip counts surfaced as default-valued fields on `GreenLightValidationResult` (SC-2 reads `ivp_solve_statuses`). Used scalar `atol` on the full path (Pitfall 5); full-state entry not climate-only (Pitfall 4).

### Pending Todos

None yet.

### Blockers/Concerns

- RESOLVED (03-01): smooth 24 h/72 h + high-humidity windows pinned for HPS and LED in `tests/_parity_harness.py` PINNED_WINDOWS, confirmed clip-free + parity-tight at dt=1
- NOTE (03-01): the parity gold standard must hold the crop FIXED (climate-only) to match the climate-only IVP; using full `unit.step` diverges CO2/vapour. See `_climate_stepper`.
- RESOLVED (05-03): Phase 5 IVP trial cost measured at `seconds_per_trial=53.0` for a real ≥12-period trial; used to size the staged Optuna budget (`trials=3`, ~23.3 min wall-time) under the 25-min cap
- NOTE (05-03): the recalibration's internal `reliability_accepted` is FALSE for both installations due to the tight 3-trial budget; a larger trial budget is needed to earn reliability acceptance (does not block CAL-01, whose degradation gate is green both)

### Quick Tasks Completed

| # | Description | Date | Commit | Directory |
|---|-------------|------|--------|-----------|
| 260625-r98 | Add `--calibration-profile` flag to project-run + `measured_replay_ivp` profiles (wires the IVP-recalibrated param set into project.json behind a selectable name; `measured_replay` byte-stable) | 2026-06-25 | 999c060 | [260625-r98-add-calibration-profile-flag-to-project-](./quick/260625-r98-add-calibration-profile-flag-to-project-/) |
| fast | Remove 4 unreferenced orphan example scripts (project_management_demo, simulate_project_real_weather, validate_tomato_crop, assess_hierarchical_model); documented diagnostics kept; suite green | 2026-06-29 | 0371f8e | — |

## Deferred Items

| Category | Item | Status | Deferred At |
|----------|------|--------|-------------|
| v2 | EVT-01: `solve_ivp` event functions for condensation onset | Deferred | Roadmap |
| v2 | EVT-02: Analytical Jacobian for climate + crop state vector | Deferred | Roadmap |

## Session Continuity

Last session: 2026-06-24T00:00:00.000Z
Stopped at: Phase 05 Plan 05 complete (CAL-04 promotion: CLI default=ivp, docs benchmark rewritten with final recalibrated numbers, Rule-1 analysis import-cycle fix; full suite 482 passed + parity gate green). Phase 05 is 5/5 — milestone promotion criterion met.
Resume file: None — Phase 05 complete; milestone v1.0 promotion criterion satisfied.
