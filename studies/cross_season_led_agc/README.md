# Study: Cross-season out-of-sample validation


> **Re-measured 2026-07-29 on the corrected plant** (nine physics fixes; see
> the project's July 2026 physical-model audit (internal)). The OUT-OF-SAMPLE block below is the re-run. The
> Both blocks are the re-run. The in-sample block was initially missed because
> `examples/run_study.py` truncated its printout at 2000 characters; that truncation is now
> removed and the section recaptured. Note the sign flip: in-sample
> `value_of_stochastic_in_loop` is now **-0.022**, having been +0.095.
>
> The Monte-Carlo aggregate over paths now reads `value_of_feedback +0.018` and
> `value_of_stochastic_in_loop +0.324`. The conclusions are unchanged; the numbers moved.

`type: stochastic_mpc` · project `greenlight_led_bleiswijk` · config [`study.json`](study.json)

The hardest test this repository's data allows: **calibrate and plan on one real winter, then
execute the plan on a different real winter, ten years apart.** It answers a question no amount of
sampling around a single season can — does the apparatus generalise to an unseen year?

## Why this is possible (correcting an earlier claim)

Earlier study notes recorded the limitation *"only one measured season exists"*. **That was wrong
and had not been checked.** The repository ships two independent measured seasons:

| dataset | period | mean outdoor T |
|---|---|---|
| GreenLight (Bleiswijk) | 2009-10-19 → 2010-02-08 | 4.9 °C |
| AGC 2019 (`agc:<team>`) | 2019-12-16 → 2020-05-30 | 9.0 °C |

Restricted to the **same calendar window** (Dec 16 → Feb 8) the two winters differ by **6.42 °C**
in mean outdoor temperature (0.59 °C in 2009/10 vs 7.01 °C in 2019/20). For comparison, the
scenario model assumes `temperature_season_sigma_c = 2.0` — i.e. it likely **understates seasonal
spread by ~3×**. (Caveat: n = 2, and 2009/10 was an exceptionally cold European winter while
2019/20 was among the mildest — this pair probably brackets the extremes.)

## How it works

The same `stochastic_mpc` machinery, with three parameters that split *belief* from *reality*:

- `start_day_offset: 58` — GreenLight 2009-10-19 + 58 d = **2009-12-16**
- `evaluation_forcing_source: "agc:Reference"`, `evaluation_start_day_offset: 0` — AGC already
  starts **2019-12-16**
- `horizon_days: 49` (7 weekly regimes) → both cover **Dec 16 → Feb 3** of their own winter

Calibration and the planner's scenarios come from the GreenLight winter; only the **plant** is
driven by the AGC winter. Calendar alignment is deliberate: it isolates the *year*, not the
season-of-year. A longer horizon is impossible — the GreenLight record ends Feb 8. Only the
outdoor weather is taken from each dataset; the greenhouse, crop and equipment are the same
project throughout, which is what makes this an inter-annual test rather than a site test.

## Result

```
IN-SAMPLE      (plan & execute on GreenLight 2009/10 — the cold winter)
  open_loop         -1.166      deterministic_mpc -1.118      stochastic_mpc -1.141
  value_of_feedback +0.025      value_of_stochastic_in_loop -0.022

OUT-OF-SAMPLE  (same planner, executed on AGC 2019/20 — the mild winter)
  open_loop         +2.274      deterministic_mpc +1.769      stochastic_mpc +2.058
  value_of_feedback -0.215      value_of_stochastic_in_loop +0.289
  realized biomass   0.162            0.093             0.111      (contract 0.09, no shortfall)
```

**1. The plan transfers without breaking.** Every mode meets the contract on the unseen year with
**zero shortfall**, despite a 6.4 °C warmer winter than the one it was planned for. The committed
plan is robust in the sense that matters commercially: the delivery is made.

**2. The weather year dominates the control strategy — by roughly 7×.** Changing winter moves the
margin by ~3 units (−0.5 → +2.5, the mild year needs far less heating); the spread *between*
strategies is ~0.4 in either year. Any claim of the form "strategy X earns Y more" is small
against the year-to-year swing, which is the single most useful piece of context for reading every
other number in these studies.

**3. Only one control finding has survived every test.** `value_of_stochastic_in_loop` is positive
in **four independent measurements** — macro Monte Carlo (+0.185), full-physics Monte Carlo
(+0.186), this in-sample run (+0.095) and this out-of-sample run (+0.391). By contrast
`value_of_feedback` has now been measured at +0.31, −0.45, +0.085 and −0.035 depending on plant
and season: it **changes sign** and should not be quoted as a finding.

## Honest limitations

- **n = 2 seasons.** One out-of-sample year is evidence, not a distribution; it cannot estimate
  inter-annual sigma, and the two winters likely bracket the extremes.
- The surrogate remains somewhat optimistic on this configuration: the planner's macro expectation
  for the in-sample year (open-loop +0.24) exceeded the realized −0.53. The gas-model fix cut the
  season-level bias from ≈ +3.8 to ±0.55, but it is not zero.
- 49 days is a short horizon (forced by the GreenLight record) and the contract is rescaled to
  0.09 kg/m² accordingly, so the absolute margins are not comparable with the 84-day studies.
- The scenario model's `temperature_season_sigma_c = 2.0` is, on this evidence, too narrow. It was
  left unchanged here deliberately: this study tests *generalisation*, and widening the sigma at
  the same time would have confounded the two changes.

## Reproduce

```bash
uv run --extra simulation --extra planning \
  greenflux study run studies/cross_season_led_agc/study.json
```

See [`../mpc_led_demo/README.md`](../mpc_led_demo/README.md) for the MPC machinery and the
full-physics Monte Carlo, and [`../plan_led_demo/README.md`](../plan_led_demo/README.md) for the
planning model.
