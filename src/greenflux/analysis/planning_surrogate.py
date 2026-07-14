"""Macro surrogate coefficients fit from simulator observations (pure least squares).

The forward simulator is run at spread constant setpoints (in the example); each run
yields one MacroObservation. Here we fit the linear macro relationships the LP uses:
  gas_kwh_m2      ≈ (gas_kwh_per_degreeday) · max(T_target − T_out, 0) · days
  biomass_gain    ≈ (biomass_kg_per_light_mol · DLI + biomass_kg_per_co2_ppm · X) · days
No simulator import here — keeps this unit testable in isolation.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class MacroObservation:
    """One simulator run reduced to macro aggregates."""

    target_temperature_c: float
    outdoor_temperature_c: float
    light_sum_mol_m2_day: float
    co2_ppm_above_ambient: float
    days: float
    gas_kwh_m2: float
    biomass_gain_kg_m2: float


@dataclass(frozen=True)
class MacroCoefficients:
    """Fitted linear macro coefficients used by the planning LP."""

    gas_kwh_per_degreeday_m2: float
    biomass_kg_per_light_mol: float
    biomass_kg_per_co2_ppm: float


def fit_macro_coefficients(
    observations: list[MacroObservation], *, boiler_efficiency: float
) -> MacroCoefficients:
    """Least-squares fit of the macro coefficients from simulator observations."""

    if not observations:
        raise ValueError("need at least one observation to fit macro coefficients")

    # Gas: single-coefficient regression through the origin on degree-day-deficit.
    deficit_dd = np.array(
        [max(o.target_temperature_c - o.outdoor_temperature_c, 0.0) * o.days for o in observations]
    )
    gas = np.array([o.gas_kwh_m2 for o in observations])
    denom = float(np.dot(deficit_dd, deficit_dd))
    gas_per_dd = float(np.dot(deficit_dd, gas) / denom) if denom > 0 else 0.0

    # Biomass: two-coefficient regression on (DLI*days, CO2*days), non-negative.
    dli_days = np.array([o.light_sum_mol_m2_day * o.days for o in observations])
    co2_days = np.array([o.co2_ppm_above_ambient * o.days for o in observations])
    biomass = np.array([o.biomass_gain_kg_m2 for o in observations])
    design = np.column_stack([dli_days, co2_days])
    coef, *_ = np.linalg.lstsq(design, biomass, rcond=None)
    light_coef = max(float(coef[0]), 0.0)
    co2_coef = max(float(coef[1]), 0.0)

    return MacroCoefficients(
        gas_kwh_per_degreeday_m2=gas_per_dd,
        biomass_kg_per_light_mol=light_coef,
        biomass_kg_per_co2_ppm=co2_coef,
    )
