# Plan 08-03 — Summary: `offtake_two_layer_agc`'s own R10 measurement

**STATUS: COMPLETE**

Delivered `examples/run_offtake_two_layer_agc_replication.py` and
`outputs/planning/offtake_two_layer_agc_replication.json`. `src/`, `tests/`, both `study.json`
files, and `studies/offtake_two_layer/` are byte-unchanged (`git diff --quiet` over every
`files_forbidden` path exits 0; `git status --porcelain` shows only this plan's two new files,
plus Plan 08-02's own two new files from its concurrent run — nothing else). Targeted tests
(`tests/test_multistage_value.py tests/test_architecture.py`) → **43 passed**; the full suite was
not re-run because `src/`/`tests/` were never touched (confirmed by `git diff --quiet`), so Plan
08-01's own full-suite baseline (1060 passed, 1 skipped) still applies unchanged.

## Headline numbers

Single paired comparison, `adaptive_mpc(L=1)` − `stochastic_mpc`, both arms
`use_weather_process=True`, this study's own `temperature_season_sigma_c=2.0`,
`horizon_days=120`, `forcing_source=agc:Reference`. Native n throughout (60 surrogate, 24
physics, read from the study's own cached context, not hardcoded). **Zero exclusions and zero
crashes on either plant** — every one of the 84 path-arm cells solved `optimal` on both arms.

| plant | n | mean (adaptive − stochastic) | sample sd | se | t | p (two-sided) | 95% CI | verdict |
|---|---|---|---|---|---|---|---|---|
| surrogate | 60 | **+3.4286** | 3.7506 | 0.4842 | 7.081 | 1.97e-9 | [2.4597, 4.3975] | **beats** |
| physics | 24 | **−6.7766** | 18.4403 | 3.7641 | −1.800 | 0.0849 | [−14.5633, 1.0100] | **indistinguishable** (not distinguishable from zero at this n; MDE = 11.01) |

The physics MDE-realized (11.01, computed from THIS run's own n=24 and measured sd) sits between
the pilot's own projected MDE band (8.90 at the sd point estimate, 16.25 at the pessimistic upper
sd bound) — the pilot's projection was a reasonable guide, not a bad one, even though the pilot's
own n=10 sd point estimate itself moved from 14.91 to 18.44 as n grew to 24.

**This study's own paired `stochastic_mpc` baseline** (required disclosure, not just the
difference): surrogate mean **27.526** (sd 6.344, n=60); physics mean **22.527** (sd 9.994, n=24).
Both are THIS run's own paired baseline — same sampler, same seed, same paths as the adaptive arm
subtracted from it — and are NOT the same quantity as the existing README's `stochastic` column
(see caveats below).

## Mode divergence

Surrogate: **available, and 100% (60/60) of retained paths diverged** — the affine and two-stage
plans never coincided exactly on this instance's rounded weekly setpoints. Physics:
`mode_divergence_available: false`, reason recorded verbatim in the artifact
(`multistage_value.PHYSICS_DIVERGENCE_NOTE` — the process-pool payload does not carry
`weekly_setpoints` across the pool boundary), matching Plan 08-02's own limitation for
consistency across the two studies' artifacts.

## What the two-stage approximation was costing

- **Surrogate**: **+3.4286 margin units**, or **+12.46%** of this study's own mean
  `stochastic_mpc` baseline (27.526) — the affine rule beats the two-stage baseline, resolved to a
  95% CI that excludes zero (t=7.08, p≈2e-9). This is a smaller relative gain than the pilot's own
  n=10 read (+4.99, +12.46% is on THIS study's own contract notional, 0.0732 kg/m² per delivery,
  0.6588 kg/m² total — **not** `offtake_two_layer`'s scale, 0.045 kg/m² per delivery).
- **Physics**: **−6.7766 margin units**, or **−30.08%** of this study's own mean baseline
  (22.527) — negative, but the CI [−14.56, 1.01] contains zero, so this is reported as
  **not distinguishable from zero at n=24**, with MDE=11.01 stated beside it, per this project's
  null/negative-result discipline. It is NOT reported as "no effect" or as equivalence.

### The physics arm's negative mean is real but concentrated, not uniform — a primary finding

Sorting the 24 physics differences: `[-77.12, -36.10, -34.21, -17.91, -7.94, -7.32, -2.24, -0.58,
-0.24, -0.02, -0.01, 0.04, 0.51, 0.75, 0.93, 0.95, 1.04, 1.08, 1.41, 1.46, 2.08, 2.22, 2.86, 5.73]`.
**Six of 24 paths (25%) carry large negative differences** (path 18: adaptive=−89.08 vs
baseline=−11.96, difference −77.12; path 6: −36.10; path 9: −34.21; path 1: −17.91; plus two more
around −7 to −8) and together sum to **−180.61**. The **remaining 18 paths (75%) sum to +17.97**
(mean +0.998) — mildly positive, the same direction as the surrogate's own result. Every one of
these rows, including path 18's deeply negative adaptive-arm margin, reports `solve_status=optimal`
on BOTH arms — this is not a solver artifact, and it is not a single outlier: the pilot's own n=10
sample (which is the first 10 of these same 24 paths, a verifiable prefix) already contained 4 of
these same 6 large-negative paths (indices 1, 6, 9, plus the smaller −7.32 at index 0), so this
plan's own n=24 measurement **confirms and sharpens** the pilot's "live, unresolved possibility"
rather than resolving it toward zero. The affine rule's physics-arm risk profile on this instance
looks bimodal: usually a modest win, occasionally a large loss, and n=24 is not enough to say
whether that's a stable ~25% tail rate or noise around a smaller true rate — a genuinely open
question this plan does not have the mandate or the sample size to resolve further.

## CO2 lever

Fit to zero on this instance too (`biomass_kg_per_co2_ppm = 0.0`, checked directly against the
cached `PlantContext.coefficients`, matching Plan 08-01's own finding) — whatever value either arm
measured here came entirely from the temperature and light levers, not CO2.

## Wall-clock against the pilot's projection

Pilot's own projection for this study's native run: **14.15 CPU-path-hours** (60×469.18s
surrogate + 24×949.20s corrected physics, ÷3600). This run's measured wall clock for the new
compute (64 newly-solved path-arm cells, indices 10+ on both plants; indices 0-9 were Plan 08-01's
own pilot rows, copied byte-for-byte as a verified prefix rather than re-solved) was **≈2.0 hours**,
run under 7-9-way concurrency (up to 4 concurrent surrogate shards + up to 4 physics pool workers)
**shared with Plan 08-02's own concurrent run on the same 16-core host** (confirmed via `ps aux`
throughout: Plan 08-02's 4-worker physics batch was active for most of this run). 14.15 CPU-hours
at ~7-8x effective parallelism projects to ≈1.8-2.0 wall-clock hours, which matches what was
measured — the pilot's projection held up well once corrected for concurrency.

**One operational surprise the pilot did not anticipate**: partway through the run (~23:01-23:04),
all 5 of this plan's own background worker processes were terminated externally, simultaneously,
while Plan 08-02's own concurrent processes on the same host were unaffected — not a crash inside
the measurement code (no exception, no stack trace, no partial/corrupt checkpoint file), and not
the SolverError risk Plan 08-01 flagged. The checkpoint-per-path design absorbed this cleanly: 40/60
surrogate and 18/24 physics rows already on disk survived untouched, and the run was resumed by
re-launching only the missing indices. No data was lost, no path was silently re-solved, and no
row was fabricated. This is exactly the failure mode the resumable-checkpoint design (ported from
Plan 08-01's `run_offtake_replication_pilot.py`) exists for, and it is worth naming for whoever runs
compute batches next on this host: **background jobs can be terminated externally by something
other than the measurement code itself, independent of the SolverError risk**, and any long
unattended run on this host should assume that and checkpoint accordingly.

## What the pilot's sizing got wrong for this study

Not much. The pilot's own UNDERPOWERED verdict for the physics arm (relative precision 46.68% at
the lower sd bound, worse than the 20% target) was correct and is exactly what this run found:
the physics CI is wide and the difference is not distinguishable from zero. The pilot's projected
compute (14.15 CPU-path-hours) held up once corrected for this run's own concurrency level. The one
thing the pilot's n=10 sd point estimate (14.91) understated was this run's own n=24 sd (18.44) —
a 24% increase, consistent with the pilot's own stated chi-square 95% CI on the sd
([10.25, 27.21], i.e. [0.688x, 1.826x] of the point estimate) already bracketing this outcome; not
a surprise, just a reminder that a 10-path sd estimate is imprecise, exactly as the pilot itself
said.

## Standard-error convention disclosure (required)

Confirmed by reading `src/greenflux/studies/multistage_value.py`'s `sample_standard_error`
directly: it computes `statistics.stdev` (the **SAMPLE** standard deviation), then
`se = sd / sqrt(n)`. This is what every number in this artifact's `paired` and
`baseline_stochastic_mpc` blocks uses (self-check `abs(se - sd/sqrt(n)) < 1e-12` passes on both
plants). The existing `studies/offtake_two_layer_agc/README.md` "paired vos" figures were produced
by a **different** pipeline — `receding_horizon._paired_standard_error` and
`mpc_physics_sweep._se`, both of which divide the **POPULATION** standard deviation
(`statistics.pstdev`) by `sqrt(n)`. The two conventions differ by a factor of `sqrt(n/(n-1))` —
about 0.8% at n=60, about 2.1% at n=24 — small but real, and recorded verbatim in the artifact's
`se_convention_caveat` field for Plan 08-04 to use directly rather than rediscover.

## Baseline-pipeline disclosure (required)

Also recorded verbatim in the artifact's `baseline_pipeline_caveat` field: this run's own
`baseline_stochastic_mpc` block is measured by THIS run — the paired `stochastic_mpc` arm at
`use_weather_process=True`, same seed and paths as the adaptive arm subtracted from it. It is
**not** the same quantity as the existing README's `stochastic` column, which was produced by the
native `run_stochastic_mpc_study`/`monte_carlo_modes` pipeline at `use_weather_process=False`
(`study.json`'s default; the key is absent). A reader who tries to reconcile this artifact's paired
difference against the README's printed `stochastic` figure by subtraction will not recover this
artifact's own baseline, because they were never the same measurement.

## Comparison against Plan 08-02's `offtake_two_layer` result

`.planning/phases/08-offtake-replication-rebuild/08-02-SUMMARY.md` does not exist yet at the time
this summary was written (Plan 08-02 was still running its own physics batch, concurrently, on the
same host, as observed via `ps aux` throughout this plan's execution). Per this plan's own
instruction, this comparison is skipped rather than waited on or guessed at — Plan 08-04 (Wave 3,
which depends on both 08-02 and 08-03) is where that comparison belongs.

## Provenance

`git_commit=e1b62979e3ccb37984aa49e069c902118ace560e` (`git_dirty=true` — Plan 08-02's own
concurrent untracked files were present in the working tree at measurement time, not this plan's
own uncommitted changes to any forbidden path). Solver `HIGHS 1.15.1` via `cvxpy 1.9.2`, `scipy
1.17.1`, `numpy 2.4.6`, Python on `Linux-5.15.0-181-generic-x86_64`, 16 cores. `study_sha256`
re-verified against `studies/offtake_two_layer_agc/study.json` on disk at write time (verification
command passes). `allow_nan=False` throughout; the artifact re-reads its own strict JSON with a
non-finite-literal guard before this script reports success.

## Files

- `/home/lirei-lenovo/lirei/greenhouses/examples/run_offtake_two_layer_agc_replication.py` — the
  measurement script (391 lines), drives `multistage_value.measure_paired_difference` directly
  (never a private reimplementation), reuses Plan 08-01's cached `PlantContext` read-only, extends
  Plan 08-01's own 10+10 pilot rows as a verified prefix rather than re-drawing them, and ports
  (does not import, since the source file is `files_forbidden`) the resilient
  crash-isolating/checkpointing pattern from `examples/run_offtake_replication_pilot.py`.
- `/home/lirei-lenovo/lirei/greenhouses/outputs/planning/offtake_two_layer_agc_replication.json` —
  the tracked result: full per-path rows (all 84, `mode_divergence_available` on every row), paired
  statistics with verdict/MDE/CI per plant, baseline-arm statistics, cost-of-two-stage in absolute
  and relative terms, mode-divergence summary, contract structure, CO2-lever observation, both
  required disclosure caveats verbatim, and full provenance.
- `/home/lirei-lenovo/lirei/greenhouses/outputs/planning/_offtake_two_layer_agc_replication/` —
  this plan's own checkpoint directory (84 row files, 0 crash files), gitignored, not part of the
  tracked artifact but left in place as the auditable raw evidence behind it.
