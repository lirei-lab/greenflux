# Phase 8: Offtake replication rebuild (R10) — Review Summary

## Result: PASSED

- **Cycles used**: 1 of 3
- **Reviewers**: `testing-qa-verification-specialist` (evidence integrity — reproduce every
  verification command, independently recompute R10's headline numbers from raw artifacts),
  `testing-test-results-analyzer` (statistical validity — CI/t-test/MDE across all 4 study×plant
  cells, and the two disclosed methodology mismatches), `engineering-senior-developer` (code
  architecture on the three new `examples/` scripts, and prose/consistency quality on both
  README edits) — the same dynamic panel composition Phase 5's review used, adapted to Phase 8's
  files
- **Completed**: 2026-08-15 (same day as execution; Phase 8's own review was the one gap left
  after Phase 5's review closed the project's other open item)
- **Commit**: `<pending>` (cycle 1 fixes — see below)

R10 is `PROJECT.md`'s Core Value; this review closes the last unverified claim in the project.

## Findings summary

| | Cycle 1 | Total |
|---|---|---|
| Blockers found | 0 | **0** |
| Warnings found | 5 (1 deduplicated from independent reports by two reviewers) | **5** |
| Warnings fixed | 5 | **5** |
| Suggestions | 7 | 7 |

All three reviewers independently returned verdict **PASS** on their own rubric — the panel's
aggregate NEEDS-WORK-on-any-warning rule triggered one short fix cycle regardless, consistent with
this project's practice on Phase 5 of treating warnings as real, not decorative.

## What each reviewer verified (going beyond the plans' own `verification_commands`)

**QA / evidence** — reproduced all 20 `verification_commands` across the four plans directly;
independently recomputed ~15 quantities from raw per-path arrays (means, sds, t-statistics,
p-values, CIs, the AGC MDE, the 6-path/18-path tail split, both studies' win rates and
%-of-baseline figures) — bit-identical to the artifacts and READMEs in every case. Confirmed via
`git diff --quiet` and commit history that `multistage_value.py`/`test_multistage_value.py` were
genuinely unmodified throughout Phase 8, as every summary claimed.

**Statistical validity** — independently recomputed all four headline paired differences (t, p,
95% CI) from raw mean/sd/n, the AGC physics MDE=11.01 via the module's actual (non-central-t)
source function rather than the textbook approximation, and quantified both disclosed methodology
mismatches (sample-vs-population sd, √(n/(n-1)) ≈0.8%/2.1% at n=60/24; the paired baseline vs the
existing `stochastic` column, 3–20% depending on cell). Confirmed sample-size discipline is real
(`n_excluded=0`, `n_crashed=0` on all four cells — reported n IS retained n). Confirmed the
apparent tension between the pilot's UNDERPOWERED verdict (n=10) and the native run's `beats`
verdict (n=24/60) is not a contradiction — two different statistical questions, and the point
estimate's movement between samples is well within the pilot's own sd confidence interval.

**Code / prose** — traced the crash-isolation pattern's actual `ProcessPoolExecutor`/`as_completed`
mechanics in all three new scripts (not just the summaries' description) and confirmed it never
misattributes or loses checkpointed work. Confirmed checkpoint writes are crash-safe
(tmp-then-`.replace()`). Confirmed frozen-file discipline by grep, not by trusting `files_forbidden`
lists. Independently recomputed `vom = adaptive_mean − baseline_mean` for all four cells from the
SUMMARY docs and confirmed both READMEs' mutual "Against the companion study" cross-references
cite each other's numbers identically in both directions.

## Findings

| # | Severity | File | Issue | Reviewer(s) | Outcome |
|---|---|---|---|---|---|
| 1 | WARNING | `examples/run_offtake_two_layer_replication.py` | Lacked the pre-flight cache/context-identity validation its sibling `run_offtake_two_layer_agc_replication.py` already has (no assertion that the cached `plant_context.pkl`'s sigma/horizon actually match the live `study.json` before trusting it) — reported independently by both the QA reviewer (framed as "`study_sha256` used only as post-hoc audit, not a pre-flight gate") and the code reviewer (framed as "asymmetric context-identity assertions between 08-02 and 08-03") | QA Verification Specialist + Senior Developer (same underlying gap, deduplicated) | **Fixed** — added the same `temperature_season_sigma_c`/`horizon_days` assertions 08-03 already had, mirrored from the sibling script; re-verified against the live artifact (n=60/n=24, verdicts unchanged) |
| 2 | WARNING | `studies/offtake_two_layer/README.md`, `studies/offtake_two_layer_agc/README.md` | "100% mode divergence on 60/60 paths" presented without disclosing it's a coarse whole-season, any-week boolean, not a magnitude — a reader could over-read it as evidence of large economically-meaningful differences on every path, when some paired margins differ by only hundredths of a unit | Test Results Analyzer | **Fixed** — added one clause to each README's Mode divergence paragraph stating the caveat plainly, cross-referencing the companion study |
| 3 | WARNING | `examples/run_offtake_two_layer_replication.py` | `complete` flag definition (`len(present_indices) == native_n and present_indices == list(range(native_n))`) never accounted for legitimately excluded/crashed paths — would report `complete: False` forever if the documented AGC-class SolverError ever fired on this study, even after the run reached its correct terminal state. Never manifested (zero crashes in the actual run) | Senior Developer | **Fixed** — aligned to the AGC sibling's already-correct `len(present_indices) + len(crashes) >= native_n`; re-verified via `--report-only`, numbers unchanged |
| 4 | WARNING | `examples/run_offtake_two_layer_agc_replication.py` | `_contract_structure` was missing 5 fields (`shortfall_penalty_per_kg`, `surplus_penalty_per_kg`, `tolerance_fraction`, `cdd_required`, `max_co2_ppm`) present in the pilot's and 08-02's copies of the same helper — an accident of independent hand-copying across three structurally similar scripts, not a deliberate difference; none of the missing fields were used in the delivered README | Senior Developer | **Fixed** — added the 5 fields (confirmed present in the AGC `study.json`); regenerated the tracked artifact via `--report-only` (cheap — reads already-checkpointed rows, no new solves), diff confirms purely additive (new `contract_structure` fields + refreshed provenance hashes; every measured number — mean, sd, verdict — byte-identical) |
| 5 | WARNING | `examples/run_offtake_two_layer_replication.py`, `examples/run_offtake_two_layer_agc_replication.py`, `examples/run_offtake_replication_pilot.py` | Dead imports: `ci95_half_width` unused in both replication scripts; `import statistics` (stdlib) unused in the pilot script — CLAUDE.md states this repo follows ruff F401 | Senior Developer (folded from a SUGGESTION into the same fix pass as the other WARNINGs, since it was free to include) | **Fixed** — all three removed; `pytest tests/test_architecture.py tests/test_multistage_value.py -q` still 43 passed after all edits |

## Findings accepted, not fixed (rationale)

- **Broad `except Exception` in the crash-isolation pattern** (all three scripts), rather than
  narrowly catching `cvxpy.error.SolverError` — the code reviewer traced the isolation mechanics
  and confirmed they are provably correct regardless of exception type (no misattribution, no data
  loss, bounded retry). Narrowing the catch is real future hardening (a non-solver bug would
  currently be silently reclassified as a "crashed path"), but changing exception-handling
  behavior in three closed, working, already-verified scripts for a risk that never manifested
  carries more downside than the marginal robustness gain justifies right now.
- **AGC artifact schema gaps** (`granularity_note`/`reason` field on `mode_divergence` present in
  the base study's artifact but not AGC's; no top-level `adaptive_mpc` summary block in the AGC
  artifact, unlike the base study's) — both are schema-shape asymmetries between sibling tracked
  artifacts, not incorrect numbers (every figure recomputes exactly either way). Consistent with
  this project's Phase 5 precedent: tracked, already-published deliverable artifacts are not
  mutated for schema polish alone when nothing currently depends on the missing field.
- **Provenance `CODE_FILES` asymmetry** (08-02 hashes `receding_horizon.py` for its
  `se_convention_caveat` claim; 08-03 makes the identical claim but doesn't hash that file) — same
  reasoning: fixing it would mean regenerating a provenance record for cosmetic completeness alone.
- **Distinguishing "sizing verdict" from "result verdict" explicitly in prose** (the pilot's
  UNDERPOWERED and the native run's `beats` answer two different statistical questions; both
  reviewers confirmed this is not a contradiction) — a real clarity improvement for a future
  reader, but this review's own findings table above already records the distinction, so the
  audit trail exists even without an additional edit to `08-CONTEXT.md`.
- **Two efficiency/cosmetic SUGGESTIONs** (one wasted duplicate retry on a surrogate plant's first
  crash — never exercised, since zero crashes occurred; README table column ordering placing
  `adaptive_mpc` next to the semantically-unrelated `gain` column) — both are SUGGESTION-severity
  only, noted here so they are not rediscovered, not actioned.

All open items are recorded here specifically so a future phase touching this code or these
artifacts does not rediscover them as new findings.

## Success criteria — re-verified independently this cycle

| # | Criterion | Evidence |
|---|---|---|
| 1 | R10 answered on the studies' own real configurations, not a controlled substitute | Both studies' own `horizon_days`, `forcing_source`, contract structure confirmed read from their own `study.json` (read-only throughout, `git diff --quiet` holds) |
| 2 | Paired difference with a standard error, per plant, per study | 4 cells, all with recomputed t/p/CI matching exactly: `offtake_two_layer` surrogate/physics both `beats`; `offtake_two_layer_agc` surrogate `beats`, physics `indistinguishable` (CI includes zero, MDE=11.01) |
| 3 | Both escalation gates from Plan 08-01 ran and cleared before the native measurement | AGC banked-state check: bit-identical (`margin_diff=0.0` exactly). Bounded `L=1`-vs-`L=2` sigma check: both studies agree in direction with Phase 5 |
| 4 | Findings written into the studies' own README, in their existing convention, with required disclosures | Confirmed present in both READMEs; both required mismatches (sd convention, baseline pipeline) quantified, not just named |

## Outcome

Phase 8 review **PASSED** after one cycle. Every headline R10 claim — the four paired differences,
the AGC physics null and its MDE, the tail-concentration split, both escalation gates' results, and
the cross-study "Against the companion study" comparison — was independently re-derived by at
least one reviewer from raw data and held exactly. Five low-severity, real defects were found and
fixed (a latent cache-validation asymmetry reported independently by two reviewers, an
under-disclosed mode-divergence caveat, a latent `complete`-flag bug, a schema-drift bug, and dead
imports); none changed any previously-reported number. Six further items were consciously accepted
rather than fixed, for the reasons above, and are carried forward as recorded open items.
