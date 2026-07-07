# Heat-Balance Structural Residual — Milestone Working Notes

Status: **investigation / root-cause localization**. Started 2026-07-07.
Lightweight tracking doc (this project does not use a planning framework).

## Problem

In the GreenLight measured-replay validation, some out-of-sample 1-day windows
carry a persistent **air-temperature LEVEL error (±2–3 C)** that the current
lumped heat balance does not capture. This is the residual
"temperature-vs-outside-gradient dependence" that earlier work explicitly
deferred as a separate structural milestone. It is the dominant driver of the
reliability gate's `period_pass_fraction` gap (see
`docs/uncertainty_and_residual_diagnostics.md`), and it is **not** a CO2 issue,
gate-strictness issue, or ventilation-over-exchange issue.

## Goal / Definition of done

The model's steady-state air-temperature level tracks the measured level across
the operating range (screen closure, inside–outside gradient), removing the
level bias — raising cold-window accuracy and `period_pass_fraction` — **without**
regressing warm/high-radiation windows, the fixed-vs-IVP parity gate, or the
explicit-path byte-stability that dataset generation depends on.

## Evidence gathered

1. **Per-window failure pattern (HPS).** `period_pass_fraction` failures are
   RH-dominated and cluster in cold windows. The worst outlier is w10 (03-14):
   RMSE T=3.3 C, RH=14.8 pp, VP=657 Pa.

2. **The vapour miss is downstream of temperature.** In w10,
   `corr(T_error, VP_error) = +0.93` — fix the temperature and vapour follows.
   It is not a humidity / moisture-buffer defect.

3. **Dynamics are fine; the LEVEL is wrong.** The per-step
   `heat_correction_w_m2` residual is tiny in every window (mean ≤0.5, rms
   ~5–12 W/m2), so the model tracks temperature increments. The defect is a
   persistent bias in the equilibrium level.

4. **The bias is both signs.** w09 (03-06) runs +2.7 C too warm; w10 (03-14)
   runs −2.3 C too cold. Not a uniform deficit.

5. **Driver regression (12 windows, T level error vs candidate drivers).** The
   pipe (heat-input) law is NOT the culprit (`corr ≈ ±0.2`). The strongest,
   most consistent correlates are:

   | driver | HPS | LED |
   |---|---|---|
   | screen closure | **−0.61** | **−0.75** |
   | inside–outside gradient | −0.54 | −0.53 |
   | radiation | −0.13 | −0.60 |
   | pipe ΔT / pipe temp | +0.22 | −0.17 |

   More screen closure / larger gradient → model runs colder. Physical reading:
   the model **under-retains heat under closed-screen, high-gradient (cold,
   insulated) conditions** — the screen's insulation is under-credited and/or the
   envelope loss is too strong at high gradient.

## Leading hypothesis

The **screen insulation + envelope heat-loss coupling** is mis-shaped: the model
loses too much heat when the energy screen is closed and the inside–outside
gradient is large, producing the cold bias in cold windows. This is the concrete
form of the deferred temperature-vs-gradient residual. The pipe→air input law is
ruled out as the primary cause.

Caveat: with only 12 windows the drivers are confounded — screen closure, low
radiation, high gradient and low outside temperature all co-occur on cold winter
nights. Univariate correlations cannot fully separate screen vs envelope vs
gradient. Next step must disentangle them.

## Plan

1. **Disentangle the confounded drivers** — multivariate regression and/or
   physical isolation (hold the screen model fixed and vary envelope loss, and
   vice versa) to attribute the bias between screen insulation and envelope-U
   gradient dependence.
2. Formulate the specific physics change (screen heat-transfer reduction factor
   and/or gradient-dependent envelope loss) with a testable prediction.
3. Apply behind the calibration knobs where possible; recalibrate.
4. Verify: cold-window T/VP error down, warm windows not regressed, fixed↔IVP
   parity gate green, explicit path byte-stable, full suite green.

## Repro

Diagnostics live in scratch scripts (window_diag, w10_diag, regress) driving
`simulate_greenlight_open_loop` on the HPS/LED 1d/8d/12-window OOS split with the
per-installation setpoint gain (HPS 0.03, LED 0.0). See
`examples/reverify_ivp_reliability.py` for the reliability harness.
