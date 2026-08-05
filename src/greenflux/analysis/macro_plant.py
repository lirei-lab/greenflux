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
) -> tuple[float, float, float]:
    """Return ``(biomass_gain_kg_m2, gas_kwh_m2, degree_days)`` for one week (days=1 each).

    Lamps heat the greenhouse, so the daily heating deficit is
    ``max(T - T_out - k*light, 0)`` with ``k = heating_offset_c_per_light_w``.
    The fitted gas coefficient already maps degree-days to FUEL kWh, so no boiler efficiency
    enters here.
    """

    biomass = 0.0
    gas_deficit_degree_days = 0.0
    degree_days = 0.0
    for outdoor, dli in zip(outdoor_temperature_c, solar_dli):
        biomass += (
            coefficients.biomass_kg_per_light_mol * (dli + light_w_to_mol_m2_day * light_w_m2)
            + coefficients.biomass_kg_per_co2_ppm * co2_ppm
        )
        gas_deficit_degree_days += max(
            temperature_c - outdoor - coefficients.heating_offset_c_per_light_w * light_w_m2, 0.0
        )
        degree_days += temperature_c - base_temperature_c
    # the fitted coefficient is already FUEL kWh per degree-day, so no second efficiency divide
    gas_kwh = coefficients.gas_kwh_per_degreeday_m2 * gas_deficit_degree_days
    return biomass, gas_kwh, degree_days


def macro_yield_gain_from_response(
    *,
    response,
    day: int,
    cumulative_light_mol: float,
    banked_yield_kg_m2: float,
) -> float:
    """Biomass gain over one step, read off the MEASURED concave response.

    The linear ``biomass_kg_per_light_mol · DLI`` production above is what the planner used to
    believe. When the planner is given a measured response instead, this plant must follow it too:
    the whole point of the macro sweep is that planner and plant share a model, so the sweep
    measures the value of information rather than a model mismatch. Leaving this on the linear
    form while the planner saturates makes the two disagree and the sweep meaningless.

    Cumulative yield is non-decreasing in both day and light, so the gain is non-negative; a
    negative value means the response was queried off its measured support and is returned as-is
    rather than clipped, because silently flooring it would hide the error.
    """

    return response.curve_for_day(day).evaluate(cumulative_light_mol) - banked_yield_kg_m2
