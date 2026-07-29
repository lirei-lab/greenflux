"""A linear vapour-balance surrogate for fast-layer humidity control.

Works in **vapour pressure**, not relative humidity: RH mixes the vapour and thermal states, so a
model fitted on RH carries the temperature dynamics with it. In vapour terms the balance is the
physical one and is linear in its coefficients:

    VP(t+1) - VP(t) = c_transp * light + c0 - k * roof * (VP - VP_out)

- ``c_transp`` — vapour added by transpiration, driven by light.
- ``c0`` — the light-independent baseline (residual transpiration, leaks, condensation offset).
- ``k`` — ventilation gain: opening the roof exchanges air with the outside, so removal is
  proportional to the opening *and* to the indoor-outdoor vapour difference.

A humidity limit converts exactly: ``RH <= limit`` is ``VP <= limit * p_sat(T)``.

This module is pure (no simulator import) so the fit can be unit-tested on synthetic data, and —
per this repository's hard-won lesson — the fitted model must be validated **out of sample over
its operating envelope** before any controller conclusion is drawn from it.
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
    """Fitted coefficients of the linear vapour balance (per control step)."""

    transpiration_pa_per_w: float
    baseline_pa_per_step: float
    ventilation_gain_per_step: float


def fit_humidity_model(observations) -> HumidityModel:
    """Least-squares fit of the vapour balance from plant observations."""

    rows = list(observations)
    if not rows:
        raise ValueError("need at least one observation to fit the humidity model")

    light = np.array([o.light_w_m2 for o in rows], dtype=float)
    driving = np.array(
        [o.roof_opening * (o.vapour_pressure_pa - o.outdoor_vapour_pressure_pa) for o in rows],
        dtype=float,
    )
    delta = np.array(
        [o.next_vapour_pressure_pa - o.vapour_pressure_pa for o in rows], dtype=float
    )
    design = np.column_stack([light, np.ones_like(light), -driving])
    coefficients, *_ = np.linalg.lstsq(design, delta, rcond=None)
    return HumidityModel(
        transpiration_pa_per_w=float(coefficients[0]),
        baseline_pa_per_step=float(coefficients[1]),
        ventilation_gain_per_step=float(coefficients[2]),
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

    return vapour_pressure_pa + (
        model.transpiration_pa_per_w * light_w_m2
        + model.baseline_pa_per_step
        - model.ventilation_gain_per_step
        * roof_opening
        * (vapour_pressure_pa - outdoor_vapour_pressure_pa)
    )
