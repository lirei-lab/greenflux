# Roadmap: GreenFlux — Full-Physics Adaptive (IVP) Solver Parity

## Overview

This milestone closes the physics gap between the explicit fixed-step Euler path and the SciPy adaptive IVP path in GreenFlux. The build order is locked by hard correctness gates: API infrastructure first, then full nine-state derivative extension (atomic), then a parity harness that gates all downstream work, then replay and project-run wiring, and finally recalibration through the IVP path and promotion to the recommended default. No phase may begin until its predecessor's gate passes.

## Phases

**Phase Numbering:**

- Integer phases (1, 2, 3): Planned milestone work
- Decimal phases (2.1, 2.2): Urgent insertions (marked with INSERTED)

Decimal phases appear between their surrounding integers in numeric order.

- [x] **Phase 1: Solver API Foundation** - Per-state atol API extension and NotImplementedError guards that make the current silent physics drop loud (completed 2026-06-16)
- [x] **Phase 2: Nine-State Derivative Extension** - Atomic five-location extension of `greenhouse_unit_ode.py` to carry thermal-mass, moisture-buffer, smooth saturation sink, and clip diagnostics (completed 2026-06-18)
- [x] **Phase 3: Parity Harness** - Hard correctness gate: automated 24 h + 72 h parity tests against fine-step explicit gold standard; blocks all downstream work (completed 2026-06-19)
- [x] **Phase 4: Replay and Project-Run Wiring** - IVP path wired into `simulate_greenlight_open_loop` and `project-run`; CO2 setpoint controller in input schedule; conservation diagnostics present (completed 2026-06-20)
- [x] **Phase 5: Recalibration and Promotion** - Multi-period Optuna recalibration through IVP path, accuracy gain measurement, and IVP promoted to recommended default (completed 2026-06-24)

## Phase Details

### Phase 1: Solver API Foundation

**Goal**: The IVP infrastructure accepts per-state tolerance vectors and exposes the current node-asymmetry as a loud error rather than a silent physics drop
**Depends on**: Nothing (first phase)
**Requirements**: SOLV-01, SOLV-02
**Success Criteria** (what must be TRUE):

  1. `ScipyIVPOptions(atol=np.array([1e-3, 0.1, 0.1, ...]))` passes the array through to `solve_ivp` unchanged, and existing scalar-atol callers continue to work without modification
  2. Calling the IVP path with `thermal_mass_node_enabled=True` or `moisture_buffer_node_enabled=True` raises `NotImplementedError` with an actionable message (not a silent wrong result)
  3. A test in `test_greenhouse_unit_ode.py` asserts the `NotImplementedError` for each enabled node, and `pytest tests/` remains green

**Plans**: TBD

### Phase 2: Nine-State Derivative Extension

**Goal**: The ODE derivative carries full greenhouse physics — thermal-mass node, moisture-buffer node, smooth saturation-relaxation sink, and clip accumulator — across all five code locations in one atomic commit
**Depends on**: Phase 1
**Requirements**: DERIV-01, DERIV-02, DERIV-03, DERIV-04, DERIV-05
**Success Criteria** (what must be TRUE):

  1. `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES` has nine entries; `pack_*` and `unpack_*` handle indices 7–8 (`thermal_mass_temperature_k`, `moisture_buffer_vapour_pressure_pa`) consistently with the derivative struct
  2. Running the IVP derivative with both nodes enabled produces a non-zero `thermal_mass_temperature_k_s` and `moisture_buffer_vapour_pressure_pa_s` — the previously silent zero-contribution branches are gone
  3. The `vapour_pressure_pa_s` tendency includes the smooth saturation-relaxation sink (`max(0.0, (vp - svp(T)) / tau_sat_s)`) — no hard `min(vp, svp)` inside the derivative
  4. `unpack_*` emits a clip count when the non-negativity floor fires; the count is exposed on the IVP result and is zero on calibrated smooth windows
  5. `pytest tests/` is green; the Phase 1 `NotImplementedError` guard tests are replaced by tests asserting the nodes contribute non-zero tendencies

**Plans**: 4 plans
Plans:
**Wave 1**

- [x] 02-01-PLAN.md — Shared equations/ primitives: linear_exchange + saturation_relaxation_flux + unit tests (wave 1)

**Wave 2** *(blocked on Wave 1 completion)*

- [x] 02-02-PLAN.md — Explicit path routes both node fluxes through linear_exchange; add tau_sat_s parameter field (wave 2)

**Wave 3** *(blocked on Wave 2 completion)*

- [x] 02-03-PLAN.md — Atomic 7→9 IVP extension: node branches, smooth saturation sink, clip-count accumulator, SOLV-02 guard removal (wave 3)

**Wave 4** *(blocked on Wave 3 completion)*

- [x] 02-04-PLAN.md — Replace Phase-1 guard tests with nine-state / node-tendency / smooth-sink / clip-count tests; full suite green (wave 4)

### Phase 3: Parity Harness

**Goal**: An automated test suite confirms the nine-state IVP derivative is physically correct by agreeing with a fine-step explicit gold standard on 24 h and 72 h smooth windows — this is the hard gate for all downstream work
**Depends on**: Phase 2
**Requirements**: PAR-01, PAR-02, PAR-03, PAR-04
**Success Criteria** (what must be TRUE):

  1. The 24 h parity test (IVP `rtol=1e-8, atol=1e-10` vs fine-step explicit `integration_substeps=300`) passes for all nine states within per-state tolerances: air temperature ≤ 0.05 K, vapour pressure ≤ 5 Pa, CO2 ≤ 5 mg/m3, thermal-mass temperature ≤ 0.1 K, moisture-buffer vapour pressure ≤ 5 Pa
  2. The 72 h multi-day parity test passes with tolerances relaxed 3× — confirming no systematic derivative drift compounds over multi-day horizons
  3. Clip and conservation counts are zero on both paths for both smooth parity windows — a non-zero count on either path causes the test to fail
  4. The saturation-sink audit on a high-humidity stress window confirms RH never materially exceeds 100% and the total excess vapour removed by the relaxation sink matches the explicit path's supersaturation clip integral within 5%

**Plans**: 3 plans
Plans:

**Wave 1**

- [x] 03-01-PLAN.md — Shared parity harness: one forcing closure + fine-step gold-standard driver + IVP runner + pinned windows (D-06) + `slow` marker registration (wave 1)

**Wave 2** *(blocked on Wave 1 completion)*

- [x] 03-02-PLAN.md — 24 h per-state parity gate (PAR-01) + zero-clip/conservation assertion (PAR-03) + gold-standard convergence sanity, HPS + LED (wave 2)

**Wave 3** *(blocked on Wave 2 completion)*

- [x] 03-03-PLAN.md — 72 h multi-day parity ×3 (PAR-02, slow) + PAR-04 saturation-sink audit (RH guard + 5% integral match), HPS + LED (wave 3)

### Phase 4: Replay and Project-Run Wiring

**Goal**: The verified IVP derivative is connected to the canonical GreenLight replay path and the project-run CLI, with CO2 setpoint dosing in the input-schedule closure and conservation diagnostics emitting explicit counts
**Depends on**: Phase 3
**Requirements**: WIRE-01, WIRE-02, WIRE-03, WIRE-04
**Success Criteria** (what must be TRUE):

  1. `simulate_greenlight_open_loop(..., ivp_options=ScipyIVPOptions(...))` runs to completion on both HPS and LED Bleiswijk datasets and produces metrics in the same format as the fixed-step path
  2. The CO2 setpoint controller runs in the `input_schedule` closure (never inside `_greenhouse_unit_derivative_context`); CO2 trajectory on the IVP path is not oscillating at sub-300 s frequency and `solve_ivp` does not return `status=-1` on dosing windows
  3. `greenflux project-run --solver ivp` completes without error and writes a timeseries CSV containing `thermal_mass_temperature_k` and `moisture_buffer_vapour_pressure_pa` columns alongside the existing climate states
  4. The project-run summary JSON `numerical_diagnostics` block contains `vapour_pressure_clipping_pa`, `vapour_pressure_supersaturation_clipping_pa`, `co2_clipping_mg_m3`, and `moisture_buffer_clipping_pa` with explicit numeric values (zero counts are valid; absent keys are not)

**Plans**: 4 plans
Plans:

**Wave 1**

- [x] 04-01-PLAN.md — Extract the shared CO2 setpoint-dose helper; explicit loop calls it (WIRE-02 / D-01) (wave 1)
- [x] 04-02-PLAN.md — Moisture-buffer (state 8) non-negativity clip count + new IVP result field (WIRE-04 / D-04) (wave 1)

**Wave 2** *(blocked on Wave 1 completion)*

- [x] 04-03-PLAN.md — IVP replay option on `simulate_greenlight_open_loop` (per-interval solve_ivp + CO2 closure + same-format metrics) (WIRE-01, WIRE-02) (wave 2)
- [x] 04-04-PLAN.md — project-run wiring: two CSV buffer columns + four bare `numerical_diagnostics` keys sourced from the IVP accumulator (WIRE-03, WIRE-04 / D-03, D-05, D-06) (wave 2)

### Phase 5: Recalibration and Promotion

**Goal**: Parameters are recalibrated through the verified IVP replay path via multi-period staged Optuna, the adaptive-accuracy gain is measured and documented, and IVP becomes the recommended default solver
**Depends on**: Phase 4 (and Phase 3 parity gate must remain passing)
**Requirements**: CAL-01, CAL-02, CAL-03, CAL-04
**Success Criteria** (what must be TRUE):

  1. A pre-recalibration drift check confirms that the IVP path with the existing explicit-calibrated parameters produces OOS RMSE within 115% of the explicit-path OOS RMSE on both HPS and LED — no systematic derivative bias before Optuna runs
  2. Multi-period staged Optuna recalibration (≥ 12 periods) through the IVP replay path converges and produces an IVP-specific parameter set; the explicit-path OOS RMSE with the new parameters degrades by no more than 15% relative to the pre-IVP calibration baseline
  3. The 14-window audit documents the adaptive-accuracy gain vs the coarse 300 s explicit: venting-needle reduction and condensation-ringing reduction are quantified in the audit output
  4. The CLI `--solver` default is changed to `ivp` (or an equivalent promotion), `docs/numerical_solvers.md` is updated with the final IVP vs explicit benchmark, and `pytest tests/` remains green

**Plans**: 5 plans
Plans:

**Wave 1**

- [x] 05-01-PLAN.md — Wave-0 seam + scaffolds: thread `ivp_options` through periods/staged-Optuna/audit chain, drift comparator helper, 6 test scaffolds, trial-cost micro-benchmark (CAL-01/02/03/04) (wave 1)

**Wave 2** *(blocked on Wave 1 completion)*

- [x] 05-02-PLAN.md — CAL-02 pre-recalibration drift gate: IVP-with-existing-params OOS RMSE ≤115% explicit on HPS+LED; committed artifact + blocking go/no-go (wave 2) — COMPLETE: gate PASSED (both installations within 115%, max ratio 1.0027) and human-approved; 05-03 unblocked

**Wave 3** *(blocked on Wave 2 / drift gate passing)*

- [x] 05-03-PLAN.md — CAL-01 staged Optuna (≥12 periods) through IVP → separate IVP-specific param artifacts + ≤15% explicit-degradation regression (wave 3) — COMPLETE: within_15pct true on BOTH (HPS ratios 0.83–0.98 improve the explicit path; LED worst +4.3%); human-accepted with reliability_accepted:false caveat from the tight 3-trial budget
- [x] 05-04-PLAN.md — CAL-03 14-window audit: coarse-explicit (substeps=1) vs IVP venting-needle + condensation-ringing reduction deltas (wave 3, parallel to 05-03) — COMPLETE: IVP reduces the venting needle on every variable both installations (HPS 22–60%, LED 4–42%) and condensation ringing (HPS 68.4%, LED 39.3%); human-approved; symmetric ringing metric correction (no new clamp, explicit byte-stable, parity green); artifacts feed the 05-05 docs benchmark

**Wave 4** *(blocked on Wave 3 completion)*

- [x] 05-05-PLAN.md — CAL-04 promotion: flip CLI `--solver` default to `ivp`, rewrite `docs/numerical_solvers.md` benchmark with final numbers, full suite green (wave 4) — COMPLETE: `cli.py` default flipped fixed→ivp (`--solver fixed` retained byte-stable), docs benchmark rewritten with final committed drift/degradation/audit numbers + reliability and diagnostic-ringing caveats; Rule-1 fix of a 05-01-introduced analysis import cycle (`greenlight_periods ↔ greenlight_validation`) via a neutral `greenlight_period_windows` module; full suite 482 passed / 1 skipped + parity gate 6 passed; `projects/` untouched

## Progress

**Execution Order:**
Phases execute in strict dependency order: 1 → 2 → 3 (hard gate) → 4 → 5

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 1. Solver API Foundation | 2/2 | Complete    | 2026-06-16 |
| 2. Nine-State Derivative Extension | 4/4 | Complete    | 2026-06-18 |
| 3. Parity Harness | 3/3 | Complete   | 2026-06-19 |
| 4. Replay and Project-Run Wiring | 4/4 | Complete    | 2026-06-20 |
| 5. Recalibration and Promotion | 5/5 | Complete    | 2026-06-24 |
