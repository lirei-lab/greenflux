"""The macro surrogate as a fast, deterministic 'plant' for one week under a realized path.

Uses the SAME production/cost/timing equations as the two-stage LP (stochastic_planning), so a
Monte Carlo sweep that executes this plant is self-consistent with the planner's model.
"""

from __future__ import annotations

from collections.abc import Sequence


def macro_week_outcome(
    *,
    temperature_c: float,
    light_w_m2: float,
    co2_ppm: float,
    outdoor_temperature_c: Sequence[float],
    solar_dli: Sequence[float],
    coefficients,
    base_temperature_c: float,
    light_w_to_mol_m2_day: float,
    boiler_efficiency: float,
) -> tuple[float, float, float]:
    """Return ``(biomass_gain_kg_m2, gas_kwh_m2, degree_days)`` for one week (days=1 each)."""

    biomass = 0.0
    gas_deficit_degree_days = 0.0
    degree_days = 0.0
    for outdoor, dli in zip(outdoor_temperature_c, solar_dli):
        biomass += (
            coefficients.biomass_kg_per_light_mol * (dli + light_w_to_mol_m2_day * light_w_m2)
            + coefficients.biomass_kg_per_co2_ppm * co2_ppm
        )
        gas_deficit_degree_days += max(temperature_c - outdoor, 0.0)
        degree_days += temperature_c - base_temperature_c
    gas_kwh = coefficients.gas_kwh_per_degreeday_m2 * gas_deficit_degree_days / boiler_efficiency
    return biomass, gas_kwh, degree_days
