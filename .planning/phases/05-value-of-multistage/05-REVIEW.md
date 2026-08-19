# Phase 5: Value of multistage — the first number — Review Summary

## Result: PASSED

- **Cycles used**: 1 of 3
- **Reviewers**: `testing-qa-verification-specialist` (evidence integrity — reproduce every
  verification command, default to NEEDS WORK until proven), `testing-test-results-analyzer`
  (statistical validity — independently recompute every CI/t-test/p-value/EVPI-VSS figure),
  `engineering-senior-developer` (code architecture — harness extension correctness, backward
  compatibility, module boundaries) — a dynamic panel with non-overlapping domain rubrics
- **Completed**: 2026-08-15 (phase was executed and closed 2026-08-13; review ran two days later,
  the one item this project's `/legion:build` process left open — every other phase went through
  review before this one)
- **Commit**: `4b5a123` (cycle 1 fixes — see below)

This review runs against `legion`'s own CLI reporting the project `uninitialized`
(`.legion/project/project.json` absent) — the same gap `/legion:build 8` hit. The manual,
personality-injected dev-QA loop this project has used for every prior phase's review (most
recently Phase 4) ran instead, following the process this repository's `.planning/` state has
always used.

## Findings summary

| | Cycle 1 | Total |
|---|---|---|
| Blockers found | 0 | **0** |
| Warnings found | 6 (2 deduplicated from independent reports by two reviewers) | **6** |
| Warnings fixed | 3 | **3** |
| Warnings accepted, not fixed (rationale below) | 3 | **3** |
| Suggestions | 2 | 2 |

All three reviewers independently returned verdict **PASS** on their own rubric before any
deduplication or fix pass — the panel's aggregate NEEDS-WORK-on-any-warning rule triggered one
short fix cycle regardless, consistent with this project's practice on Phase 4 of treating warnings
as real, not decorative.

## What each reviewer verified (going beyond the plans' own `verification_commands`)

**QA / evidence** — reproduced all four plans' `verification_commands` directly against the
repository at `cfb484a`; independently recomputed the R6 headline, the pilot headline, the
lookback comparison, and the EVPI/VSS headroom from **raw per-path checkpoint files**
(`outputs/planning/_affine_value_{surrogate,physics}/row__*.json`), not from the artifacts' own
reported aggregates — bit-identical in every case tried, including a from-scratch re-derivation of
the "29 of 30 paths beat `ws_closed`" perfect-foresight finding. Confirmed the `study_sha256`
tamper-detection and `allow_nan=False` strict-JSON wiring are functionally real by reading the
blocking code, not just the presence of a hash field.

**Statistical validity** — independently recomputed all 15 `{se, sd, n}` triples found across the
four artifacts (`abs(se - sd/sqrt(n)) < 1e-9`, 15 for 15), both headline t-statistics/p-values to
full float precision, the EVPI/VSS decomposition from raw `RP`/`EEV`/`WS`, the sigma-dependence
pooled-SE ratio (0.786), the perfect-foresight gap fraction (2.39), and the retired-anchor-bound
multiples (5.9×/11.9×). Confirmed the sample-sd (`multistage_value.py`) vs population-sd
(`receding_horizon.py`/`mpc_physics_sweep.py`) convention split is real by reading source, and
confirmed by grep that no R6 driver script uses the population-sd helpers.

**Code architecture** — read the actual diffs (`git show`) for all three "narrow additive harness
changes" and confirmed each is behavior-preserving by construction; confirmed the
`week == 0 → banked.reset()` guard's test is a genuine mutation-kill test by tracing the mechanics,
not trusting the label; confirmed the macro-plant digest coverage exercises the real extracted code
path (SHA-256-pinned over actual execution); confirmed the import graph has no layering violation
(`systems`/`studies` never import `projects`, no cycle). Cross-checked that Phase 8's later reuse of
`multistage_value.py` (`git show e1b6297`) needed zero modifications and used only the public
surface — independent evidence the module's public API boundary is sound in practice.

## Findings

| # | Severity | File | Issue | Reviewer(s) | Outcome |
|---|---|---|---|---|---|
| 1 | WARNING | `.planning/phases/05-value-of-multistage/05-03-PLAN.md:43` | `verification_commands` entry reads `p['verdict']` (`d['paired']['verdict']`) but `verdict` lives at the artifact's top level (`d['verdict']`) — fails `KeyError` as literally written, though the underlying claim (`beats`, n=65) is true and was independently confirmed by both statistical and QA reviewers | QA Verification Specialist | **Fixed** — corrected to `d['verdict']`, re-verified against the live artifact (`n = 65 \| verdict: beats`) |
| 2 | WARNING | `.planning/phases/05-value-of-multistage/05-01-SUMMARY.md:125` | States "`tests/test_multistage_value.py` — 43 tests," but the file alone collects 40 (verified `pytest --collect-only`); 43 is the combined count with `test_architecture.py`, which does appear correctly two paragraphs later in the same document | Senior Developer + QA Verification Specialist (same finding, reported independently — deduplicated per review process, kept at WARNING) | **Fixed** — corrected to "40 tests (43 combined with `tests/test_architecture.py`...)" |
| 3 | WARNING | `src/greenflux/studies/runners.py:529-535` | `make_macro_step_week` is a public module-level function whose `path`/`coefficients`/`yield_response` parameters carried no type hints, inconsistent with CLAUDE.md's "type hints expected on public functions" and the rest of the module (which is scrupulously typed) | Senior Developer | **Fixed** — added `path: PlanningScenario`, `coefficients: MacroCoefficients`, `yield_response: DailyYieldResponse \| None = None`; full test suite subset re-run green (55 passed) after the change |
| 4 | WARNING | `examples/run_affine_value_surrogate.py:94-105` | Imports six private (`_`-prefixed) symbols from `multistage_value.py` to implement baseline-sharing across sigma/lookback cells — a real module-boundary leak, though self-disclosed in the script's own docstring and in `05-02-SUMMARY.md` | Senior Developer | **Accepted, not fixed** — see Open items below |
| 5 | WARNING | `outputs/planning/affine_value_pilot.json:headroom.yield_response_is_load_bearing` | The "EVPI moves 3.2× without `yield_response`" claim exists only as a prose string; no machine-checkable companion scalar field lets a reader recompute the ratio independently | Test Results Analyzer | **Accepted, not fixed** — see Open items below |
| 6 | WARNING | `outputs/planning/affine_value_pilot.json:verdict` | Top-level single-token `verdict="PROCEED"` conceals the per-arm split (surrogate RESIZE at n=24, physics PROCEED) that `verdict_detail.per_design_n` correctly carries — well-documented in prose and correctly handled downstream (Plan 05-02 used n=30), but a latent trap for a future automated consumer that trusts the single field | Test Results Analyzer | **Accepted, not fixed** — see Open items below |
| 7 | SUGGESTION | `src/greenflux/studies/multistage_value.py:423-512` | `excluded_path_indices` stays populated while `n_excluded` is forced to 0 when `exclude_non_optimal=False` — the two fields diverge in meaning depending on the flag; not a bug, a minor readability trap | Senior Developer | Noted, not actioned (style-only) |
| 8 | SUGGESTION | `src/greenflux/studies/multistage_value.py` (whole file) | 1419 lines in one module; well-organized today, but a future growth trigger for splitting into `statistics.py`/`rows.py`/`plants.py` | Senior Developer | Noted, not actioned (no current need — Phase 8's reuse found no friction) |

## Open items (accepted, not fixed — rationale)

Findings 4-6 are all **schema/API-surface improvements to already-shipped, tracked artifacts and a
frozen script**, not correctness defects — every reviewer who found one explicitly called it
non-blocking, and fixing them now carries real, asymmetric risk against a thin benefit:

- **Finding 4** (private-import leak): the reviewer's own assessment is "low-blast-radius
  (script-only, frozen `src/`)," and Phase 8's later reuse of the exact same module went through
  the **public** API alone with zero friction — direct evidence the boundary is sound for real
  consumers, and that this script's workaround was a one-off need, not a symptom of a missing
  primitive. Adding a new public `multistage_value.py` API now, after Phase 8 has already built on
  the current surface, is exactly the kind of scope-expanding "fix" CLAUDE.md's Function Design
  section warns against absent a second consumer that needs it.
- **Findings 5 and 6** (artifact schema gaps): both artifacts (`affine_value_pilot.json`) are
  tracked, `.gitignore`-negated deliverables per this project's own convention ("a committed
  artifact, not a transient output"), and were **already correctly consumed downstream** despite
  the gap — Plan 05-02 read `verdict_detail.per_design_n`, not the misleading top-level `verdict`,
  and no phase claim rests on the unverifiable 3.2× figure. Mutating a historical, already-relied-
  upon artifact's schema after the fact to add fields nothing currently needs is revising a record
  rather than fixing a defect, and risks a downstream reader (any future script parsing this exact
  file) silently disagreeing with a re-run.

All three are recorded here, in the tracked review record, specifically so they are not
re-discovered as new findings by a future review — carry them into any future phase that touches
`multistage_value.py`'s public surface, `affine_value_pilot.json`'s schema, or
`run_affine_value_surrogate.py`.

## Success criteria — re-verified independently this cycle

| # | Criterion (`ROADMAP.md` Phase 5) | Evidence |
|---|---|---|
| 1 | Paired difference against `stochastic_mpc` with a standard error, on both plants | Surrogate n=30 mean=0.6050288848438465 t=10.32 p=3.21e-11; physics n=65 mean=1.0491500452330136 t=15.41 p=3.19e-23 — both recomputed independently from raw checkpoints, bit-identical to the artifact |
| 2 | `mode_divergence` confirms the modes commit different plans | `mode_divergence.scope=surrogate_only` present and correctly scoped (physics excluded, documented process-pool limitation) |
| 3 | Explicit go/no-go on SDDP, with the EVPI/VSS headroom as the gap-fraction denominator | `RP=-13.802156, EEV=-14.256911, WS=-13.280207` → `EVPI=0.521948, VSS=0.454755`, both recomputed exactly from the three raw primitives, not assumed from the textbook formula |

## Post-review polish

None run — `settings.review.polish` was not configured and Phase 5's own code (already reused
cleanly by Phase 8) did not need a general cleanup pass; the one style-only finding (#7) was left as
a noted suggestion rather than triggering a separate polish agent for a single-line clarification.

## Outcome

Phase 5 review **PASSED** after one cycle. Every headline scientific claim (`AFFINE_VALUE_MEASURED`
on both plants, the `L=1`-beats-`L=2` finding, the EVPI/VSS headroom, the perfect-foresight puzzle
resolution) was independently re-derived by at least one reviewer from raw data, not merely
re-read from the artifacts' own summary fields, and held exactly. Three low-severity documentation/
type-hint defects were fixed in this cycle; three artifact/API-surface improvements were
consciously accepted rather than fixed, for the reasons above, and are carried forward as recorded
open items rather than silently dropped.
