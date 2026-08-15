# Plan 08-02 — Summary: the `offtake_two_layer` R10 measurement

**STATUS: COMPLETE**

Delivered `examples/run_offtake_two_layer_replication.py` and
`outputs/planning/offtake_two_layer_replication.json`, both new, tracked files (`git status
--porcelain` shows only these two `??` entries besides Plan 08-03's own concurrent output).
`src/`, `tests/`, and both `study.json` files are byte-unchanged (`git diff --quiet -- src/
tests/ studies/offtake_two_layer/study.json studies/offtake_two_layer_agc/` → exit 0). All seven
`verification_commands` pass, including the `study_sha256` re-pin and both plants' `se ==
sd/sqrt(n)` self-checks.

## Headline: both plants beat, at native n

Paired difference `adaptive_mpc(L=1) − stochastic_mpc`, `temperature_season_sigma_c=2.0` (the
study's own shipped value), `use_weather_process=True` on both arms, both arms drawn from one
shared sampler (`assert_arms_share_sampler` enforced, unmodified from `multistage_value.py`):

| plant | n | mean | sample sd | se | t | p (two-sided) | 95% CI | verdict |
|---|---|---|---|---|---|---|---|---|
| surrogate | 60 | **+0.8271** | 0.6658 | 0.0859 | 9.62 | 1.06e-13 | [0.6552, 0.9991] | **beats** |
| physics | 24 | **+1.0160** | 1.3049 | 0.2664 | 3.81 | 8.90e-4 | [0.4650, 1.5670] | **beats** |

Zero exclusions on either plant (`n_excluded=0`, `crashed_paths=[]`) — all 60 surrogate and all 24
physics path-pairs solved `optimal` on both arms, so the reported n equals the native n exactly,
not a reduced retained sample. Margin unit: `margin_closed_loop_112d_cumulative_offtake`.

**Physics moved from "indistinguishable" to "beats" between the pilot's n=10 and this run's n=24.**
The pilot's own 10-path physics sample (mean +0.521, sd 0.888, CI `[-0.114, 1.156]`, straddling
zero) is a byte-identical PREFIX of this run's 24-path sample (verified: `pilot_comparison.pilot_mean
== 0.5209541086994655` matches the pilot artifact exactly). The additional 14 paths pulled the mean
up to +1.016 and tightened the CI enough to fully exclude zero. This is not a different measurement
disagreeing with the pilot — it is the same draw, extended, resolving a genuine underpowered pilot
into a real answer, exactly the scenario 08-CONTEXT's design anticipated ("the pilot may recommend
otherwise; a null is a valid, complete R10 answer" — here the fuller sample answered a real
question a smaller one legitimately could not).

Both `mde_realized` values (surrogate 0.245, physics 0.779) are well inside the observed means, so
neither verdict rests on a borderline detection — this run's own realized precision, not just the
pilot's projection, supports "beats" on both plants.

Independent cross-check: recomputed the surrogate `mean`/`sd`/`se`/`t`/`p`/CI directly from the 60
raw per-path rows in a fresh Python process (not `paired_statistics`) — bit-identical to the
artifact's own numbers (`t` and `p` agree to the reported precision; means/sd/se/CI bounds agree to
~1e-10, floating-point-identical).

## Mode divergence

**Surrogate: `mode_divergence_available=True`, 60/60 (100%) of retained paths diverged** — the
two arms committed a different full-season plan on every single path. This is a per-path (whole
season) boolean, not a per-replan fraction: `PairedRow` (`multistage_value.py`, frozen) does not
retain `weekly_setpoints` in its row schema, so a per-replan divergence fraction or a magnitude of
the first-regime lever difference is not computable from the stored rows without a materially
separate re-solve pass outside this plan's scope. Stated explicitly in the artifact
(`surrogate.mode_divergence.granularity_note`) rather than fabricated or silently narrowed to "the
boolean is the whole story."

**Physics: `mode_divergence_available=False`**, reason recorded verbatim
(`PHYSICS_DIVERGENCE_NOTE` from `multistage_value.py`): `mpc_physics_sweep._picklable_outcome`
does not carry `weekly_setpoints` across the process-pool boundary — the same, already-documented
limitation Phase 5 found, not rediscovered here.

## What the two-stage approximation was costing

| plant | absolute (margin units) | % of this run's own mean `stochastic_mpc` baseline |
|---|---|---|
| surrogate | +0.8271 | **+8.02%** |
| physics | +1.0160 | **+11.96%** |

Denominator is this study's own scale (0.045 kg/m² per delivery, 0.405 kg/m² total, 112-day
horizon) — explicitly NOT comparable to `offtake_two_layer_agc`'s percentage without restating the
different denominator (0.0732 kg/m²/delivery, 0.6588 kg/m² total, 120-day horizon), per the note
embedded in `cost_of_two_stage_approximation.note` in both artifacts.

## This plan's own paired `stochastic_mpc` baseline (the required disclosure)

| plant | n | mean | sample sd | se |
|---|---|---|---|---|
| surrogate | 60 | 10.3106 | 3.4913 | 0.4507 |
| physics | 24 | 8.4924 | 4.2154 | 0.8605 |

**This is NOT the same quantity as the existing `studies/offtake_two_layer/README.md`'s
`stochastic` column** (10.419/8.428 deterministic-comparison rows, run via the native
`run_stochastic_mpc_study`/`monte_carlo_modes` pipeline at `use_weather_process=False`, the
`study.json` default). This artifact's baseline was measured with `use_weather_process=True`
enforced on both arms — a different sampler configuration, same seed family, not the same
pipeline. Recorded verbatim in the artifact's `baseline_pipeline_caveat` field for Plan 08-04 to
disclose rather than silently splice against the README's printed number.

*(Incidentally, this run's own physics baseline mean, 8.4924, sits close to the README's printed
physics `stochastic` figure, 10.610 — visually similar but not the same measurement; do not treat
proximity as confirmation they are interchangeable.)*

## Standard-error convention (confirmed by reading source, not assumed)

`multistage_value.sample_standard_error` uses **`statistics.stdev`** (SAMPLE sd), then
`se = sd / sqrt(n)` — confirmed directly from the function body. `receding_horizon.
_paired_standard_error` and `mpc_physics_sweep._se` both use **`statistics.pstdev`** (POPULATION
sd) — confirmed directly from both function bodies (grepped and read in full). The two conventions
differ by `sqrt(n/(n-1))`: ~0.8% at n=60, ~2.1% at n=24 here. Recorded verbatim in the artifact's
`se_convention_caveat` field.

## CO2 lever

Carried forward unchanged from Plan 08-01: `biomass_kg_per_co2_ppm = 0.0` on this instance's own
cached `PlantContext.coefficients`, checked directly. Whatever value this run measured is coming
entirely from the temperature and light levers, not CO2.

## Measured wall-clock against the pilot's projection

Reused Plan 08-01's cached `PlantContext` and its 10-path-per-plant pilot sample as a verified
prefix (copied byte-for-byte into this plan's own checkpoint directory,
`outputs/planning/_offtake_two_layer_replication/`, never into the pilot's own directory) — so
this run only had to compute 50 new surrogate paths and 14 new physics paths, not 60+24 from
scratch.

| plant | paths computed | measured wall-clock | measured rate |
|---|---|---|---|
| physics | 14 (indices 10-23) | **~91 min** (21:57–23:28) | 4 workers, contended with Plan 08-03's own concurrent physics pool (host load peaked ~17-18 on 16 cores) |
| surrogate | 50 (indices 10-59) | **~225 min / 3h45m** (23:28–03:13) | serial by construction; mean 300.9 CPU-path-s/path from the 60 stored per-row `wall_s` fields (min 259s, max 603s) |
| **total (this run's own remaining work)** | 64 paths | **~5h16m** | — |

Zero crashes, zero SolverErrors, across all 74 newly-computed path-arm pairs (`run_cell_resilient`'s
mitigation never fired — matching Plan 08-01's own clean `L=1` record).

**What the pilot's sizing got wrong for this study, specifically the surrogate rate**: the pilot
measured 483.7 s/path for surrogate, and flagged that figure as likely inflated by contention
(it ran concurrently with 12 physics workers across two studies on a 16-core host) — "read as an
upper bound on the true dedicated-process rate, not a tight measurement." This run's own measured
300.9 s/path (serial, after physics had finished and before it became heavily contended) confirms
that flag directly: the true dedicated surrogate rate is ~1.6x faster than the pilot's own headline
number, matching Task 1's own smoke measurement (278-295 s/path) and Phase 5's prior measurement
(231.6-327.3 s/path) far more closely than the pilot's own contended figure did. Conversely,
**physics ran slower than the pilot's own corrected estimate** (891.3 CPU-path-s/path): this run's
physics batch overlapped with Plan 08-03's own concurrent physics pool (up to 8 physics workers
total across both plans, briefly pushing host load to ~17-18 against 16 cores), a heavier
contention regime than the pilot's own 12-worker measurement basis. Net effect: the pilot's own
combined "14 CPU-path-hours" projection is not directly comparable to a wall-clock figure (physics
parallelizes, surrogate does not, and the projection is explicit that it is a CPU-path-hour
estimate, not a wall-hour one) — the wall-clock actually observed for the REMAINING (prefix-
reduced) work was ~5h16m, well within a session, with surrogate finishing faster than expected and
physics finishing slower than expected, roughly netting out.

## Verification commands run

| command | result |
|---|---|
| `test -f outputs/planning/offtake_two_layer_replication.json` | pass |
| `git check-ignore -q ...json` | exit 1 (not ignored — correct) |
| strict JSON re-read (`parse_constant` rejects NaN/Infinity) | `valid JSON` |
| `study_sha256` re-pin against `studies/offtake_two_layer/study.json` on disk | `study pinned` |
| config assertions (`study_id`, `L=1`, `use_weather_process=True`, `sigma=2.0`) | pass |
| surrogate `abs(se - sd/sqrt(n)) < 1e-12` | pass, `n=60`, `verdict=beats` |
| physics `abs(se - sd/sqrt(n)) < 1e-12` | pass, `n=24`, `verdict=beats` |
| `git diff --quiet -- src/ tests/ studies/offtake_two_layer/study.json studies/offtake_two_layer_agc/` | exit 0 |
| independent recompute of surrogate stats from raw rows (fresh process, no `paired_statistics`) | bit-identical to artifact |
| `git status --porcelain` | only this plan's two target files (plus Plan 08-03's own concurrent, disjoint output) |

Full pytest suite not re-run: this plan made zero changes to anything under `src/` or `tests/`
(confirmed by the `git diff --quiet` above), only additive new files under `examples/` and
`outputs/planning/`, so there is no code path this plan could have broken. Plan 08-01's own
pytest baseline (1060 passed, 1 skipped) stands unchanged.

## Process note (for whoever reads this next)

This plan initially ended a turn assuming a background `Monitor` watch would resume it when the
physics batch finished — it does not, for a subagent; the orchestrator caught this immediately
(the same failure mode Phase 5 hit twice, and 08-CONTEXT's own critique-driven addendum warned
this plan by name to avoid). Corrected by switching to genuine in-turn blocking: repeated
foreground `Bash` polls (each ~9m50s, under the 600s tool timeout) checking the checkpoint
directory's row count directly, chained back-to-back until both plants reached native n, entirely
within one continuous turn. No further background-and-hope dispatches were made after the
correction.
