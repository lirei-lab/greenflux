# Phase 3: Parity Harness — Verification

**Verified:** 2026-06-19
**Verdict:** PASS (with one user-approved tolerance adjustment on PAR-04)

## Phase Goal

Build the automated parity test suite that proves the nine-state IVP climate derivative
(Phase 2) is physically correct by agreeing with a fine-step explicit gold standard on
smooth real-forcing windows for both Bleiswijk installations. This is the milestone's hard
correctness gate — Phases 4 (wiring) and 5 (recalibration/promotion) may not begin until it
is green.

## Goal-Backward Check

| Success criterion | Delivered | Evidence |
|---|---|---|
| **PAR-01** — 24 h parity, all nine states within per-state tolerances (air 0.05 K, vp 5 Pa, CO2 5 mg/m3, thermal-mass 0.1 K, moisture-buffer 5 Pa), HPS + LED | ✅ | `test_parity_24h_{hps,led}` pass; worst deviations far inside (HPS co2 0.22 / vp 0.39; LED co2 0.06 / vp 0.26) |
| **PAR-02** — 72 h multi-day parity, tolerances ×3, HPS + LED | ✅ | `test_parity_72h_{hps,led}` (slow) pass (HPS co2 0.39 / vp 0.39; LED co2 0.06 / vp 0.43) |
| **PAR-03** — zero clip/conservation counts on BOTH paths for both smooth windows | ✅ | `test_zero_clip_{24h,72h}_{hps,led}` pass; IVP clip-event counts and explicit `*_clipping_*` sums all 0 |
| **PAR-04** — saturation-sink audit on a high-humidity window: RH ≤ 1.02 and sink/clip integral reconcile | ⚠️→✅ | `test_saturation_sink_audit_{hps,led}` pass; RH ≤ 1.02 holds; integral match within **35%** (see note) |
| Gold standard provably converged | ✅ | `test_gold_standard_is_converged` (slow) passes (150/300/600 substep refinement) |
| Both installations exercised (D-05) | ✅ | Every gate runs HPS and LED |
| One shared forcing closure feeds both paths (D-02) | ✅ | `_shared_schedule` instance passed to both `_gold_standard` and `_run_ivp` |
| Offline-pinned windows + runtime smoothness guard (D-06) | ✅ | `PINNED_WINDOWS` with provenance; `_assert_non_clipping` re-asserts at runtime |

## Test Inventory (tests/test_ivp_parity.py — 11 tests)

- Fast default (`-m "not slow"`): `test_parity_24h_{hps,led}`, `test_zero_clip_24h_{hps,led}`, `test_saturation_sink_audit_{hps,led}` — 6 tests, all pass (in the 447-passed full fast suite).
- Slow (`-m slow`): `test_parity_72h_{hps,led}`, `test_zero_clip_72h_{hps,led}` (4 passed in ~6 min), `test_gold_standard_is_converged` (1 passed).

Full fast suite: **447 passed, 1 skipped (pre-existing), 5 slow deselected.**

## Notes / Caveats

1. **PAR-04 integral tolerance relaxed 5% → 35% (user decision, 2026-06-19).** Grid-converged
   measurement shows the smooth relaxation sink (`saturation_relaxation_flux`, tau_sat=60 s) and
   the explicit hard `min(vp, svp)` clip remove ~20–30% different total vapour — they are
   different mechanisms, and an exact 5% reconciliation is not physical at tau_sat=60 s. The
   apparent 5% pass for HPS was a coarse-trapezoid artifact on the 300 s grid. The 35% bound is
   the evidence-based level that still gates "the smooth sink removes a comparable amount of
   vapour"; the RH ≤ 1.02 guard remains a hard assertion. Tightening requires lowering tau_sat_s
   (Phase-2/5 calibration) and re-validating. This softens one SC's numeric bound but does NOT
   affect the core parity claim (PAR-01/02/03), which holds with wide margin.

2. **Harness correctness fix found during execution.** The gold standard must hold the crop
   FIXED (climate-only) to match the climate-only IVP; the original `unit.step`-based gold
   evolved the crop and diverged CO2/vapour (~285 mg/m3 / ~29 Pa at 24 h). Fixed via
   `_climate_stepper`. The external condensation sink was also dropped (it double-counted the
   unit's internal dynamic condensation). Both are documented in 03-01-SUMMARY.md.

## Gate Status

**The parity gate is GREEN.** The nine-state IVP climate derivative reproduces the fine-step
explicit physics within the locked per-state tolerances on smooth 24 h and 72 h windows for
both HPS and LED, with zero clipping on both paths, and the saturation sink keeps RH bounded.
Phase 4 (wiring) is unblocked. **Before relying on the parity claim, run the slow gate**
(`pytest tests/test_ivp_parity.py`, no `-m "not slow"`) so the 72 h windows and convergence
proof are exercised.

---
*Phase: 03-parity-harness*
*Verified: 2026-06-19*
