---
phase: 05-recalibration-and-promotion
plan: 04
subsystem: testing
tags: [scipy, solve_ivp, greenlight, audit, venting-needle, condensation-ringing, supersaturation, increment-rmse, oos-audit]

# Dependency graph
requires:
  - phase: 05-01
    provides: "ivp_options seam on simulate_greenlight_open_loop + the tests/test_examples.py strict-xfail audit-delta-key scaffold this plan flips to a real pass"
  - phase: 05-02
    provides: "CAL-02 drift gate PASSED (within_115pct both) — confirmed no systematic IVP derivative bias before measuring the adaptive gain"
provides:
  - "examples/audit_calibration_out_of_sample.py — IVP arm + coarse-explicit (integration_substeps=1) baseline + per-variable needle/ringing reduction deltas"
  - "outputs/calibration/ivp_audit_14window.json — machine-readable 14-window fixed-coarse-vs-IVP needle + ringing deltas for HPS and LED"
  - "outputs/calibration/ivp_audit_14window.md — human-readable adaptive-accuracy audit delta table (the source numbers Plan 05-05 cites in docs/numerical_solvers.md)"
  - "Flipped strict-xfail audit-delta-key smoke in tests/test_examples.py to a real pass"
affects: [05-05, CAL-04, numerical_solvers.md, docs-benchmark]

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "Audit READS existing *_clipping_* diagnostics only — no new max(0.0,…) clamp introduced (T-05-04-02)"
    - "Symmetric ringing metric: explicit accumulated supersaturation hard-clip magnitude vs IVP residual excess above saturation — avoids hard-clip masking (Pitfall 3 / T-05-04-01)"

key-files:
  created:
    - "outputs/calibration/ivp_audit_14window.json"
    - "outputs/calibration/ivp_audit_14window.md"
  modified:
    - "examples/audit_calibration_out_of_sample.py"
    - "tests/test_examples.py"
    - "src/greenflux/analysis/greenlight_validation.py"
    - ".gitignore"

key-decisions:
  - "Ringing metric corrected mid-run to be symmetric (Rule 1): compares the explicit arm's accumulated supersaturation clip magnitude — a reported *_clipping_* diagnostic, no new clamp — against the IVP residual excess, avoiding the hard-clip masking pitfall (Pitfall 3 / T-05-04-01). Diagnostic-only; explicit path stays byte-stable; Phase 3 parity gate re-verified green (6 passed)."
  - "Deltas framed strictly as IVP-vs-coarse-explicit RELATIVE reductions (positive = IVP reduces the needle/ringing), never as a sink/clip integral equivalence claim (Pitfall 3)."

patterns-established:
  - "Adaptive-accuracy audit pattern: two passes per window (coarse-explicit integration_substeps=1 baseline + IVP RK45 rtol1e-6/atol1e-9), per-variable increment-RMSE delta = needle reduction, supersaturation delta = ringing reduction."

requirements-completed: [CAL-03]

# Metrics
duration: ~12min
completed: 2026-06-24
---

# Phase 5 Plan 04: IVP Adaptive-Accuracy Audit (CAL-03) Summary

**14-window strided OOS audit quantifies the IVP adaptive gain vs the coarse 300 s explicit path: venting-needle (increment-RMSE) and condensation-ringing (supersaturation) reductions for HPS and LED, with a corrected symmetric ringing metric and the parity gate re-verified green.**

## Performance

- **Duration:** ~12 min (this finalization continuation; Tasks 1–2 + audit run completed by the prior executor)
- **Completed:** 2026-06-24
- **Tasks:** 3 (Task 1 + Task 2 committed by prior executor; Task 3 blocking human-verify gate APPROVED)
- **Files modified:** 4 (+ 2 audit artifacts created)

## Accomplishments

- Added an IVP arm + coarse-explicit (`integration_substeps=1`) baseline to the 14-window strided OOS audit, computing per-variable venting-needle reduction (`dynamic_metrics().increments.rmse` delta) and condensation-ringing reduction (supersaturation delta).
- Ran the 14-window audit (`--max-periods 14 --stride-days 8.0 --period-days 1.0`) for both installations and committed `outputs/calibration/ivp_audit_14window.{json,md}`.
- Flipped the Plan-05-01 strict-xfail audit-delta-key smoke in `tests/test_examples.py` to a real pass.
- Corrected the ringing metric mid-run to a symmetric explicit-clip-vs-IVP-residual comparison (Rule 1 — avoids hard-clip masking).
- Human-approved the blocking metric gate (Task 3): both reductions present, credible, and corroborating the docs benchmark direction (IVP increment RMSE below fixed).

## Approved Audit Results (real numbers — source for the 05-05 docs benchmark)

These are the human-approved numbers from `outputs/calibration/ivp_audit_14window.md`, mean over 14 windows, IVP-vs-coarse-explicit relative reductions (positive = IVP reduces the needle/ringing).

### Venting-needle reduction (increment RMSE, IVP vs coarse-300 s)

| Installation | air_temperature | relative_humidity | vapour_pressure | co2 |
|---|---:|---:|---:|---:|
| HPS | 28.5% | 60.4% | 50.6% | 22.0% |
| LED | 18.6% | 42.4% | 31.5% | 4.1% |

IVP reduces the venting needle on **every variable, both installations**.

### Condensation-ringing reduction (supersaturation produced, coarse minus IVP)

| Installation | coarse supersat (Pa) | IVP supersat (Pa) | rel. reduction |
|---|---:|---:|---:|
| HPS | 3403 | 82 | 68.4% |
| LED | 486 | 79 | 39.3% |

## Task Commits

1. **Task 1: IVP audit arm + needle/ringing delta computation** — `4eacfe9` (feat) — also flipped the strict-xfail audit smoke in `tests/test_examples.py`.
2. **Task 2: Run the 14-window audit + commit the delta report** — `70673b1` (feat) — committed `outputs/calibration/ivp_audit_14window.{json,md}`; includes the Rule-1 symmetric-ringing metric fix in `examples/audit_calibration_out_of_sample.py` + a surfacing diagnostic in `src/greenflux/analysis/greenlight_validation.py` + `.gitignore` negations to allow the audit artifacts.
3. **Task 3: Confirm the documented adaptive-accuracy gain** — blocking `checkpoint:human-verify` gate, **APPROVED** by the human ("approved"). No audit re-run; artifacts unchanged.

**Plan metadata:** docs commit (this SUMMARY + STATE/ROADMAP/REQUIREMENTS) recorded after this file.

## Files Created/Modified

- `examples/audit_calibration_out_of_sample.py` — IVP arm + coarse-explicit baseline + needle/ringing delta computation and markdown delta column.
- `tests/test_examples.py` — audit-delta-key smoke flipped from strict-xfail to real pass (skips cleanly without scipy/dataset).
- `src/greenflux/analysis/greenlight_validation.py` — surfaced an accumulated-supersaturation diagnostic (read-only; no new clamp, explicit path byte-stable).
- `.gitignore` — negations admitting the `outputs/calibration/ivp_audit_14window.*` artifacts.
- `outputs/calibration/ivp_audit_14window.json` — machine-readable 14-window deltas (HPS + LED, needle_reduction + ringing_reduction).
- `outputs/calibration/ivp_audit_14window.md` — human-readable delta table.

## Decisions Made

- **Symmetric ringing metric (the metric correction, with its cause):** the initial ringing metric was asymmetric — it would have compared an explicit arm whose supersaturation is hidden by a hard clip against the IVP residual excess, masking the explicit path's true ringing and understating the gain (the hard-clip masking pitfall, Pitfall 3 / threat T-05-04-01). Mid-run it was corrected (Rule 1) to be **symmetric**: it compares the explicit arm's *accumulated supersaturation hard-clip magnitude* (a reported `*_clipping_*` diagnostic — read-only, no new clamp) against the IVP *residual excess above saturation* (smooth relaxation sink). Both arms therefore measure "total supersaturation the path produced." This is diagnostic-only: the explicit dataset-generation path stays byte-stable and the Phase 3 parity gate was re-verified green (6 passed).
- **Relative-reduction framing:** all deltas are reported as IVP-vs-coarse-explicit relative reductions, never as a sink/clip integral equivalence claim (Pitfall 3 / Assumption A5).

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Corrected the condensation-ringing metric to be symmetric**
- **Found during:** Task 2 (running the 14-window audit)
- **Issue:** The ringing metric as first written was asymmetric — the explicit arm's supersaturation is removed by a hard clip, so comparing the (clip-masked) explicit signal against the IVP residual excess would understate the explicit path's ringing and misstate the gain (hard-clip masking, Pitfall 3 / T-05-04-01).
- **Fix:** Made the metric symmetric — compare the explicit arm's accumulated supersaturation hard-clip magnitude (an existing `*_clipping_*` diagnostic, read-only) against the IVP residual excess above saturation. Surfaced the supporting diagnostic in `greenlight_validation.py`. No `max(0.0,…)` clamp added (T-05-04-02 intact).
- **Files modified:** `examples/audit_calibration_out_of_sample.py`, `src/greenflux/analysis/greenlight_validation.py`
- **Verification:** Explicit path byte-stable; Phase 3 parity gate re-verified green (`tests/test_ivp_parity.py -m "not slow"` → 6 passed); audit smoke green.
- **Committed in:** `70673b1` (Task 2 commit)

---

**Total deviations:** 1 auto-fixed (1 Rule-1 bug — metric correctness)
**Impact on plan:** The correction was necessary for the metric to honestly measure the adaptive gain; it strengthens (not inflates) the reported reductions and keeps the explicit path byte-stable. No scope creep.

## Tooling Note

`gsd-tools` is not available on PATH in this environment. STATE.md, ROADMAP.md, and REQUIREMENTS.md were therefore updated by direct edit (the established fallback), following the 05-02/05-03 patterns. CAL-03 marked complete in REQUIREMENTS.md per the precedent 05-03 set with CAL-01.

## Issues Encountered

- A background invocation of the parity gate produced an empty output file; the gate was simply re-run in the foreground and passed cleanly (6 passed, 5 deselected). No code impact.

## Next Phase Readiness

- CAL-03 satisfied: both venting-needle and condensation-ringing reductions are quantified vs coarse 300 s explicit in committed JSON + markdown artifacts, human-approved.
- **These numbers are the canonical source for Plan 05-05's `docs/numerical_solvers.md` benchmark rewrite (CAL-04 promotion).** Wave 4 (05-05) is unblocked.

## Self-Check: PASSED

- Files verified present: `outputs/calibration/ivp_audit_14window.json`, `outputs/calibration/ivp_audit_14window.md`, `examples/audit_calibration_out_of_sample.py`, `tests/test_examples.py`.
- Commits verified present: `4eacfe9`, `70673b1`.
- Gates green (no audit re-run): audit smoke `tests/test_examples.py -k audit` → 1 passed; parity gate `tests/test_ivp_parity.py -m "not slow"` → 6 passed.
- `git diff --stat projects/` empty (no `projects/` files touched).

---
*Phase: 05-recalibration-and-promotion*
*Completed: 2026-06-24*
