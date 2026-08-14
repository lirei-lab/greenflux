# Plan 08-01, Task 2 — Summary: the dual-instance pilot

**STATUS: COMPLETE**

Delivered `examples/run_offtake_replication_pilot.py` and `outputs/planning/offtake_replication_pilot.json`.
Both are new, tracked files (`git status --porcelain` shows only these two `??` entries; every
forbidden target — both `study.json` files, `.gitignore`, `analysis/`,
`studies/{params,planning_common,runners,mpc_physics_sweep}.py`, `multistage_value.py` — is
byte-unchanged, verified by `git diff --quiet`). `tests/test_multistage_value.py
tests/test_architecture.py` → **43 passed** (Task 1's own baseline, unchanged). Full suite →
**1060 passed, 1 skipped** (Task 1's own baseline, unchanged).

## The two verdicts

| study | surrogate verdict | physics verdict | **overall verdict** |
|---|---|---|---|
| `offtake_two_layer` | RESIZE | UNDERPOWERED | **UNDERPOWERED** |
| `offtake_two_layer_agc` | RESIZE | UNDERPOWERED | **UNDERPOWERED** |

The overall verdict is the WORSE of the two plants' own verdicts (severity `UNDERPOWERED >
RESIZE > PROCEED`): a study is not adequately powered at its native n if either arm is not.
`BUDGET_EXCEEDED` is never emitted by this pilot — see "the n Plan 08-02/08-03 should use," below.

This is a **real, informative UNDERPOWERED**, not a coin flip: it rests on a genuine, independently
measured physics sd on 10 real physics paths per study — exactly the floor this plan's must_haves
required precisely so this reading would not repeat Phase 5's own n=2–3 physics under-sampling
(which produced no usable sd information at all). Both physics sds here are real numbers with real
chi-square intervals, and both intervals sit well above the 20% relative-precision target even at
their *lower* bound.

## The numbers behind each verdict

Sizing rule reused **unchanged** from Phase 5's `examples/run_affine_value_pilot.py`: PROCEED
requires the 95% relative-precision interval (`ci95_half_width / |mean|`) to be at or below
**`TARGET_RELATIVE_PRECISION = 0.20`** at the *upper* sd bound, AND for the interval to exclude
zero; UNDERPOWERED requires failure even at the *lower* sd bound; RESIZE is the straddling middle.
No different threshold is used on either study — the plan's must_haves required reusing Phase 5's
rule "not re-deriving a new one," and that is what happened.

### `offtake_two_layer` (112 d, GreenLight LED Bleiswijk, falling light)

| | surrogate | physics |
|---|---|---|
| pilot n (retained / excluded) | 10 / 0 | 10 / 0 |
| native n | 60 | 24 |
| measured rate (this run) | 483.7 CPU-path-s/path | 148.5 s/path *arrival rate* under 6 concurrent workers → **891.3 CPU-path-s/path corrected** |
| mean (paired, adaptive − stochastic) | +0.5665 | +0.5210 |
| sd | 0.3252 | 0.8875 |
| sd 95% CI (chi-square) | [0.2237, 0.5938] — 0.688×–1.826× the point estimate | [0.6105, 1.6203] — same multiple (n=10 both cells) |
| MDE at native n, upper sd bound | 0.2183 | 0.9676 |
| relative precision at native n, upper sd bound | 27.08% (target 20%) | 131.33% (target 20%) |
| required n at upper sd bound for 20% | 108 | 932 |
| **verdict** | **RESIZE** | **UNDERPOWERED** |

### `offtake_two_layer_agc` (120 d, `agc:Reference`, rising light)

| | surrogate | physics |
|---|---|---|
| pilot n (retained / excluded) | 10 / 0 | 10 / 0 |
| native n | 60 | 24 |
| measured rate (this run) | 469.2 CPU-path-s/path | 158.2 s/path arrival rate → **949.2 CPU-path-s/path corrected** |
| mean (paired, adaptive − stochastic) | +4.9889 | **−9.2750** |
| sd | 5.2535 | 14.9071 |
| sd 95% CI (chi-square) | [3.6135, 9.5908] | [10.2536, 27.2146] |
| MDE at native n, upper sd bound | 3.5266 | 16.2521 |
| relative precision at native n, upper sd bound | 49.66% (target 20%) | 123.90% (target 20%) |
| required n at upper sd bound for 20% | 358 | 830 |
| **verdict** | **RESIZE** | **UNDERPOWERED** |

**AGC's physics mean is negative** — the paired sample of 10 physics paths shows `adaptive_mpc`
*underperforming* `stochastic_mpc` on average, driven substantially by one path (index 9:
`adaptive=−22.225`, `baseline=+11.984`, `difference=−34.209`, both arms `optimal`). This is not a
solver artifact — both arms reported `optimal` on that path — and per 08-CONTEXT's own note ("a
null or negative result on either physics cell is chemically as valid an R10 answer as a large
positive one"), it is reported plainly rather than smoothed over. With n=10 and one path swinging
the mean by roughly its own magnitude, this pilot's own physics UNDERPOWERED verdict is exactly the
signal that this small a sample cannot yet distinguish "the rule sometimes loses on AGC physics"
from "one noisy path dominated a small mean." **Plan 08-03 should read this as a live, unresolved
possibility going into its own n=24 run, not as background noise.**

Both studies' **surrogate** rate figures (~470–484 CPU-path-s/path) are noticeably higher than
Task 1's own smoke-measured surrogate rate (~278–295 s/path from the 2-path smoke, corroborated by
Phase 5's 231.6–327.3 s/path at L=1 on a dedicated host). This pilot ran its surrogate cells
*concurrently* with two physics batches (12 physics workers total) on a 16-core host — see
"execution notes," below — so these rates likely carry residual contention and should be read as an
upper bound on the true dedicated-process rate, not a tight measurement. The **physics** corrected
rates (891–949 CPU-path-s/path) land close to Task 1's own smoke measurement (985–1159 CPU-path-s
for a 2-path batch, i.e. ~500–580 s/path under low contention, doubled roughly for the worker-count
correction basis) — reasonably consistent given the different measurement bases.

## What, if anything, was extended in `multistage_value.py`

**Nothing.** `git diff --quiet -- src/greenflux/studies/multistage_value.py` → exit 0. Task 1
already established the module needed no extension for AGC's 120-day horizon or `agc:Reference`
forcing; this task confirms that finding holds under the actual pilot-scale measurement too — every
row in this pilot came from calling `measure_paired_difference` directly, never a private
reimplementation of the pairing logic.

## Contract-structure differences (from each study's own `study.json`, recorded in the artifact)

| | `offtake_two_layer` | `offtake_two_layer_agc` |
|---|---|---|
| horizon_days | 112 | 120 |
| forcing_source | default (GreenLight LED Bleiswijk) | `agc:Reference` |
| first_delivery_day | 56 | 60 |
| n_deliveries | 9 | 9 |
| quantity_kg_m2 per delivery | 0.045 | 0.0732 |
| total contracted kg/m2 | 0.405 | 0.6588 |
| n_realized_paths / n_physics_paths | 60 / 24 | 60 / 24 |
| temperature_season_sigma_c | 2.0 | 2.0 |

These are genuinely different instances, not variants of one another — different horizon, forcing
dataset, delivery quantity (62% larger total contract on AGC), matching 08-CONTEXT's own framing.

## The n Plan 08-02 and Plan 08-03 should each use

**Both studies' own native n (60 surrogate, 24 physics) — unchanged from the pilot's own numbers,
read from each study's own `study.json`.** This pilot's UNDERPOWERED verdict does **not** mean Wave
2 should silently resize past the study's own configured scale: 08-CONTEXT's own design decision is
"run at each study's own native scale by default; the pilot may recommend otherwise," and the
required-n figures above (108–932 depending on cell) are far beyond what either study's own budget
or this phase's scope was ever going to accommodate — RESIZE-to-932 is not a real recommendation,
it is the honest number a small pilot produces when the true effect is smaller, relative to its own
noise, than Phase 5's controlled instance showed. **The correct reading is: run the native n as
planned, and report the resulting precision honestly — including "not distinguishable from zero at
this resolution" as a complete, valid R10 answer on either physics cell**, exactly as 08-CONTEXT's
critique-driven addendum anticipated. Resizing to n≈900 physics paths is not a real option within
this phase's compute budget (at ~900 CPU-path-s/path that is roughly 225 CPU-path-hours on the
physics arm alone, on either study) and this pilot does not recommend it.

## AGC bit-identical-trajectory check (Task 1's result, carried forward)

Task 1 ran the AGC surrogate season (path 0, `L=1`) two ways — as the second mode in a
`monte_carlo_modes`-shaped multi-mode sequence (adaptive_mpc then stochastic_mpc on ONE shared
`step_week` instance, the shape that produced the −289 incident on 2026-08-05) and in isolation
(`stochastic_mpc` alone on a fresh instance) — and found `realized_margin` and
`realized_biomass_kg_m2` **bit-identical** (`29.69380315729377` both ways, `margin_diff = 0.0`
exactly) across all 120 weekly setpoints. The `week == 0 → banked.reset()` guard behaves correctly
on the AGC instance; the −289 failure mode is directly ruled out, not inferred from "it solved."

## Bounded L=1-vs-L=2 sigma-transfer check (Task 1's result, carried forward)

5 paired paths per study at each study's own shipped `temperature_season_sigma_c=2.0` (not Phase
5's calibrated 0.3521728515625), comparing the adaptive arm's own margin at `L=2` vs `L=1`:

- `offtake_two_layer`: mean(L2−L1) = **−0.183824**, sd = 0.196008, all 5 of 5 negative. Direction
  `L1_beats_L2`, agrees with Phase 5.
- `offtake_two_layer_agc`: mean(L2−L1) = **−0.458317**, sd = 0.688200 (n=5 usable; path 0 excluded
  — see the SolverError finding below), 4 of 5 negative, 1 near-zero-flipped positive (path 3,
  +0.370991 — comparable in size to the base study's own near-zero path 2, −0.0062). Direction
  `L1_beats_L2`, agrees with Phase 5.

Neither study disagreed in direction with Phase 5's finding; no escalation was triggered, and `L=1`
was the lookback this task's own pilot ran throughout, unmodified.

## The SolverError risk: decision and outcome

**Decision: MITIGATE** (Task 1's option (a)). Every per-(study, plant) cell in
`run_cell_resilient` first attempts the whole requested batch (fast path — full parallelism on
physics, one pass on surrogate). On any exception it switches to single-path-at-a-time execution,
isolates the exact index that raised, records it as an **excluded** row with the exception
type/message (never fabricated as a zero difference), and resumes with the remaining indices — so a
crash costs at most one path's compute, never the batch's. Rationale: Task 1's own 10/10 clean
record at `L=1` did not rule out an untested fragility among the paths this pilot (and later Wave 2,
at up to 84 path-arm AGC solves) actually runs, `analysis/stochastic_planning.py::_solve` is
forbidden to touch and has no exception handling of its own, and mitigating in this
plan-2-owned script is cheap, purely additive, and turns a run-ending failure into a legible,
excluded row rather than a silent loss of the rest of an unattended run.

**Outcome: the mitigation never fired.** All 40 pilot paths (10 surrogate + 10 physics, both
studies) landed cleanly — `crashes_observed_this_run` in the artifact is empty for all four cells.
`L=1`'s clean record is now 50/50 across everything tried in this phase (10 from Task 1, 40 from
this pilot). The mitigation remains in place in the script as a standing safeguard for Plans
08-02/08-03's own much larger native-scale runs (up to 84 AGC path-arm solves), where the untested
fraction of the path space is far larger than what either Task 1 or this pilot has covered.

## The CO2 lever

**Fit to zero on both real instances**, checked directly against each study's own cached
`PlantContext.coefficients.biomass_kg_per_co2_ppm` (not inferred):

- `offtake_two_layer`: `biomass_kg_per_co2_ppm = 0.0`
- `offtake_two_layer_agc`: `biomass_kg_per_co2_ppm = 0.0`

This is the same structural mechanism `docs/studies.md` and `docs/internal/roadmap.md` name
generically ("With CO2 held at ambient during calibration, `biomass_kg_per_co2_ppm ≈ 0`") and that
`docs/internal/convexity_gate.md` records for the Phase 4/5 controlled instance — except that
instance zeroed the mechanism by fixing `max_co2_ppm=0.0` outright, while both real studies here
ship a real, non-degenerate `max_co2_ppm=400.0`. The zero-fit here comes purely from the
**calibration gap** — neither study's `calibration_light_w_m2`/`calibration_setpoints_c` sweep ever
varies interior CO2 — not from a zeroed bound, and it produces the identical outcome anyway. This is
recorded as an **observation**, per this task's own instruction and CLAUDE.md's
clipping/conservation-diagnostic convention, not a defect this task fixes. Its consequence: the
affine rule's CO2 lever has no fitted incentive to move on either study, so whatever closed-loop
value Plans 08-02/08-03 measure at native scale is coming entirely from the temperature and light
levers.

## Execution notes (for whoever runs Plans 08-02/08-03 next)

- The pilot's four (study × plant) cells were run as four concurrent OS processes. The first
  attempt over-parallelized physics (2 studies × 8 workers = 16 physics workers + 2 surrogate
  processes = 18 on a 16-core host, load average 21) and produced **zero** physics completions in
  35+ minutes; killing and restarting the physics shards at `--max-workers 6` each (12 physics
  workers + 2 surrogate = 14 on 16 cores, load average settling to ~12–16) fixed this — no
  checkpointed physics rows were lost, since none had landed yet. **Wave 2 should budget
  concurrency deliberately** (physics workers + any concurrent surrogate processes should not
  exceed the host's core count) rather than maximizing parallelism per cell independently.
- Rates could not be read back from an in-process timer across process boundaries (a real gap this
  task found and fixed): `run_cell_resilient`'s own timing dies with the process that measured it,
  so a later `--report-only` assembly — or any run split across concurrent shards, as this pilot's
  own launch was — had nothing durable to read a rate from. Fixed by reconstructing rates from the
  checkpoint row files' own mtimes (`_mtime_rate`), which are real, disk-backed timestamps. The
  physics correction factor (`--physics-workers-used`) must be supplied explicitly on a
  `--report-only` pass if it differs from `--max-workers`, since the actual concurrency used to
  produce the checkpointed rows is not itself persisted per-cell.
- Cached plant contexts are unchanged from Task 1's build (`outputs/planning/_offtake_replication_pilot/{study_id}/plant_context.pkl`,
  read-only throughout this task) and Plans 08-02/08-03 should reuse them directly rather than
  rebuilding — a rebuild is not guaranteed to reproduce the same yield-response RNG draw. This
  pilot's own 10 checkpointed paths per (study, plant) live under
  `outputs/planning/_offtake_replication_pilot/{study_id}/pilot/row__{plant}__L1__{index:03d}.json`
  and are a **verifiable prefix** of the same `n_realized_paths=60`-sized draw both studies'
  `study.json` files specify (drawn once at `full_draw_size=60` and sliced, per
  `multistage_value.draw_realized_paths`'s own documented prefix property) — Plans 08-02/08-03
  should extend this sample rather than discard and re-draw it.

## Verification commands run

| command | result |
|---|---|
| `.venv/bin/python -m pytest tests/test_multistage_value.py tests/test_architecture.py -q` | `43 passed, 4 warnings` |
| `.venv/bin/python -m pytest tests/ -q` | `1060 passed, 1 skipped, 115 warnings, 76 subtests passed in 820.14s` |
| `.venv/bin/python examples/run_offtake_replication_pilot.py --report-only --physics-workers-used 6` | writes the artifact; verdicts UNDERPOWERED / UNDERPOWERED |
| `.venv/bin/python -c "...assert set(d['studies']) == {...}..."` | both study ids present, verdicts printed |
| `git diff --quiet -- src/greenflux/analysis/ src/greenflux/studies/{params,planning_common,runners,mpc_physics_sweep}.py` | exit 0 |
| `git diff --quiet -- studies/offtake_two_layer/study.json studies/offtake_two_layer_agc/study.json` | exit 0 |
| `git diff --quiet -- .gitignore` | exit 0 |
| `git check-ignore -q outputs/planning/offtake_replication_pilot.json` | exit 1 (not ignored — correct) |
| `git status --porcelain` (whole repo) | only the two new tracked-target files (`??`) |
