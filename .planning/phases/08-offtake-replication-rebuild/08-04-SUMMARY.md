# Plan 08-04 — Summary: R10's finding written into both studies' own READMEs

**STATUS: COMPLETE**

Prose-only. `git status --porcelain` shows exactly two modified files —
`studies/offtake_two_layer/README.md` and `studies/offtake_two_layer_agc/README.md` — nothing
else. `git diff --quiet` over every `files_forbidden` path (`src/`, `tests/`, `examples/`, both
`study.json` files, both replication artifacts, `docs/`, `.planning/`) → exit 0. All five
`verification_commands` pass.

## What was added to each README

Both READMEs' existing `## Results` section was extended, in place, using the existing table
conventions — no new format invented:

1. **Summary table**: two new columns, `adaptive_mpc` (raw mean margin) and `paired vom` (value of
   multistage: `adaptive_mpc` − `stochastic_mpc`, in the same `+X.XXX ± se (N σ)` notation as the
   existing `paired vos`), placed beside the existing `deterministic`/`stochastic`/`gain`/
   `paired vos`/`win rate` columns.
2. **Mechanism paragraph** ("`paired vom` — value of multistage"), naming the mechanism
   (`adaptive_mpc` carries an affine, `L=1`-lookback decision rule inside the LP; `stochastic_mpc`
   is the same two-stage program the rest of the table measures) and reporting the % of own
   baseline and win rate.
3. **Two required disclosures**, stated as prose immediately below the new numbers in both READMEs
   (not a footnote, not omitted): (a) `adaptive_mpc`/`paired vom` come from a different pipeline
   and sampler (`multistage_value.py`, `use_weather_process=True`) than `deterministic`/
   `stochastic`/`paired vos` (`run_stochastic_mpc_study`, `use_weather_process=False`) — the two
   pipelines' own paired `stochastic_mpc` baselines differ from the table's printed `stochastic`
   column by roughly 3–20% depending on cell, and `adaptive_mpc − stochastic` computed off the
   table's own printed columns does **not** reproduce `paired vom`; (b) `paired vom`'s `± se` uses
   the sample sd (`statistics.stdev`) while `paired vos`'s uses the population sd
   (`statistics.pstdev`) — ~0.8% different at n=60, ~2.1% at n=24.
4. **Detailed per-mode table**: an `adaptive_mpc` row added per plant with margin/sd/worst filled
   in from the artifact; revenue/penalty/gas/electricity/P(miss) cells are marked `—` with an
   explicit note that `multistage_value.PairedRow` records margin only — this is a real gap in
   what the pipeline captures, not a fabricated/interpolated zero.
5. **Mode divergence** stated plainly per study: surrogate 100% (60/60) on both studies; physics
   not computable on either (process-pool limitation, same one already documented for the existing
   physics rows).
6. **Manuscript-implication paragraph**, reading each study's own "Where this came from" section
   first: the manuscript's replicated result was built on a two-stage (open-loop-per-replan)
   planner, exactly `stochastic_mpc`; `vom` measures what that restriction cost on the manuscript's
   own instance. Stated where the data supports it (both `offtake_two_layer` cells); stated as
   explicitly unresolved where it does not (`offtake_two_layer_agc` physics).
7. **"Against the companion study"** section in both READMEs: a new `vom` row added to the existing
   cross-study comparison table, plus a prose paragraph stating explicitly whether `vom` agrees or
   diverges between the two seasons — mirroring the section's own established habit of naming
   `value_of_feedback`'s sign flip.

`offtake_two_layer_agc`'s Results section additionally carries the required tail-concentration
finding for its physics arm (six of 24 paths, 25%, carrying large negative differences summing to
−180.61, all `solve_status=optimal` on both arms; the other 18 sum to +17.97) — reported as a
primary finding, not smoothed into the aggregate.

## The `vom` numbers (all sourced from the two tracked artifacts, independently recomputed)

| study | plant | n | vom mean | se | σ (t) | 95% CI | % of own baseline | verdict |
|---|---|---|---|---|---|---|---|---|
| `offtake_two_layer` | surrogate | 60 | +0.827 | 0.086 | +9.6 | [0.655, 0.999] | +8.0% | beats |
| `offtake_two_layer` | physics | 24 | +1.016 | 0.266 | +3.8 | [0.465, 1.567] | +12.0% | beats |
| `offtake_two_layer_agc` | surrogate | 60 | +3.429 | 0.484 | +7.1 | [2.460, 4.397] | +12.5% | beats |
| `offtake_two_layer_agc` | physics | 24 | −6.777 | 3.764 | −1.8 | [−14.563, 1.010] | −30.1% | **not distinguishable from zero at n=24** (MDE=11.01) |

Independent recompute performed for both artifacts (not transcription): (a) `adaptive_mpc` mean −
`baseline_stochastic_mpc` mean reproduces `paired.mean` to full float precision on all four cells;
(b) the AGC physics 95% CI was reconstructed from `mean`, `se`, `df=23` via the t-distribution in a
fresh process (t-critical 2.0687) and matched the artifact's `ci95_low`/`ci95_high` bit-for-bit.

## Do the two studies agree?

**On the surrogate plant, yes** — both studies resolve `vom` cleanly positive, same order of
magnitude (+8.0% falling light, +12.5% rising light), unlike `value_of_feedback`, which flips sign
between the two seasons. **On physics, the two studies diverge, but not by a clean sign flip**:
`offtake_two_layer`'s physics `vom` is a well-resolved win (+12.0%, +3.8σ, CI excludes zero);
`offtake_two_layer_agc`'s physics `vom` has a negative point estimate (−30.1%) but a 95% CI that
includes zero — an honest null at n=24, not a proven loss, and one whose negative point estimate is
concentrated in 6 of 24 paths rather than spread evenly.

## The overall R10 answer (for `PROJECT.md`'s Answered section)

R10 asked what the manuscript's own two-stage (open-loop-per-replan) planning approximation cost on
the manuscript's own two replicated instances, measured against an affine multistage decision rule.
The answer is mixed, not uniform: on `offtake_two_layer` (falling-light GreenLight season), the
two-stage restriction cost a well-powered **+8.0% (surrogate) to +12.0% (physics)** of the
`stochastic_mpc` baseline — a clear, resolved win for the multistage rule on both plants. On
`offtake_two_layer_agc` (rising-light AGC season), the same restriction cost a well-powered
**+12.5%** on the surrogate plant, but on physics the result is genuinely inconclusive at n=24 (95%
CI [−14.56, +1.01], point estimate negative and concentrated in a 25% tail of paths) — not a loss,
not a null, but an honest "cannot resolve at this sample size." R10 is answered completely on one
instance and partially on the other; both are valid, reportable outcomes of this measurement, and
neither is softened toward the other.

## Files

- `/home/lirei-lenovo/lirei/greenhouses/studies/offtake_two_layer/README.md` — updated (`## Results`
  section: summary table, mechanism paragraph, disclosures, detailed table, mode divergence,
  manuscript-implication paragraph, "Against the companion study" `vom` row and agreement prose).
- `/home/lirei-lenovo/lirei/greenhouses/studies/offtake_two_layer_agc/README.md` — same treatment,
  plus the physics tail-concentration finding.

## Verification commands run

| command | result |
|---|---|
| `grep -q 'adaptive_mpc\|multistage' studies/offtake_two_layer/README.md` | PASS |
| `grep -q 'adaptive_mpc\|multistage' studies/offtake_two_layer_agc/README.md` | PASS |
| `grep -qE 'paired .vom.\|value of multistage' studies/offtake_two_layer/README.md` | PASS |
| `grep -qE 'paired .vom.\|value of multistage' studies/offtake_two_layer_agc/README.md` | PASS |
| `git diff --quiet -- src/ tests/ studies/offtake_two_layer/study.json studies/offtake_two_layer_agc/study.json examples/` | PASS (exit 0) |
| `git diff --quiet` over full `files_forbidden` list (incl. both replication artifacts, `docs/`, `.planning/`) | PASS (exit 0) |
| `git status --porcelain` | only the two target README files modified |
| independent recompute: `adaptive_mpc.mean − baseline_stochastic_mpc.mean == paired.mean` (both artifacts, both plants) | bit-identical |
| independent recompute: AGC physics 95% CI from `mean`/`se`/`df` via t-distribution, fresh process | bit-identical to artifact's `ci95_low`/`ci95_high` |
