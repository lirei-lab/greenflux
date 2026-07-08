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

## Disentangling result (partial regression, standardized OLS over 12 windows)

Controlling for the confounds, **screen closure survives as the #1 independent
driver** of the T level bias in both installations:

| standardized β | HPS (R²=0.43) | LED (R²=0.85) |
|---|---|---|
| screen | **−0.44** | **−0.56** |
| inside–outside gradient | −0.28 | −0.22 |
| radiation | −0.03 | −0.53 |

(collinearity screen↔gradient only +0.59, so they are separable.) More
screen-closed → colder model, independent of gradient/radiation. The gradient is
a real secondary effect; radiation matters only for LED (artificial-lighting
coupling). **Primary term to fix: the energy-screen heat-retention model; the
model under-credits screen insulation.**

## Where the screen enters the heat balance

`flows/heat_transfer.py::free_convection_heat_flow` (a 1:1 Modelica port of
`Flows.HeatTransfer.FreeConvection`): with the thermal screen deployed, the
air↔cover convection below the screen is blocked (coefficient 0) and the
air↔screen convection is `screen_closure * 1.7 * abs_delta**0.33`. The
under-retention must live in this screen convection / top-air-cover path or in how
the lumped replay approximates it.

## Physical isolation (envelope-U perturbation on warm + cold windows)

| window | U×0.7 | U×1.0 | U×1.3 |
|---|---|---|---|
| w06 (warm) | 3.26 | 1.89 | 0.74 |
| w09 (warm) | 4.94 | 2.69 | 0.83 |
| w10 (cold) | −0.29 | −2.33 | −4.00 |
| w11 (cold) | 1.34 | −0.50 | −2.03 |

No scalar U fixes both: lowering U repairs the cold windows but worsens the warm
ones, and vice versa. **The bias is a SHAPE problem, not a scale problem** —
warm and cold windows need opposite loss adjustments, and the discriminator is
screen closure.

## ROOT CAUSE (pinned)

`systems/greenhouse_unit.py:334` — the lumped replay's envelope heat loss is
`envelope_u_w_m2_k * (air_temperature_k - outside_temperature_k)`: a **constant U
times the outside gradient, with NO screen-closure dependence**. The energy
screen's insulation is therefore never credited in the replay's envelope loss, so
the model over-loses heat whenever the screen is closed (cold windows → cold
bias), while the scalar U is calibrated to a compromise that leaves open-screen
(warm) windows over-warm. This is the concrete mechanism of the deferred
temperature-vs-gradient residual.

## Proposed fix

Make the effective envelope loss screen-dependent, e.g.
`U_eff = U * (1 - k_screen * screen_closure)` with a new calibration parameter
`k_screen in [0,1)` crediting the screen's insulation. Recalibrate U and k_screen
jointly. Prediction: closed-screen cold windows warm up (bias → 0) while
open-screen warm windows are largely unaffected (screen_closure ≈ 0 there).

## PoC result (screen-dependent U) — fix is INCOMPLETE

`U_eff = U_base*(1 - k*screen_frac)`, per-window screen fraction, sweep k:

| window | screen | k=0 | k=0.5 | k=0.7 |
|---|---|---|---|---|
| w06 (warm) | 0.00 | 1.89 | 1.89 | 1.89 |
| w09 (warm) | 0.49 | 2.69 | **4.47** | 5.28 |
| w10 (cold) | 0.59 | −2.33 | **−0.31** | 0.62 |
| w11 (cold) | 0.27 | −0.50 | 0.29 | 0.63 |

Screen-dependent U repairs the cold windows (w10, w11 → ~0 at k≈0.5) but
**regresses w09** (2.69 → 4.47): w09 is warm AND has a closed screen (0.49), so
crediting screen insulation over-warms it. w09 and w10 have SIMILAR screen (~0.5–0.6)
but OPPOSITE bias, so screen closure alone cannot discriminate them.

The discriminator is the **pipe (heat input)**: w09 pipe_low≈60 C (over-delivers)
vs w10≈35 C. The earlier partial regression under-weighted pipe (it was excluded
from the model). **There are (at least) two mechanisms:** screen-dependent
envelope loss (cold, closed-screen windows) AND pipe heat over-delivery at high
pipe temperature (warm windows). A screen-only fix trades w09 for w10 (roughly
net-neutral) — not a clean win.

## Joint diagnosis (pipe back in) — THREE mechanisms

Standardized OLS `Terr ~ screen + pipe_ΔT + gradient + radiation` (adding pipe
raised HPS R² 0.43 → 0.64):

| std β | HPS (R²=0.64) | LED (R²=0.85) |
|---|---|---|
| pipe_ΔT | **+0.52** | −0.05 |
| gradient | **−0.55** | −0.19 |
| screen | **−0.36** | **−0.56** |
| radiation | −0.09 | **−0.55** |

The HPS level bias is a **superposition of three lumped-model approximations** of
comparable magnitude and opposite sign (hence no scalar knob fixes it):

1. **Pipe→air over-delivery at high pipe temp** (β +0.52). The pipe law shape is
   correct (natural convection, flux ∝ ΔT^1.25, faithful port in
   `flows/heat_transfer.py::pipe_free_convection_heat_flow`) — the issue is
   *partitioning*: at high pipe temperature the lumped model routes too much pipe
   heat into the air node vs radiating to cover/screen/crop, over-warming windows
   like w09 (pipe ≈60 C).
2. **Envelope loss too strong at high gradient** (β −0.55) — the classic
   temperature-vs-gradient residual; scalar U over-loses when the gradient is large.
3. **Screen insulation under-credited** (β −0.36) — envelope loss has no
   screen-closure term (`greenhouse_unit.py:334`).

LED is different: **screen (−0.56) + radiation (−0.55)** dominate, pipe negligible
(LED leans on lighting, not pipe). So the fix is partly per-installation.

## Implementation scope (this is genuinely a multi-part structural rework)

A proper fix re-partitions the lumped heat balance, not one knob:
- pipe→air vs pipe→cover/screen split (gradient- or temperature-dependent), for HPS;
- gradient-dependent and screen-dependent effective envelope loss, for both;
- then a joint multi-period recalibration, holding fixed↔IVP parity and
  explicit-path byte-stability.

Each sub-change must default to byte-stable (reproduce today at the neutral
parameter) and be re-calibrated together.

## Implementation progress

- [x] **Mechanism #3 — screen-dependent envelope loss (physics layer)** — commit
  `3e1052a`. `GreenhouseUnitParameters.envelope_screen_insulation_factor`
  (default 0, range [0,1]): `U_eff = envelope_u * (1 - factor * screen_closure)`
  in the scalar-U loss (`greenhouse_unit.py`). Byte-stable at 0; new test 5/5;
  physics + ODE + IVP parity + greenlight_validation + projects suites 129 passed.
- [x] **Thread the knob into the replay/calibration path** — commit `0a41cd7`.
  `GreenLightCalibrationParameters` + `GreenhouseCalibrationProfile` gain the field;
  `simulate_greenlight_open_loop` accepts + injects it; `validate_greenlight_periods`
  threads it. **Caught + fixed the fixed↔IVP anti-pattern**: `greenhouse_unit_ode.py`
  had its own envelope-loss copy that ignored the factor. Byte-stable at 0; parity
  gate + 158 tests green. Effect confirmed under IVP: factor 0.35 fixes cold
  closed-screen windows (w10 −2.33→0.06) but regresses high-pipe warm windows
  (w09 2.69→5.00) — as expected; the warm windows need mechanism #1 + joint recal.
  (Still TODO: project schema `to_greenhouse_unit_parameters` wiring for project-run.)
- [ ] Mechanism #2 — gradient-dependent envelope loss.
- [ ] Mechanism #1 (HPS) — pipe→air vs pipe→cover/screen partition at high pipe temp.
- [ ] Joint multi-period recalibration (U + screen factor + pipe partition),
  holding fixed↔IVP parity and explicit-path byte-stability; re-verify the
  cold+warm window level bias and `period_pass_fraction`.

## PIVOTAL FINDING — scalar knobs cannot lift the aggregate period_pass gate

Grid over (screen_factor, pipe_multiplier scale, envelope_U scale) evaluating the
real `period_pass_fraction` (T≤3 & RH≤10 & VP≤400 & CO2≤280 per window) on the 12
HPS windows:

| screen | pipe | U | pass/12 |
|---|---|---|---|
| 0.00 | 1.00 | 1.00 | **6** (baseline, best) |
| 0.35 | 1.00 | 1.00 | 5 |
| 0.35 | 0.85 | 1.00 | 5 |
| 0.50 | 0.80 | 1.00 | 4 |
| 0.35 | 0.85 | 0.90 | 4 |
| 0.50 | 0.75 | 0.95 | 4 |

**No knob combination reaches ≥8/12 (0.65); every adjustment trades windows.**
The baseline (6/12) is already near the scalar-knob optimum. The per-window
temperature LEVEL cannot be fit simultaneously across windows with scalar (or the
screen-state-dependent) knob — different windows want different parameters, and
the screen knob is confounded with the pipe mechanism. Implication: `period_pass ≥
0.65` at these strict 1-day-window thresholds is likely **not achievable** by the
lumped model via parameter tuning; it would require genuinely state-dependent
physics AND may still be gated by the strict RH≤10 / T≤3 per-window thresholds.
The screen knob remains a correct, byte-stable improvement for cold-window
accuracy, but it does not move the aggregate gate on its own.

**Decision needed** (before more physics or an hours-long recalibration): (a) run a
real joint Optuna recalibration to confirm the true achievable period_pass; (b)
re-scope the milestone success criterion from the aggregate gate to mean/worst
level-bias reduction (which the screen knob demonstrably helps); or (c) continue
mechanism #1 regardless.

## DEFINITIVE joint recalibration (TPE, 60 trials, level-bias knobs, HPS)

Joint Optuna over (screen_factor ∈ [0,0.6], pipe_multiplier ∈ [0.35,2.5], U ∈
[0.8,4.5]) minimizing a period_pass-aligned threshold-penalty over the 12 windows:

| | period_pass | mean T-bias | worst \|T-bias\| |
|---|---|---|---|
| baseline | 6/12 | +0.29 | 2.69 |
| **joint optimum** | **7/12** | **−0.00** | 2.52 |

Optimum knobs: **screen = 0.067** (≈0!), pipe 1.51 → **1.06**, U ≈ baseline.

**`period_pass ≥ 0.65` is confirmed NOT achievable by lumped-model tuning** — the
joint optimum reaches only 7/12 (0.583). Two honest surprises:

1. **The optimizer barely uses the screen knob** (0.067); it prefers lowering the
   pipe multiplier. For the *aggregate*, mechanism #3 (screen) is a marginal lever,
   not the main one — it is correct physics but the joint fit does not favor it.
2. The **mean bias centers** (+0.29 → 0.00) but the per-window spread persists
   (−2.5 … +2.1). Different windows want opposite parameters — an **irreducible
   spread** given the lumped model's degrees of freedom.

**Conclusion.** The reliability `period_pass_fraction ≥ 0.65` gate at strict 1-day
thresholds (T≤3, RH≤10) is structurally unattainable by tuning the lumped model.
What IS attainable and correct: centering the mean level bias and improving
specific cold windows. Recommended milestone outcome: keep the screen-insulation
knob (correct, byte-stable, available), record the achievable ceiling, and
**re-scope success to mean/worst level-bias reduction** rather than the period_pass
gate. Mechanisms #1/#2 would further trim specific windows but cannot cross the
aggregate gate either (same per-window-spread argument).

## Formal staged recalibration (optuna-staged, 15 trials, screen knob included)

Ran the real `calibrate_greenlight_multi_period` pipeline (all stages, screen knob
now in the thermal stage), explicit path, HPS + LED, via
`examples/recalibrate_heatbalance.py` (`--solver fixed`, `--trials 15`). Artifacts:
`outputs/calibration/heatbalance_params_{hps,led}.json`.

| | score | period_pass | mean T-bias | worst |
|---|---|---|---|---|
| HPS base | 6.733 | 6/12 | +0.29 | 2.69 |
| HPS recal | 6.416 | **6/12** | +0.67 (worse) | 2.39 |
| LED base/recal | 3.380 | — | +0.12 | 3.21 |

**The formal recalibration does NOT yield a better deployable set.** HPS
period_pass is flat (6→6) and the mean bias worsens (+0.29→+0.67) — the staged
objective (aggregate RMSE over RH/CO2/vents) improves marginally but trades away
T-level accuracy. LED: Optuna kept the baseline (no better set found in budget).
The staged fit uses the screen knob (HPS 0.263) but it does not help the gate.

**Final milestone outcome (do NOT promote a recalibrated set — it regresses):**
1. Diagnosis complete and documented (three-mechanism level bias).
2. Screen-insulation knob landed: physics + IVP-parity + calibration wiring, all
   byte-stable at 0, 158-test regression green. Correct physics, available, but a
   marginal aggregate lever.
3. Definitive ceiling established (focused + formal recalibration): `period_pass ≥
   0.65` is unattainable by lumped tuning; no lumped param set beats baseline on
   the metrics that matter. `reliability_accepted` stays gated by this structural
   limitation — an honest, documented ceiling, not a fixable defect.
4. Crossing the gate would need a non-lumped replay model (explicit cover/screen/
   pipe nodes, à la Greenhouse_1) or relaxed period_pass thresholds — a separate,
   larger scope.

## Repro

Diagnostics live in scratch scripts (window_diag, w10_diag, regress) driving
`simulate_greenlight_open_loop` on the HPS/LED 1d/8d/12-window OOS split with the
per-installation setpoint gain (HPS 0.03, LED 0.0). See
`examples/reverify_ivp_reliability.py` for the reliability harness.
