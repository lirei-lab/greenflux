# Chilling protection under a capacity-limited boiler

`greenflux study run studies/chilling_protection/study.json`

Designed in `docs/second_constraint_case_design.md` as the second test of the rule that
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
`docs/physics_audit_2026_07.md` as simplifications the calibration absorbs.

## What has to happen before this study means anything

**Use the heating setpoint as the actuation.** The screen route is closed: it has no authority,
and the measurement above shows it should not be given any. The setpoint unambiguously has
authority and makes the study a "how much do you pre-heat against an uncertain forecast" problem.

That is a weaker analogue of the humidity case, because the actuation acts on the same channel as
the constrained state rather than on a coupled one, and the README of any result must say so. It unambiguously has authority. It makes the study a pure "how much do you pre-heat
against an uncertain forecast" problem, which is a weaker analogue of the humidity case because the
actuation is the same channel as the constrained state, but it would at least run.

## The honest threat that still applies

Whenever this does run, **only the difference between policies is quotable**. The model's cold
window is its weakest region: a documented cold bias, an unclosed heat-balance residual, and
condensation latent heat still unrouted, which fires precisely in cold closed humid windows. A
paired comparison survives a shared bias; the absolute hours below the limit do not.
