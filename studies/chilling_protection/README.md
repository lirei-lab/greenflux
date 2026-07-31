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

## What has to happen before this study means anything

1. Decide whether the screen should insulate, and wire it — either by giving
   `envelope_screen_insulation_factor` a physical value or by making
   `screen_heat_loss_reduction` reach the envelope balance. That is a physics decision, not a
   study parameter.
2. Re-run and check the gas actually responds to closure before reading any violation number.
3. Only then is the falsification criterion live again.

An alternative that avoids the question: use **heating setpoint** as the actuation instead of the
screen. It unambiguously has authority. It makes the study a pure "how much do you pre-heat
against an uncertain forecast" problem, which is a weaker analogue of the humidity case because the
actuation is the same channel as the constrained state, but it would at least run.

## The honest threat that still applies

Whenever this does run, **only the difference between policies is quotable**. The model's cold
window is its weakest region: a documented cold bias, an unclosed heat-balance residual, and
condensation latent heat still unrouted, which fires precisely in cold closed humid windows. A
paired comparison survives a shared bias; the absolute hours below the limit do not.
