---
gsd_state_version: 1.0
milestone: v1.0
milestone_name: milestone
status: executing
stopped_at: Phase 4 context gathered
last_updated: "2026-06-20T02:17:55.015Z"
last_activity: 2026-06-19 -- Phase 03 Plan 03 complete (72h gate + PAR-04 saturation-sink audit)
progress:
  total_phases: 5
  completed_phases: 3
  total_plans: 9
  completed_plans: 9
  percent: 60
---

# Project State

## Project Reference

See: .planning/PROJECT.md (updated 2026-06-15)

**Core value:** The IVP/ODE path reproduces the explicit-step physics correctly (parity-verified) so the adaptive solver delivers validated climate accuracy without fixed-step artifacts
**Current focus:** Phase 03 — parity-harness

## Current Position

Phase: 3
Plan: 3 of 3 complete — Phase 3 plans done (PAR-01..PAR-04 all gated)
Status: Executing — ready for phase verification
Last activity: 2026-06-19 -- Phase 03 Plan 03 complete (72h gate + PAR-04 saturation-sink audit)

Progress: [██████████] 100% (phase 3 plans)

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

Last session: 2026-06-20T02:17:55.009Z
Stopped at: Phase 4 context gathered
Resume file: .planning/phases/04-replay-and-project-run-wiring/04-CONTEXT.md
