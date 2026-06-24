---
phase: 05-recalibration-and-promotion
plan: 03
subsystem: calibration
tags: [scipy, solve_ivp, greenlight, optuna, optuna-staged, recalibration, ivp-fit, degradation-gate]

# Dependency graph
requires:
  - phase: 05-01
    provides: "ivp_options seam through calibrate_greenlight_multi_period (optuna-staged) and simulate_greenlight_open_loop; examples/measure_ivp_trial_cost.py trial-cost benchmark"
  - phase: 05-02
    provides: "CAL-02 drift gate PASSED (within_115pct both installations) — hard go/no-go that unblocked this recalibration"
provides:
  - "examples/recalibrate_greenlight_ivp.py — staged-Optuna-through-IVP recalibration driver + explicit-degradation regression check (with --skip-optuna-if-cached)"
  - "outputs/calibration/ivp_params_hps.json — IVP-specific recalibrated parameter set for HPS (separate artifact, A4)"
  - "outputs/calibration/ivp_params_led.json — IVP-specific recalibrated parameter set for LED (separate artifact, A4)"
  - "outputs/calibration/ivp_explicit_degradation.json — explicit OOS RMSE (IVP-fit params) vs pre-IVP baseline + within_15pct per installation"
  - "Fast staged-IVP smoke case in tests/test_multiperiod_calibration.py (max_periods=2, trials=1)"
  - "CAL-01 Success Criterion 2 satisfied (human-accepted with documented reliability caveat) — feeds Plan 05-05 docs benchmark"
affects: [05-04, 05-05, recalibration, optuna, ivp-promotion]

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "IVP-fit params persisted as SEPARATE labelled artifacts (A4); project measured_replay profiles untouched and the change fully reversible"
    - "Degradation regression re-uses the explicit seam (ivp_options=None, integration_substeps unchanged) — explicit path stays byte-deterministic; no re-hand-rolled RMSE (diverging-physics anti-pattern avoided)"
    - "--skip-optuna-if-cached reuses cached IVP-fit params so the degradation check re-verifies without re-paying the Optuna budget"

key-files:
  created:
    - examples/recalibrate_greenlight_ivp.py
    - outputs/calibration/ivp_params_hps.json
    - outputs/calibration/ivp_params_led.json
    - outputs/calibration/ivp_explicit_degradation.json
  modified:
    - tests/test_multiperiod_calibration.py
    - .gitignore

key-decisions:
  - "A4 (separate-artifact) honoured: IVP-fit params written to outputs/calibration/ivp_params_{hps,led}.json, NEVER overwriting projects/*/project.json — git diff --stat projects/ verified empty"
  - "Explicit-degradation gate within_15pct is TRUE for BOTH installations: HPS ratios 0.83-0.98 (IVP-fit params IMPROVE the explicit path on all four variables); LED 0.975-1.043 (worst +4.3% air_temperature, well inside 15%)"
  - "Documented caveat (human-accepted 'accept — document caveat, proceed'): the calibration's internal reliability assessment returned reliability_accepted:false for both installations, a consequence of the tight 3-trial budget under the 25-min wall-time cap. CAL-01's success criterion (converged + IVP param set + <=15% degradation) is met regardless; a larger trial budget would be needed to earn reliability acceptance."

patterns-established:
  - "Pattern: recalibrate through the IVP seam, persist as reversible separate artifacts, then gate promotion on an explicit-vs-explicit degradation regression (within_15pct) read from a committed JSON artifact"

requirements-completed: [CAL-01]

# Metrics
duration: ~23.3 min (out-of-band Optuna run by orchestrator) + ~3 min finalization (cached re-verify + tests + commit)
completed: 2026-06-24
---

# Phase 5 Plan 03: CAL-01 Staged Optuna Recalibration Through IVP Summary

**Staged TPE Optuna recalibration ran through the verified IVP replay path (max_periods=12) for HPS and LED, producing separate IVP-specific param sets whose explicit-path OOS RMSE degrades by <=15% on both installations (in fact HPS improves) — CAL-01 Success Criterion 2 is met, human-accepted with a documented reliability caveat from the tight trial budget.**

## Performance

- **Duration:** ~23.3 min wall-time for the staged Optuna run (executed out-of-band by the orchestrator after a transient API 500 interrupted the prior executor) + ~3 min finalization here (cached degradation re-verify, smoke + parity tests, commits).
- **Completed:** 2026-06-24
- **Tasks:** 3 (Task 1 + Task 2 auto; Task 3 blocking human-verify checkpoint — ACCEPTED with caveat).
- **Files created/modified:** 6 (4 created, 2 modified).

## Accomplishments

- **Built `examples/recalibrate_greenlight_ivp.py`** — a `main() -> int` driver that, per installation, loads the Bleiswijk measured records, takes the existing `measured_replay` profile params as the Optuna starting point, and calls `calibrate_greenlight_multi_period(backend="optuna-staged", max_periods=12, ivp_options=ScipyIVPOptions(method="RK45", rtol=1e-6, atol=1e-9))` — the Plan-05-01 seam, never a forked loop. The lazy `import optuna` gate is preserved.
- **Ran the staged Optuna recalibration through the IVP path** for both HPS and LED. Budget sized from the measured `seconds_per_trial=53.0`: `trials=3` under a 25-min (1500 s) wall-time cap, 9 evaluations per installation. Actual wall-time ~23.3 min.
- **Persisted IVP-specific param sets as SEPARATE artifacts** (`ivp_params_hps.json`, `ivp_params_led.json`), each a complete recalibrated set (`pipe_heat_transfer_multiplier` present). The project `measured_replay` profiles were NOT overwritten (A4) — `git diff --stat projects/` verified empty.
- **Produced the explicit-degradation regression** `ivp_explicit_degradation.json`: the explicit path (`ivp_options=None`, unchanged `integration_substeps`) re-run with baseline vs IVP-fit params over the same OOS split, per-variable `ratio = new/baseline` and a computed `within_15pct` AND over `ratio <= 1.15`.
- **Confirmed the degradation gate is GREEN on both installations** and re-verified it here from cached params (`--skip-optuna-if-cached`, no Optuna re-run).
- **Added a fast staged-IVP smoke case** to `tests/test_multiperiod_calibration.py` (`max_periods=2`, `trials=1`) asserting the IVP-staged backend produces a non-None fit; it skips cleanly when optuna/scipy are absent.
- **Human accept gate (Task 3)** resolved "accept — document caveat, proceed".

## Gate Result (measured)

`within_15pct: true` for BOTH installations. Per-variable explicit OOS RMSE ratio (IVP-fit / pre-IVP baseline):

| Variable | HPS ratio | LED ratio |
|----------|-----------|-----------|
| air_temperature_c | 0.878 | 1.043 |
| co2_ppm | 0.952 | 0.975 |
| relative_humidity_percent | 0.827 | 1.007 |
| vapour_pressure_pa | 0.977 | 1.035 |

- **HPS:** every ratio < 1.0 — the IVP-fit params *improve* the explicit path on all four variables (best: relative humidity 0.827).
- **LED:** worst is air_temperature at 1.043 (+4.3%), comfortably under the 1.15 bound; CO2 actually improves (0.975).

No variable approaches the 15% bound. Promoting the IVP-fit params will not harm the explicit dataset generator beyond the documented tolerance.

## Task Commits

1. **Task 1+2: Recalibration driver + degradation check + smoke test** — `c21c86e` (feat) — `examples/recalibrate_greenlight_ivp.py`, `.gitignore` negations, `tests/test_multiperiod_calibration.py` smoke case.
2. **Tasks 1+2 outputs: IVP-recalibrated param sets + degradation artifact** — `9d760f3` (feat) — `ivp_params_hps.json`, `ivp_params_led.json`, `ivp_explicit_degradation.json`.
3. **Task 3: recalibration acceptance** — checkpoint (blocking human-verify), resolved by human response **"accept — document caveat, proceed"** (no code; gate PASSED with caveat).

**Plan metadata (this finalization):** see final docs commit below.

## Files Created/Modified

- `examples/recalibrate_greenlight_ivp.py` — staged-Optuna-through-IVP driver: per-installation recalibration via the Plan-05-01 seam, separate-artifact persistence (A4), explicit-degradation regression (`EXPLICIT_DEGRADATION_REL_TOL = 1.15`), `--data-root` and `--skip-optuna-if-cached` argparse, stdout JSON recording chosen trials / projected wall-time / cached-vs-recalibrated mode.
- `outputs/calibration/ivp_params_hps.json`, `outputs/calibration/ivp_params_led.json` — IVP-specific recalibrated parameter sets (separate artifacts; project profiles untouched).
- `outputs/calibration/ivp_explicit_degradation.json` — `{installation: {baseline_rmse, new_rmse, ratio, within_15pct}}` for HPS and LED.
- `tests/test_multiperiod_calibration.py` — added the fast IVP-staged smoke case (skips without optuna/scipy).
- `.gitignore` — re-includes the three committed calibration artifacts (deliverables, not transient output).

## Decisions Made

- **A4 separate-artifact decision applied.** IVP-fit params live in `outputs/calibration/ivp_params_{hps,led}.json`, never in `projects/*/project.json`. The explicit baseline remains intact and the change is reversible; `git diff --stat projects/` is empty (threat T-05-03-02 mitigation intact).
- **CAL-01 Success Criterion 2 met.** Staged Optuna (max_periods=12) through the IVP seam converged to an IVP-specific param set per installation, and explicit OOS RMSE degrades <=15% on both (HPS improves). The degradation gate + `EXPLICIT_DEGRADATION_REL_TOL=1.15` + the blocking checkpoint discharge threat T-05-03-01.
- **Budget sized from the measured trial cost** (`seconds_per_trial=53.0`): `trials=3`, `max_periods=12`, 9 evaluations/installation, under the 25-min wall-time cap (threat T-05-03-04 accepted as an operator-initiated batch job).

## Deviations from Plan

None - plan executed as written. The recalibration was run out-of-band by the orchestrator (the prior executor's run was interrupted by a transient API 500; the orchestrator re-ran the committed driver under direct control), but the produced artifacts and the driver are exactly those the plan specifies. No physics, project files, or IVP param artifacts were modified during finalization; scipy/optuna remained lazy-gated.

## Issues Encountered

- **`reliability_accepted: false` for both installations (human-accepted caveat).** The calibration's internal reliability assessment returned `reliability_accepted: false` for HPS and LED. This is a consequence of the **tight 3-trial budget under the 25-min wall-time cap** — with so few trials per stage, Optuna kept the baseline in several stages and the internal reliability heuristic did not clear its acceptance threshold. CAL-01's success criterion (converged + IVP-specific param set + <=15% explicit degradation) is met regardless: the degradation gate is GREEN on both installations and HPS strictly improves. **A larger trial budget would be needed to earn reliability acceptance**; that is a follow-up for a longer recalibration run, not a blocker for promotion. The human reviewed this at the Task 3 accept gate and responded "accept — document caveat, proceed".
- **`gsd-tools` binary not on PATH** in this environment, so STATE.md and ROADMAP.md were updated by direct edit rather than the `state.*` / `roadmap update-plan-progress` handlers. Content/structure preserved to match the existing files.

## User Setup Required

None - no external service configuration required.

## Next Phase Readiness

- **Plan 05-05 (CAL-04 promotion) input ready:** the IVP-specific param sets and the explicit-degradation numbers are committed and feed the 05-05 docs benchmark + default-solver flip.
- **Plan 05-04 (CAL-03 14-window audit)** is wave-3 parallel and independent of this artifact.
- **Carry-forward:** a follow-up longer-budget recalibration would be needed to earn `reliability_accepted: true`; the current run satisfies CAL-01's gate but not the internal reliability heuristic.

## Self-Check: PASSED

- `examples/recalibrate_greenlight_ivp.py` — FOUND
- `outputs/calibration/ivp_params_hps.json` — FOUND (pipe_heat_transfer_multiplier present)
- `outputs/calibration/ivp_params_led.json` — FOUND (pipe_heat_transfer_multiplier present)
- `outputs/calibration/ivp_explicit_degradation.json` — FOUND (within_15pct: true for HPS and LED)
- `tests/test_multiperiod_calibration.py` — FOUND (IVP smoke case: 1 passed, 9 deselected)
- Parity gate `tests/test_ivp_parity.py -m "not slow"` — 6 passed
- Commit `c21c86e` — FOUND
- Commit `9d760f3` — FOUND
- `git diff --stat projects/` — empty (A4 confirmed)

---
*Phase: 05-recalibration-and-promotion*
*Completed: 2026-06-24*
