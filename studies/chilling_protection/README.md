# Chilling protection under a capacity-limited boiler

`greenflux study run studies/chilling_protection/study.json`

Designed in `docs/internal/second_constraint_case_design.md` as the second test of the rule that
**constraint satisfaction survives a change of plant where expected margin does not**.

## STATUS: the first run is INVALID. It did not test the rule.

The chosen actuator has no authority in the shipped configuration.
`envelope_screen_insulation_factor` is **0.0** in all six calibration profiles and in the unit the
studies build, so closing the thermal screen changes envelope heat loss by nothing. The controllers
were choosing among five settings of a disconnected knob.

The tell was not intuition: **gas came out identical across all four policies at every capacity**
(3.73 / 5.59 / 8.24 / 9.43 / 9.34 kWh/m²), to the last decimal. A closed thermal screen must reduce
heat demand. It did not, so the actuation was inert.

    capacity 20 W/m²   chance-constrained 55.4 %   deterministic 54.2 %   (binding band)
    capacity 30 W/m²   both 0.0 %
    capacity 45+ W/m²  everything 0.0 %

**This is not a refutation.** The pre-registered falsification criterion was that the
chance-constrained policy fails to separate from the deterministic one *in the binding band*. It
did not separate — but a controller with no authority cannot separate from anything, so the run
carries no information about the rule. Reading 55.4 vs 54.2 as "the rule does not generalise"
would be the exact failure mode this repository spent three days cataloguing: a plausible number
nobody checked.

## What the run did establish

**The thermal screen saves no energy in the shipped configuration.** That is a real finding about
the model, not about the controller. A thermal screen is one of the most important energy-saving
devices in a real greenhouse — 30–47 % loss reduction is the manufacturer range — and here it is
worth zero.

It confirms, with a measurement, something the July 2026 calibration audit raised as a suspicion:
a user declaring `envelope.screen_heat_loss_reduction = 0.35` reasonably expects a 35 % envelope
credit at full closure and gets none. That field reaches the `greenhouse_unit` path only as the
cover-condensation exposure fraction. The field that *would* insulate,
`envelope_screen_insulation_factor`, is 0.0 everywhere and is additionally not applied on two of
the four build paths.

## The screen genuinely has no thermal authority — and should not be given any

Measured 2026-08-03 with the corrected harness, sweeping `envelope_screen_insulation_factor` over
14 strided out-of-sample periods:

| factor | LED T / RH / VP | HPS T / RH / VP |
| --- | --- | --- |
| **0.0 (shipped)** | **2.17** / **8.17 %** / **252.3** | **2.34** / **9.93 %** / 273.7 |
| 0.346 (recalibration) | 3.11 / 8.99 % / 345.0 | 2.87 / 11.68 % / 241.1 |
| 0.35 (declared) | 3.13 / 9.01 % / 346.7 | 2.89 / 11.71 % / 241.0 |

Giving the screen its declared insulation makes validation **worse**, badly on LED (T +44 %,
VP +37 %). The shipped 0.0 is defensible, not an oversight.

An earlier version of this README argued the opposite from circumstantial evidence: the project
declares `screen_heat_loss_reduction = 0.35` and the 1200-evaluation recalibration fitted 0.346,
which looked like independent corroboration. It was not — **that recalibration lost out of
sample**, so one parameter was being lifted out of a losing package and read as confirmation.

The physical reading is the one this model shows everywhere else: the screen's effect is already
inside `envelope_u`. That 4.43 W/m²/K was fitted with the screen inert, so it absorbs the average
screen contribution, and adding an explicit factor double-counts. Same pattern as the missing
ground conduction and the missing sky longwave, both already recorded in
`docs/internal/physics_audit_2026_07.md` as simplifications the calibration absorbs.

## What has to happen before this study means anything

**Use the heating setpoint as the actuation.** The screen route is closed: it has no authority,
and the measurement above shows it should not be given any. The setpoint unambiguously has
authority and makes the study a "how much do you pre-heat against an uncertain forecast" problem.

That is a weaker analogue of the humidity case, because the actuation acts on the same channel as
the constrained state rather than on a coupled one, and the README of any result must say so. It unambiguously has authority. It makes the study a pure "how much do you pre-heat
against an uncertain forecast" problem, which is a weaker analogue of the humidity case because the
actuation is the same channel as the constrained state, but it would at least run.

## Result of the setpoint-actuated run, and an unexplained anomaly

The pre-registered criterion is met. Sweeping boiler capacity, the chance-constrained policy
separates from the deterministic one at **all five capacities**:

| capacity W/m² | deterministic | chance-constrained | hours avoided | extra gas |
| ---: | ---: | ---: | ---: | ---: |
| 20 | 71.4 % | **63.1 %** | 14.0 | +6.4 % |
| 30 | 41.1 % | **22.6 %** | 31.0 | +11.9 % |
| 45 | 3.6 % | **1.2 %** | 4.0 | +14.0 % |
| 65 | 2.4 % | **1.8 %** | 1.0 | +6.7 % |
| 100 | 17.3 % | **0.0 %** | 29.0 | +11.9 % |

Five out of five, same direction, on a different state (temperature), a different actuator
(heating setpoint) and a different physical channel (sensible) from the humidity study. On this
evidence the rule generalises beyond the vapour channel.

**But the absolute levels are not trustworthy, and now we know why we do not know.** The
fixed-setpoint baseline is **non-monotonic in capacity** — 60.1 % violations at 45 W/m², 14.9 % at
65, 39.3 % at 100 — which cannot happen for a fixed-setpoint policy: more capacity must never
increase violations. Investigated 2026-08-03:

- It is **real** and reproduces in isolation, outside the study harness.
- It is **not PI tuning**. Sweeping proportional gain 150→600 and integral 0.05→1.0 at a fixed
  100 W/m² moves violations between 30.4 % and 51.8 %, but even the best tuning is worse than
  65 W/m² at default tuning, and peak overshoot stays at ~16.9 °C regardless of gain.
- The **overshoot is a discretisation artifact**, cleanly confirmed: one 900 s step at 100 W/m²
  delivers 90 kJ/m² against an air heat capacity of 7477 J/m²/K, i.e. 12 K per step. Refining the
  control interval collapses peak temperature from 16.81 to 13.07 °C.
- **But refining the interval does not clean up the violations** — they stay between 36 % and 69 %
  across capacities and intervals, and are non-monotonic in the interval too.

So the mechanism is **not identified**. Three hypotheses tested, one confirmed for overshoot and
none explaining the violations. The next step is to inspect an hourly temperature trajectory rather
than aggregates, which is what should have preceded hypothesis-forming.

**Why the comparison survives anyway.** Every point of the sweep runs all four policies on the same
capacity, the same weather trajectory and the same forecast draw. An artifact shared by all four
cancels in the paired difference. This is exactly what `docs/internal/second_constraint_case_design.md`
pre-registered as the only quotable figure, written before the run rather than after the anomaly
appeared.

## The honest threat that still applies

Whenever this does run, **only the difference between policies is quotable**. The model's cold
window is its weakest region: a documented cold bias, an unclosed heat-balance residual, and
condensation latent heat still unrouted, which fires precisely in cold closed humid windows. A
paired comparison survives a shared bias; the absolute hours below the limit do not.
