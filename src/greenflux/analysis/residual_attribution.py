"""Dynamic residual attribution for greenhouse balance errors."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from greenflux.components.air import GreenhouseAirParameters
from greenflux.systems.greenhouse_unit import GreenhouseUnitParameters, GreenhouseUnitState, GreenhouseUnitStep


@dataclass(frozen=True, kw_only=True)
class GreenhouseUnitResidualAttribution:
    """Equivalent hidden fluxes needed to close one simulated time step.

    Positive correction terms mean the model is missing a source or
    underestimating a gain. Negative source terms mean the model has too much
    source or is missing a sink.
    """

    dt_s: float
    observed_temperature_change_k: float
    simulated_temperature_change_k: float
    temperature_error_k: float
    inferred_heat_correction_w_m2: float
    observed_vapour_change_pa: float
    simulated_vapour_change_pa: float
    vapour_pressure_error_pa: float
    inferred_vapour_source_kg_m2_s: float
    inferred_vapour_sink_kg_m2_s: float
    observed_co2_change_mg_m3: float
    simulated_co2_change_mg_m3: float
    co2_error_mg_m3: float
    inferred_co2_source_mg_m2_s: float
    inferred_co2_sink_mg_m2_s: float

    def as_dict(self) -> dict[str, float]:
        return asdict(self)


def attribute_greenhouse_unit_residual(
    previous_state: GreenhouseUnitState,
    observed_next_state: GreenhouseUnitState,
    simulated_step: GreenhouseUnitStep,
    parameters: GreenhouseUnitParameters,
    *,
    dt_s: float,
) -> GreenhouseUnitResidualAttribution:
    """Infer equivalent hidden heat, vapour and CO2 forcing for one step.

    The function converts the difference between observed and simulated state
    increments into physically interpretable source terms using the same
    capacities as :class:`greenflux.systems.greenhouse_unit.GreenhouseUnit`.
    """

    if dt_s <= 0:
        raise ValueError("dt_s must be positive")

    observed_temperature_change_k = observed_next_state.air_temperature_k - previous_state.air_temperature_k
    simulated_temperature_change_k = simulated_step.state.air_temperature_k - previous_state.air_temperature_k
    temperature_error_k = observed_next_state.air_temperature_k - simulated_step.state.air_temperature_k
    air_capacity_j_k = GreenhouseAirParameters(
        floor_area_m2=parameters.floor_area_m2,
        height_m=parameters.height_m,
    ).heat_capacity_j_k
    heat_correction_w_m2 = temperature_error_k * air_capacity_j_k / dt_s / parameters.floor_area_m2

    observed_vapour_change_pa = observed_next_state.vapour_pressure_pa - previous_state.vapour_pressure_pa
    simulated_vapour_change_pa = simulated_step.state.vapour_pressure_pa - previous_state.vapour_pressure_pa
    vapour_error_pa = observed_next_state.vapour_pressure_pa - simulated_step.state.vapour_pressure_pa
    vapour_source_kg_m2_s = vapour_error_pa / dt_s / parameters.vapour_capacity_pa_s_kg

    observed_co2_change_mg_m3 = observed_next_state.co2_mg_m3 - previous_state.co2_mg_m3
    simulated_co2_change_mg_m3 = simulated_step.state.co2_mg_m3 - previous_state.co2_mg_m3
    co2_error_mg_m3 = observed_next_state.co2_mg_m3 - simulated_step.state.co2_mg_m3
    co2_source_mg_m2_s = co2_error_mg_m3 * parameters.co2_capacity_m / dt_s

    return GreenhouseUnitResidualAttribution(
        dt_s=dt_s,
        observed_temperature_change_k=observed_temperature_change_k,
        simulated_temperature_change_k=simulated_temperature_change_k,
        temperature_error_k=temperature_error_k,
        inferred_heat_correction_w_m2=heat_correction_w_m2,
        observed_vapour_change_pa=observed_vapour_change_pa,
        simulated_vapour_change_pa=simulated_vapour_change_pa,
        vapour_pressure_error_pa=vapour_error_pa,
        inferred_vapour_source_kg_m2_s=vapour_source_kg_m2_s,
        inferred_vapour_sink_kg_m2_s=max(0.0, -vapour_source_kg_m2_s),
        observed_co2_change_mg_m3=observed_co2_change_mg_m3,
        simulated_co2_change_mg_m3=simulated_co2_change_mg_m3,
        co2_error_mg_m3=co2_error_mg_m3,
        inferred_co2_source_mg_m2_s=co2_source_mg_m2_s,
        inferred_co2_sink_mg_m2_s=max(0.0, -co2_source_mg_m2_s),
    )


__all__ = [
    "GreenhouseUnitResidualAttribution",
    "attribute_greenhouse_unit_residual",
]
