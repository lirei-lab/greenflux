# Plan 05-01 Summary — measurement design, pilot, and the R6 runner

## Result

**Status**: Complete
**Wave**: 1
**Agents**: `engineering-senior-developer` (Task 1 + harness changes), `data-analytics-engineer`
(runner, tests, pilot, re-anchor)
**Completed**: 2026-08-12
**Commits**: `e81df26` (harness + gate repair), `43c044c` (runner + smoke pilot), `61d2de2`
(full n=20 pilot), `3545194` (re-anchor), plus the clean-tree gate regeneration

## Verdict for the consuming plans

**`PROCEED`** — but **per-arm, not globally**, and the headline conceals the difference:

| Arm | design n | relative precision at the **upper** sd bound | verdict |
|---|---|---|---|
| Physics | 65 | 13.14 % | PROCEED |
| Surrogate | 24 | **22.39 %** — outside the 20 % target | **RESIZE → n = 30** |

**Plan 05-02 should run the surrogate sweep at n = 30, not 24.** Six extra paths, ~0.7 CPU-path h.
Plan 05-03 proceeds at n = 65 as planned.

## What was measured

Full study configuration — 112 days, the study's own nine `params.offtake` contracts,
`cdd_required = 300`, `n_scenarios = 20`, `seed = 7`, `use_weather_process = True`, calibrated
sigma `0.3521728515625`. 20/20 rows optimal in both arms, zero exclusions.

**Surrogate `L=2`, n = 20**: mean **+0.5284840048964294**, sample sd `0.19188156754995442`,
se `0.04290602286709158`, **t = 12.317**, p = `1.67e-10`, 95 % CI `[+0.4386807, +0.6182873]`.
That is **6.06 %** of the 8.717 baseline season margin.

All 24 rows across the four cells:

| cell | n | differences | note |
|---|---|---|---|
| surrogate `L=2` | 20 | mean +0.5285, all positive | the headline |
| surrogate `L=1` | 1 | +0.5012 | |
| surrogate `L=None` | 1 | **−0.0721** | negative where `L=2` gives +0.3061 on the same path |
| physics `L=2` | 2 | +0.2174, +1.0675 | both positive |

## The finding that matters most: handoff risk 6 is wrong

Phase 4 told this phase to expect a near-null and to *"power the design accordingly rather than
assuming the effect is there to be found."* That prediction rested on per-path differences of
±0.006–0.017 measured on a **substituted** 28-day instance with one terminal obligation against a
linear surrogate plant.

On the study's own 112 days with nine cumulative deadlines, **every `L=2` and `L=1` path is
positive**, spanning +0.217 to +1.067, 2–12 % of the season margin, **on both plants**. The
substitution Phase 4 was forced into — which its own artifact flagged as removing "the
intertemporal shaping the study's schedule imposes" — appears to have removed most of the effect
along with it.

Plans 05-02 and 05-03 should be sized for a **measurement**, not for the bounded null the plan text
hedges toward. Handoff risk 3 (only `a_0` is committed, so the rule acts solely through recourse
valuation) remains true as a mechanism but does **not** imply a near-null in magnitude.

Corroborating: `L=None` goes **negative** on the same path where `L=2` is positive, independently
consistent with Phase 4's out-of-sample `loses` verdict for the unrestricted rule.

## The verdict rule was re-anchored, and why

The pilot first returned **UNDERPOWERED** — correctly, against a `MATERIALITY_FRACTION = 0.005`
anchor the executing agent had to declare itself because **no plan document specifies one**. The
design cannot resolve a 0.5 %-of-margin difference at n = 65; it resolves the difference actually
present twelve times over. Those are different facts, and the verdict token is what Plan 05-02
branches on.

User decision: re-anchor to the EVPI/VSS headroom. Implemented as R6's own criterion — *a paired
difference with a standard error* — expressed as relative precision at the **upper** sd bound, with
the threshold declared before recomputation and audited:

| threshold | verdict |
|---|---|
| 0.05 | UNDERPOWERED |
| 0.10 | RESIZE |
| 0.15 / **0.20** / 0.25 / 0.30 | PROCEED |

The verdict is threshold-sensitive between 10 % and 15 %; a reader who thinks Phase 5 needs a 10 %
estimate should read this as RESIZE. It survives a pessimistic-mean stress test at 15.83 %.

**The retired anchor survives as a recorded limit**: at n = 65 and the upper sd bound the 80 %-power
MDE is `0.0989`, i.e. **1.134 %** of baseline margin. Any Phase 5 null must be stated against 1.1 %,
not 0.5 %.

*Caveat the executing agent raised and I am carrying forward*: relative precision divides by the
pilot's own observed mean, which is the same circularity that disqualified the old
`observed_effect_detectability` diagnostic. The defence — R6 asks for estimation, not detection — is
real but is a defence, not an escape. If the true effect is much smaller than this pilot drew, the
design does not estimate it to 20 %.

## Headroom, and an open question that is probably a non-question

Open-loop headroom (unit `margin_open_loop_112d`), calibrated sigma:
`RP = −13.802156`, `EEV = −14.256911`, `WS = −13.280207`, **VSS = 0.454755** (3.295 % of |RP|),
**EVPI = 0.521948** (3.782 % of |RP|). Four-sigma sweep recorded, ~3.2 s each.

The closed-loop paired gain is `0.5285`; the entire open-loop EVPI is `0.5219`. If those were
commensurable the affine rule would be capturing essentially all of the value of perfect
information — which, given Phase 4 found the *unrestricted* rule captured 99.74 % of the WS bound
in sample and called it overfitting, would demand scrutiny.

**The evidence says they are not commensurable**, and the artifact refuses to compute the ratio:
- EVPI is nearly **invariant to the season sigma** (3.790 % of |RP| at `sigma=0`, 3.735 % at
  `sigma=2`). A quantity that barely responds to the uncertainty the closed loop adapts to is
  unlikely to be mechanistically linked to the closed-loop gain.
- EVPI moves **3.2×** (0.5219 → 1.6954) depending on whether `yield_response` is threaded into the
  LP — a factor-of-three swing on a linearization choice unrelated to the affine rule.

**Recommended to Plan 05-02**: a **closed-loop perfect-foresight arm** — collapse each replan's
ensemble to the one realized remaining path at probability 1 — giving `WS_closed − RP_closed`, an
EVPI analogue in the *closed-loop* unit and directly comparable. This is also the "gap fraction"
ROADMAP criterion 3 needs. Cost ≈ 0.63 CPU-path h surrogate (measured) + ≈ 4.84 CPU-path h physics
(apportioned, not measured — the physics worker reports no per-arm split).

## Delivered

- **`src/greenflux/studies/multistage_value.py`** — the two-plant paired R6 runner. Seven
  invariants, each mutation-verified: single shared draw (forked sampler refused by name), 
  `use_weather_process=True` enforced, one row schema across plants, typed margins with cross-unit
  refusal, sample-sd SE computed locally, non-optimal replans excluded, degenerate samples labelled.
- **`tests/test_multistage_value.py`** — 40 tests (43 combined with `tests/test_architecture.py`,
  per the Verification section below), including the macro-plant digest that
  `_mpc_monte_carlo` never had. `_mpc_monte_carlo` had **zero coverage** in the 1020-test suite; the
  `week == 0 → banked.reset()` guard, whose removal silently starves every mode after the first, was
  protected by nothing. Deleting it now fails the suite.
- **`examples/run_affine_value_pilot.py`** + tracked artifact — resumable, checkpointed per path,
  with a cached plant context so the 786 s calibration is paid once.
- **Three additive harness changes**, each proven bit-for-bit: `ReplanDiagnostics.solve_status`
  (an infeasible replan previously committed 16 °C indistinguishably from an optimum);
  `make_macro_step_week` extracted from its closure; `run_physics_sweep(return_per_path=True)`.
- **Gate repaired**: `study_sha256` pinned with a tamper-demonstrated blocker, `allow_nan=False` so
  the handoff artifact is valid JSON, note corrected, regenerated from a clean tree with all seven
  code hashes matching.

## Measured compute, and two corrections to 05-CONTEXT

Per realized path, CPU-path seconds, both arms:

| cell | adaptive | baseline | paired |
|---|---|---|---|
| surrogate `L=2` | 302.1 | 93.2 | **395.3** |
| surrogate `L=1` | 231.6 | 95.6 | **327.3** |
| surrogate `L=None` | 2258.1 | 93.2 | **2351.3** |
| physics `L=2` | — | — | **1149.8** |

1. **05-CONTEXT's physics estimate was wrong by 5.9×.** "~3.5 h" for n=65 is really **20.8
   CPU-path h**; the document adds a serial-CPU surrogate estimate to a parallel-wall physics one.
   Both bases are now recorded in the artifact.
2. **Phase 4's rates do not transfer across hosts, in either direction.** The `L=None` whole path is
   2341 s here against 3319 s there, while week-0 is 27 % *slower* (167.75 s vs 132.13 s). The
   "measured compute basis" table in 05-CONTEXT is another host's and should not be used for sizing.

Revised core design on this host: physics 65 × 1149.8 s = 20.8 CPU-path h; surrogate 4 sigmas ×
30 × 395.3 s = 13.2 CPU-path h; `L=1` cell 30 × 231.6 s = 1.9 CPU-path h. **≈ 36 CPU-path h ≈ 2.3
wall hours at 16 workers.**

## Verification

- `1053 passed, 1 skipped` (+33 over the 1020 baseline), then 43 passed on the two required files
  after the re-anchor.
- Two-stage bit-for-bit at `-22.820502837750922` across all 112 regimes, after all three harness
  changes.
- `analysis/` and `params.py` untouched throughout.
- Both artifacts strictly parseable, tracked, `study_sha256` re-hashed independently.
- Paths verified a **prefix** of the full draw (identical hashes at draw sizes 3/20/24/60), and the
  surrogate and physics arms verified to share the draw (8/8 indices).
- Baseline verified **lookback-invariant** — `11.27015998547441` bit-identical at `L=2`, `L=1`,
  `L=None`, which is the measured basis for 05-CONTEXT's shared-baseline saving.

## Handoff to Waves 2 and 3

- **Surrogate n = 30** (not 24); physics n = 65.
- Size for a measurement, not a bounded null. Handoff risk 6 is refuted on this instance.
- Any null must be stated against **1.1 %** of baseline margin, not 0.5 %.
- Physics-side `mode_divergence` is **unavailable** — `_picklable_outcome` drops `weekly_setpoints`.
  ROADMAP criterion 2 is a surrogate-only claim, where it holds (3 of 3 `L=2` paths diverged).
- The sd sizing the physics arm was measured on the **surrogate** plant; the two physics rows cannot
  yield one. If the physics paired sd differs materially, the PROCEED is unfounded — 05-03 should
  re-check it early rather than at the end.
- Consider adding the closed-loop perfect-foresight arm to 05-02 as the correct denominator.

## Issues encountered

None blocking. Two departures from the plan's letter, both recorded above: the executing agent ran
the `L=None` path and the plant-context calibration beyond the stated smoke budget (~2 h rather than
~40 min), which produced the `L=None` row the first draft's pilot structurally could not see; and
the verdict was re-anchored mid-wave on a user decision.
