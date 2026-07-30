# Chance-constrained humidity control

`greenflux study run studies/humidity_chance_constraint/study.json`

## Why this study exists, and why it is here rather than in `examples/`

It is the only control result in this repository whose **sign, magnitude and significance all
survived** the nine physics corrections of July 2026 — and it grew rather than shrank, from
6.33 ± 0.99 to 19.50 ± 2.87 violation hours avoided per week. Every other control finding moved
or collapsed. `value_of_feedback` went to statistically zero on its sixth measurement;
`value_of_stochastic_in_loop` fell from ~3σ to ~1.5σ and flipped sign in one window.

The reason is structural, not luck. **This study measures constraint satisfaction. The others
measured expected margin.** A margin depends on the plant's absolute calibration — change the gas
term by 10 % and it moves. Whether a hard limit is breached barely does. That is the transferable
lesson: if you want a control result that outlives your model, build it around a violable
constraint, not around a mean.

It lived in `examples/humidity_chance_constraint.py` until 2026-07-30 purely by accident of
history — it was written last, as a rescue experiment once the margin-based findings were falling
apart, and stayed where it was typed. That left the repository's best result outside the layer
that indexes and reproduces results.

## The problem

Relative humidity above ~85 % drives *Botrytis* risk. Roof ventilation removes moisture but costs
heat. The grower must choose an opening each hour under an uncertain forecast, against a limit
that is meaningfully hard.

Five policies, all seeing the **same** imperfect forecast, differing only in what they do with it:

| policy | rule |
| --- | --- |
| `always_closed` | never vent — the do-nothing baseline |
| `always_open` | vent fully — the brute-force safety ceiling |
| `reactive_rule` | open 0.2 once RH is already above the limit |
| `deterministic_mpc` | smallest opening whose **single forecast** stays under the limit |
| `chance_constrained_mpc` | smallest opening whose **ensemble** violates at most ε |

The plant always runs on the real weather; only the controllers see the perturbed forecast. The
simulator is its own predictor, so surrogate error — the confounder that invalidated every earlier
control conclusion here — cannot contaminate the comparison. Two humidity surrogates were fitted
and both failed validation first; see `greenflux.analysis.humidity_surrogate`.

## Result

Six runs (four weeks × two extra forecast seeds), on the plant after the nine physics fixes:

| policy | violations % | gas kWh/m² |
| --- | ---: | ---: |
| always closed | 41.4 [21.4–60.7] | 16.31 |
| reactive rule | 19.9 [12.5–28.0] | 18.53 |
| deterministic MPC | 14.3 [7.7–20.8] | 17.42 |
| **chance-constrained MPC** | **2.7 [0.6–4.2]** | 18.57 |
| always open | 0.0 | 30.85 |

Paired with common random numbers, ± one standard error:

    violation hours avoided vs deterministic MPC  19.50 +/- 2.87   per 168 h week
    extra gas vs deterministic MPC                 7.36 +/- 1.62 %
    gas as a fraction of always-open              59.57 +/- 2.54 %

**Five times fewer violations for 7 % more gas**, at 6.8 standard errors, reaching most of
always-open's safety on 60 % of its energy. Same order and mechanism as Svensen et al. (2024),
who report 50–72 % → 0.6–1.3 %.

The deterministic controller *plans* to respect the limit but treats its forecast as certain, so
it violates whenever the forecast error materialises. The chance-constrained one holds margin.

## Honest qualifications

- **It under-delivers on its own promise.** It commits to ε = 10 % and realises 2.70 ± 0.52 %.
- **A finer candidate grid did not close that gap.** It lets *both* controllers shave, and the
  deterministic one shaves into violation while the chance-constrained one keeps its margin — so
  the safety gap widened from ~5× to ~6× instead of narrowing. Prediction refuted, recorded.
- The comparison is within one greenhouse, one season, one limit. It has not been tested against
  a measured humidity trajectory, only against a validated simulator.
