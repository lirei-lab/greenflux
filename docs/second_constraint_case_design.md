# Second constraint case: chilling protection under a capacity-limited boiler

## Why a second case at all

The humidity chance-constraint study is the only control result here whose sign, magnitude and
significance survived nine physics corrections — and it grew. The explanation offered for that is
a rule: **constraint satisfaction survives a change of plant; expected margin does not.** A margin
moves with the plant's absolute calibration, whether a hard limit is breached barely does.

That rule is currently supported by one experiment. One experiment is an anecdote. A second case
on a **different state, a different actuator and a different physical channel** is what turns it
into a finding — or refutes it, which would be just as valuable and must be reported as such.

## What the data allows, and what it forbids

Measured on the GreenLight LED season (`data/raw/greenlight_led_hps`, 8279 hourly records):

| | value |
| --- | ---: |
| outside air, mean | 4.9 °C |
| outside air, minimum | −8.5 °C |
| hours below 0 °C outside | **20.9 %** |
| measured indoor air, mean | 21.1 °C |
| measured indoor hours below 12 °C | **0.0 %** |

The cold forcing is strong, but the real grower's heating was ample and the chilling limit was
never approached. **A naive "keep the crop above 12 °C" study would therefore be trivially
satisfied by every policy and would measure nothing.** That rules out the obvious design.

## The design that the data does support

Make the heating capacity the binding scarcity. This is not a contrivance: it is the situation of
a Dutch grower after a boiler downsizing or under a gas-supply restriction, which is exactly the
regime the 2022 price shock forced onto the sector.

- **Constraint.** Air temperature ≥ `T_chill` (12 °C for tomato; below it, chilling injury and
  stalled fruit set) for at least `1 − epsilon` of hours.
- **Actuators.** Heating power, capacity-limited to `rated_heat_w_m2`, and thermal screen closure.
  The screen is the interesting half: it cuts envelope loss but traps humidity, so it interacts
  with the constraint of the first study.
- **Uncertainty.** Outside-temperature forecast error, the same AR(1)-style perturbation the
  humidity study applies, plus wind, which drives both infiltration and the vent flow law.
- **Policies**, all seeing the same imperfect forecast and differing only in what they do with it:
  `always_max_heat` (the brute-force ceiling), `setpoint_tracking` (a PI controller on the
  setpoint, i.e. current practice), `deterministic_mpc` (cheapest schedule whose single forecast
  stays above the limit) and `chance_constrained_mpc` (cheapest schedule whose ensemble violates
  at most epsilon).
- **Metric.** Hours below `T_chill`, and gas. **Not** margin. The whole point is to test whether
  the constraint-satisfaction advantage reproduces.

`rated_heat_w_m2` must be swept, not fixed. The result of interest is the capacity at which the
chance-constrained policy starts to separate from the deterministic one — below it both fail,
above it both succeed, and the interesting band is in between. Reporting a single capacity would
be choosing the answer.

## What would falsify the rule

If the chance-constrained policy does **not** separate from the deterministic one on violation
hours in the binding band, the rule "constraint satisfaction is robust" does not generalise beyond
the vapour channel, and the humidity result should be reported as a single-channel finding. That
outcome must be reported as prominently as the positive one. This document exists partly so that
commitment is on record before the experiment runs.

## The honest threat to this case

The model's **cold-window behaviour is its weakest region**. Project memory records a documented
cold bias and a heat-balance residual that lumped recalibration could not close; the July 2026
audit also left condensation latent heat unrouted, and that term fires precisely in cold, closed,
high-humidity windows.

This does not invalidate a paired comparison — both controllers face the same biased plant, which
is the same argument that makes the humidity study valid. But it does mean the **absolute** hours
below the limit are not trustworthy, and only the **difference between policies** should be
quoted. Say so in the result rather than letting a reader assume otherwise.

## Reuse, so this is smaller than it looks

- `analysis/humidity_control.choose_roof_opening` generalises to any scalar actuator with a
  monotone effect on a constrained quantity; it takes a `predict` callable and a limit.
- `studies/humidity_control_study.py` is the harness template: same policy loop, same
  common-random-numbers construction, same paired reporting.
- The plant, the forward simulator and the calibration wiring need no changes.

The genuinely new pieces are the capacity sweep and the screen as a second actuator.

## Before running it

Freeze the tree. The six-study re-run of 2026-07-30 was launched while physics fixes were still
landing, and each study process picked up whatever was on disk when it started, producing a batch
where different rows came from different plants. The effect turned out to be 0.05 %, but that was
luck rather than method.
