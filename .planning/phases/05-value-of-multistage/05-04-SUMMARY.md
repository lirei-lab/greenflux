# Plan 05-04 Summary — R6 synthesis and Milestone 1 close

## Result

**Status**: Complete
**Wave**: 3 (final)
**Agent**: `data-analytics-engineer`
**Completed**: 2026-08-13

## R6 verdict: `AFFINE_VALUE_MEASURED`

Both plants, both strongly significant, same direction:

| Plant | n | mean | se | t | p | 95 % CI | % of baseline |
|---|---|---|---|---|---|---|---|
| Surrogate | 30 | +0.6050 | 0.0586 | 10.32 | 3.2e-11 | [+0.4851, +0.7249] | 6.68 % |
| Physics | 65 | +1.0492 | 0.0681 | 15.41 | 3.19e-23 | [+0.9132, +1.1851] | 13.45 % |

Both clear the 1.1343 % retired-anchor null bound by 5.9× (surrogate) and 11.9× (physics) —
independently recomputed and confirmed bit-for-bit against the upstream `05-02`/`05-03` artifacts.

## The second-physics-sigma decision — declined, correctly

Read (not re-derived): `05-CONTEXT.md`'s pre-committed threshold, applied by `05-02` to its own
sigma-dependence statistic (`0.786 < 2.0`). Recorded verbatim in the synthesis artifact with
`threshold_text_matches_05_context_verbatim: true`. No second sigma run; `affine_value_physics.json`
verified byte-unchanged. This is exactly the discipline `05-CONTEXT.md` was written to enforce — a
threshold fixed before any Phase 5 number existed, read rather than tuned to the outcome.

## The perfect-foresight puzzle — investigated, not just restated

`05-02` flagged `gap_fraction_r6_over_evpi_closed = 2.39` — the R6 gain apparently exceeding the
closed-loop perfect-foresight gap, which is odd on its face. This plan traced it rather than
carrying the flag forward unresolved:

1. **Path-index alignment confirmed exact** — the shared baseline margin matches to `<1e-9` at all
   30 indices across the `L=2` cell and the perfect-foresight cell. Rules out a sample mismatch.
2. **Per-path decomposition**: on **29 of 30 paths**, `adaptive_mpc`'s realized margin *strictly
   exceeds* `ws_closed`'s on the same path against the same baseline — mathematically impossible if
   `ws_closed` were a genuine clairvoyant optimum, since `adaptive_mpc`'s trajectory is by
   construction feasible under that same realized weather.
3. **Read `stochastic_planning.py`** (read-only, `src/` is frozen for this plan) and confirmed:
   `ws_closed` is a **receding-horizon re-solve** of the same recourse LP (replanned daily, only
   day-1 committed, state advanced by simulation), not a single-shot deterministic optimum — which
   breaks the time-consistency guarantee that would otherwise make it a true information ceiling.

**Resolution**: the puzzle is real, not an artifact, and does not violate any theorem. `ws_closed`
as constructed is a lossy heuristic proxy for the true information ceiling — sharing the baseline's
own model/settlement-representation gap — not the ceiling itself. Its edge over the conditioned
ensemble concentrates in rare large deviations (the path-4 outlier), consistent with Phase 3's
finding that forecast spread narrows sharply with lead time. Recorded in
`headroom.perfect_foresight_investigation` with the full per-path table, and flagged in `limits`
that the LP-internal mechanism was not decomposed further (out of this plan's frozen `src/` scope).

## Lookback framing — written as an inversion, not a confirmation

`L=2` is reported as the headline lookback because Phase 4's gate selected it in-sample on the
open-loop objective — but `05-02`'s measurement (`L=2 − L=1`: mean `−0.352`, t = `−7.62`,
p = `2.1e-8`) shows `L=1` wins in closed loop. Stated in the JSON
(`lookback.framing_correction`), in the doc's dedicated paragraph, and folded into the R10
"what it would take" list — a future replication rebuild should use `L=1`, not `L=2`.

## Milestone 1 close

`PROJECT.md`'s Core Value is the off-take replication rebuild (R10) on a formulation that does not
share the manuscript's undeclared two-stage approximation. **Not delivered** — cut with Phase 8 on
2026-08-06. What Milestone 1 delivers instead:

- Phases 1–2: convexity refuted, SDDP ruled out on that basis, not on the size of the affine gap.
- Phase 3: the stagewise weather process.
- Phase 4: affine decision rules behind a flag, restricted to `L=2` after its own review found the
  unrestricted rule unidentifiable.
- Phase 5: the affine mechanism has a **real, well-powered, positive effect on both plants** —
  `AFFINE_VALUE_MEASURED`.

`core_value_statement` states this precisely: the *measurement* that would justify R10 is now in
hand; the *replication rebuild itself* remains undone. `r10_status` names what it would take,
including the corrected lookback (`L=1`).

## Delivered

- `outputs/planning/affine_rule_closed_loop_value.json` (641 lines) — the phase's headline artifact.
- `docs/affine_decision_rule_value.md` (220 lines) — the public account. First sentence names the
  restriction (affine rule, in-sample-selected `L=2` shown suboptimal in closed loop, only `a_0`
  committed) before any result.
- `.gitignore` — one additive negation line for the new artifact.

## Verification

- Both headline numbers (surrogate `.r6.surrogate`, physics `.r6.physics`) located in the synthesis
  and confirmed bit-for-bit against the upstream artifacts' raw statistics.
- `second_physics_sigma.threshold_text` matches `05-CONTEXT.md` verbatim; `material: false`,
  `run: false` correctly recorded; upstream physics artifact's calibrated-sigma block untouched.
- `mode_divergence.scope: "surrogate_only"` present with reason.
- `core_value_statement` and `r10_status` both present and substantive.
- Doc's first paragraph names the restriction; `grep -q 'R10'` passes.
- `git diff --quiet -- src/ tests/ studies/` → exit 0.
- Upstream measurement artifacts (`affine_value_surrogate.json`, `affine_value_physics.json`,
  `affine_value_pilot.json`) verified byte-unchanged.
- Artifact git-tracked (`git check-ignore` non-zero).

## Issues encountered

None blocking. The plan's task body did not explicitly call out that `.gitignore` would need an
edit for the new artifact to be trackable (though `files_modified` in the frontmatter anticipated
it) — worth naming more directly in future phase-closing plans. The perfect-foresight investigation
reached the limit of what is answerable without instrumenting `stochastic_planning.py`, which is
correctly out of this plan's frozen scope; the LP-internal trace is named as the natural next
question if this line of work ever resumes.
