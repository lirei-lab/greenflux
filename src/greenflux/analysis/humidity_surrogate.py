"""A relaxation vapour-balance surrogate for fast-layer humidity control.

Works in **vapour pressure**, not relative humidity: RH mixes the vapour and thermal states, so a
model fitted on RH carries the temperature dynamics with it. A humidity limit converts exactly —
``RH <= limit`` is ``VP <= limit * p_sat(T)``.

**Why a relaxation form and not an increment.** An earlier increment model
(``dVP = c*light + c0 - k*roof*(VP - VP_out)``) failed validation against the plant with a
*negative* in-sample R², because the greenhouse very nearly reaches its vapour equilibrium within
one hour (measured: RH swinging from 101 % to 48 % in a single hour at roof 0.25). A linear
increment overshoots when the exchange rate times the step approaches 1. The physical form is a
relaxation toward an equilibrium:

    rate  = base_exchange + ventilation_rate * roof        [1/h]
    VP_eq = VP_out + (transpiration * light + baseline) / rate
    VP(t+1) = VP_eq + (VP(t) - VP_eq) * exp(-rate * dt)

``base_exchange`` matters: with the roof shut there is still infiltration and condensation, i.e. a
removal proportional to the vapour excess. The earlier model had none, so at ``roof = 0`` it could
only add vapour at a constant rate.

The model is nonlinear in the two rate coefficients but linear in the two source coefficients, so
it is fitted by a deterministic grid search over the rates with an inner least-squares solve —
the same pattern used for the lamp-heat credit in ``planning_surrogate``.

**VALIDATION VERDICT (2026-07-29): this surrogate is NOT fit for control.** Fitted on days 30/45
at roof 0.0/0.1/0.3 and tested out of sample on days 62/78 at roof 0.05/0.2/0.5:

    increment form (superseded)  in-sample R2 -0.156   out-of-sample RMSE 644 Pa
    relaxation form (this one)   in-sample R2 +0.188   out-of-sample RMSE 620 Pa
    baselines out of sample:     persistence 669 Pa    constant mean 668 Pa

Beating persistence by 7 % is not a usable model: the 85 % RH limit at 18 C sits at ~1754 Pa, so a
620 Pa error is ~35 % of the threshold and a controller would be systematically wrong about
whether it is violating. The residual bias is structural (-509 Pa at roof 0.05 vs -133 Pa at
roof 0.50) and the fitted 976 Pa/h baseline is implausibly large, i.e. it is absorbing a missing
term.

**Why, structurally:** the plant's humidity is not a single-state first-order system.
``GreenhouseUnitState`` carries a separate ``moisture_buffer_vapour_pressure_pa`` node plus cover,
screen and floor temperatures that drive condensation — several coupled states. A four-parameter
single-state model cannot represent it, which two independent functional forms now confirm.

The module is kept because the finding is worth keeping and the fit is correct as implemented; it
should not be used as a controller prediction model without first passing the validation above.
A measured alternative exists: one hour of the full simulator costs ~0.11 s, so a controller can
use the **simulator itself** as its predictor (5 openings x 10 scenarios x 168 h ~ 15 min), which
also removes surrogate error as a confounder from any chance-constraint comparison.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class HumidityObservation:
    """One step of the plant, reduced to the vapour balance."""

    vapour_pressure_pa: float
    outdoor_vapour_pressure_pa: float
    light_w_m2: float
    roof_opening: float
    next_vapour_pressure_pa: float


@dataclass(frozen=True)
class HumidityModel:
    """Fitted coefficients of the relaxation vapour balance."""

    transpiration_pa_per_w: float
    baseline_pa_per_hour: float
    base_exchange_rate_per_hour: float
    ventilation_rate_per_hour: float
    step_hours: float = 1.0


def _predict(model_rates, sources, observations, step_hours):
    base_exchange, ventilation_rate = model_rates
    transpiration, baseline = sources
    out = []
    for o in observations:
        rate = base_exchange + ventilation_rate * o.roof_opening
        rate = max(rate, 1e-6)
        vp_eq = o.outdoor_vapour_pressure_pa + (
            transpiration * o.light_w_m2 + baseline
        ) / rate
        decay = np.exp(-rate * step_hours)
        out.append(vp_eq + (o.vapour_pressure_pa - vp_eq) * decay)
    return np.array(out)


def fit_humidity_model(observations, *, step_hours: float = 1.0) -> HumidityModel:
    """Fit the relaxation balance: grid over the rates, least squares for the sources."""

    rows = list(observations)
    if not rows:
        raise ValueError("need at least one observation to fit the humidity model")

    vp = np.array([o.vapour_pressure_pa for o in rows], dtype=float)
    vp_out = np.array([o.outdoor_vapour_pressure_pa for o in rows], dtype=float)
    light = np.array([o.light_w_m2 for o in rows], dtype=float)
    roof = np.array([o.roof_opening for o in rows], dtype=float)
    target = np.array([o.next_vapour_pressure_pa for o in rows], dtype=float)

    best = (float("inf"), 0.0, 0.0, 0.0, 0.0)
    for base_exchange in np.arange(0.05, 2.01, 0.05):
        for ventilation_rate in np.arange(0.1, 6.01, 0.1):
            rate = np.maximum(base_exchange + ventilation_rate * roof, 1e-6)
            decay = np.exp(-rate * step_hours)
            # target = vp_eq*(1-decay) + vp*decay, with vp_eq = vp_out + (c*light + c0)/rate
            # => (target - vp*decay - vp_out*(1-decay)) = (1-decay)/rate * (c*light + c0)
            weight = (1.0 - decay) / rate
            lhs = target - vp * decay - vp_out * (1.0 - decay)
            design = np.column_stack([weight * light, weight])
            coefficients, *_ = np.linalg.lstsq(design, lhs, rcond=None)
            residual = float(np.sum((design @ coefficients - lhs) ** 2))
            if residual < best[0]:
                best = (
                    residual,
                    float(coefficients[0]),
                    float(coefficients[1]),
                    float(base_exchange),
                    float(ventilation_rate),
                )
    _, transpiration, baseline, base_exchange, ventilation_rate = best
    return HumidityModel(
        transpiration_pa_per_w=transpiration,
        baseline_pa_per_hour=baseline,
        base_exchange_rate_per_hour=base_exchange,
        ventilation_rate_per_hour=ventilation_rate,
        step_hours=step_hours,
    )


def predict_next_vapour_pressure(
    model: HumidityModel,
    *,
    vapour_pressure_pa: float,
    outdoor_vapour_pressure_pa: float,
    light_w_m2: float,
    roof_opening: float,
) -> float:
    """One-step-ahead vapour pressure under a candidate roof opening."""

    rate = max(
        model.base_exchange_rate_per_hour + model.ventilation_rate_per_hour * roof_opening,
        1e-6,
    )
    vp_eq = outdoor_vapour_pressure_pa + (
        model.transpiration_pa_per_w * light_w_m2 + model.baseline_pa_per_hour
    ) / rate
    decay = float(np.exp(-rate * model.step_hours))
    return vp_eq + (vapour_pressure_pa - vp_eq) * decay
