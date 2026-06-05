"""Composable greenhouse unit model.

This module is the Python-side assembly point for the physical helpers ported
from the Modelica library. It is intentionally explicit: every flux returned by
``GreenhouseUnit.step`` is visible, so future equation-level parity work can
replace individual terms without changing the public shape of the model.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from greenflux.components.air import AirState, GreenhouseAir, GreenhouseAirParameters
from greenflux.equipment.ventilation import RoofVent
from greenflux.equipment.envelope import EnvelopeAssembly, EnvelopeBoundaryHeatLoss
from greenflux.crop.model import StagedTomatoCropModel
from greenflux.crop.state import TomatoStagedCropState
from greenflux.flows.heat_and_vapour import ventilation_heat_and_vapour
from greenflux.flows.mass_transfer import co2_ventilation2_flow
from greenflux.flows.canopy_transpiration import canopy_transpiration
from greenflux.equations.psychrometrics import saturated_vapour_pressure, water_vapour_pressure
from greenflux.components.solar import SolarModel, SolarModelParameters


@dataclass(frozen=True, kw_only=True)
class GreenhouseUnitParameters:
    floor_area_m2: float = 1.4e4
    height_m: float = 4.0
    window_length_m: float = 1.0
    window_width_m: float = 1.0
    roof_vent: RoofVent = field(default_factory=RoofVent)
    envelope_u_w_m2_k: float = 5.5
    envelope_assembly: EnvelopeAssembly | None = None
    lighting_heat_fraction: float = 0.58
    lighting_par_umol_j: float = 2.3
    co2_capacity_m: float = 4.0
    co2_ventilation_exchange_multiplier: float = 1.0
    vapour_capacity_pa_s_kg: float = 1.0e5
    solar: SolarModelParameters = field(default_factory=SolarModelParameters)


@dataclass(frozen=True)
class GreenhouseUnitState:
    air_temperature_k: float
    vapour_pressure_pa: float
    co2_mg_m3: float
    crop: TomatoStagedCropState


@dataclass(frozen=True, kw_only=True)
class GreenhouseUnitInputs:
    outside_temperature_k: float
    outside_relative_humidity_percent: float
    outside_co2_mg_m3: float = 700.0
    wind_speed_m_s: float = 0.0
    global_radiation_w_m2: float = 0.0
    sky_temperature_k: float | None = None
    roof_opening: float = 0.0
    screen_closure: float = 0.0
    heating_power_w_m2: float = 0.0
    lighting_power_w_m2: float = 0.0
    co2_injection_mg_m2_s: float = 0.0
    vapour_source_kg_m2_s: float = 0.0
    vapour_sink_kg_m2_s: float = 0.0


@dataclass(frozen=True)
class GreenhouseUnitFluxes:
    solar_air_w_m2: float
    solar_canopy_w_m2: float
    solar_floor_w_m2: float
    heating_w_m2: float
    lighting_heat_w_m2: float
    ventilation_exchange_m3_m2_s: float
    ventilation_natural_exchange_m3_m2_s: float
    ventilation_leakage_exchange_m3_m2_s: float
    ventilation_flow_reduction_factor: float
    ventilation_heat_w_m2: float
    envelope_loss_w_m2: float
    vapour_source_kg_m2_s: float
    crop_transpiration_kg_m2_s: float
    crop_transpiration_w_m2: float
    vapour_sink_kg_m2_s: float
    vapour_ventilation_kg_s: float
    co2_injection_mg_m2_s: float
    co2_ventilation_exchange_m3_m2_s: float
    co2_ventilation_mg_m2_s: float
    crop_co2_exchange_mg_m2_s: float
    envelope_boundary_losses: tuple[EnvelopeBoundaryHeatLoss, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class GreenhouseUnitStep:
    state: GreenhouseUnitState
    fluxes: GreenhouseUnitFluxes
    air: AirState


class GreenhouseUnit:
    """Reusable explicit greenhouse unit assembly."""

    def __init__(
        self,
        parameters: GreenhouseUnitParameters | None = None,
        crop_model: StagedTomatoCropModel | None = None,
        solar_model: SolarModel | None = None,
    ):
        self.parameters = parameters or GreenhouseUnitParameters()
        self.crop_model = crop_model or StagedTomatoCropModel()
        self.solar_model = solar_model or SolarModel(self.parameters.solar)

    def air_parameters(self) -> GreenhouseAirParameters:
        return GreenhouseAirParameters(
            floor_area_m2=self.parameters.floor_area_m2,
            height_m=self.parameters.height_m,
        )

    def step(
        self,
        state: GreenhouseUnitState,
        inputs: GreenhouseUnitInputs,
        *,
        dt_s: float,
        time_s: float = 0.0,
    ) -> GreenhouseUnitStep:
        if dt_s <= 0:
            raise ValueError("dt_s must be positive")
        p = self.parameters
        air = GreenhouseAir(self.air_parameters())
        outside_vp = water_vapour_pressure(
            inputs.outside_temperature_k - 273.15,
            inputs.outside_relative_humidity_percent,
        )
        lai = self.crop_model.lai(state.crop)
        solar = self.solar_model.compute(
            inputs.global_radiation_w_m2,
            leaf_area_index=lai,
            thermal_screen_closure=inputs.screen_closure,
        )
        par_umol_m2_s = solar.canopy_par_umol_m2_s + inputs.lighting_power_w_m2 * p.lighting_par_umol_j
        crop_next, crop_rates, _fruit_rates = self.crop_model.step(
            state.crop,
            dt_s=dt_s,
            par_umol_m2_s=par_umol_m2_s,
            co2_umol_mol=state.co2_mg_m3 / 1.94,
            temperature_c=state.air_temperature_k - 273.15,
            time_s=time_s,
        )
        ventilation = ventilation_heat_and_vapour(
            floor_area_m2=p.floor_area_m2,
            temperature_a_k=state.air_temperature_k,
            temperature_b_k=inputs.outside_temperature_k,
            vapour_pressure_a_pa=state.vapour_pressure_pa,
            vapour_pressure_b_pa=outside_vp,
            wind_speed_m_s=inputs.wind_speed_m_s,
            roof_opening=inputs.roof_opening,
            screen_closure=inputs.screen_closure,
            thermal_screen=inputs.screen_closure > 0.0,
            discharge_coefficient=p.roof_vent.discharge_coefficient,
            wind_pressure_coefficient=p.roof_vent.wind_pressure_coefficient,
            roof_to_floor_area_ratio=p.roof_vent.roof_to_floor_area_ratio,
            vent_height_m=p.roof_vent.vent_height_m,
            leakage_coefficient=p.roof_vent.leakage_coefficient,
            flow_resistance_coefficient=p.roof_vent.flow_resistance_coefficient,
            screen_flow_resistance_coefficient=p.roof_vent.screen_flow_resistance_coefficient,
        )
        envelope_boundary_losses = (
            p.envelope_assembly.boundary_heat_losses(
                inside_temperature_k=state.air_temperature_k,
                outside_temperature_k=inputs.outside_temperature_k,
            )
            if p.envelope_assembly is not None
            else ()
        )
        envelope_loss_w_m2 = (
            sum(loss.heat_loss_w_m2 for loss in envelope_boundary_losses)
            if envelope_boundary_losses
            else p.envelope_u_w_m2_k * (state.air_temperature_k - inputs.outside_temperature_k)
        )
        crop_transpiration = canopy_transpiration(
            floor_area_m2=p.floor_area_m2,
            vapour_pressure_canopy_pa=saturated_vapour_pressure(state.air_temperature_k - 273.15),
            vapour_pressure_air_pa=state.vapour_pressure_pa,
            leaf_area_index=lai,
            canopy_irradiance_w_m2=max(0.0, solar.canopy_global_w_m2 + inputs.lighting_power_w_m2),
            co2_ppm=max(0.0, state.co2_mg_m3 / 1.94),
            canopy_temperature_k=state.air_temperature_k,
        )
        lighting_heat_w_m2 = inputs.lighting_power_w_m2 * p.lighting_heat_fraction
        sensible_w = p.floor_area_m2 * (
            inputs.heating_power_w_m2
            + lighting_heat_w_m2
            + solar.air_global_w_m2
            - envelope_loss_w_m2
        ) - ventilation.heat_flow_w
        next_air_temperature_k = air.step_temperature(
            state.air_temperature_k,
            dt_s,
            sensible_heat_flow_w=sensible_w,
        )
        vapour_net_kg_s = (
            p.floor_area_m2
            * (inputs.vapour_source_kg_m2_s + crop_transpiration.e_kg_m2_s - inputs.vapour_sink_kg_m2_s)
            - ventilation.vapour_mass_flow_kg_s
        )
        next_vapour_pressure = max(0.0, state.vapour_pressure_pa + dt_s * vapour_net_kg_s * p.vapour_capacity_pa_s_kg / p.floor_area_m2)
        co2_ventilation_exchange = ventilation.total_air_exchange_rate_m3_m2_s * p.co2_ventilation_exchange_multiplier
        co2_vent_mg_m2_s = co2_ventilation2_flow(
            f_vent=co2_ventilation_exchange,
            concentration_a_mg_m3=state.co2_mg_m3,
            concentration_b_mg_m3=inputs.outside_co2_mg_m3,
        )
        co2_net_mg_m2_s = inputs.co2_injection_mg_m2_s - co2_vent_mg_m2_s - crop_rates.co2_exchange_mg_m2_s
        next_co2 = max(0.0, state.co2_mg_m3 + dt_s * co2_net_mg_m2_s / p.co2_capacity_m)

        fluxes = GreenhouseUnitFluxes(
            solar_air_w_m2=solar.air_global_w_m2,
            solar_canopy_w_m2=solar.canopy_global_w_m2,
            solar_floor_w_m2=solar.floor_global_w_m2,
            heating_w_m2=inputs.heating_power_w_m2,
            lighting_heat_w_m2=lighting_heat_w_m2,
            ventilation_exchange_m3_m2_s=ventilation.total_air_exchange_rate_m3_m2_s,
            ventilation_natural_exchange_m3_m2_s=ventilation.natural_air_exchange_rate_m3_m2_s,
            ventilation_leakage_exchange_m3_m2_s=ventilation.leakage_exchange_rate_m3_m2_s,
            ventilation_flow_reduction_factor=ventilation.flow_reduction_factor,
            ventilation_heat_w_m2=ventilation.heat_flow_w / p.floor_area_m2,
            envelope_loss_w_m2=envelope_loss_w_m2,
            envelope_boundary_losses=envelope_boundary_losses,
            vapour_source_kg_m2_s=inputs.vapour_source_kg_m2_s,
            crop_transpiration_kg_m2_s=crop_transpiration.e_kg_m2_s,
            crop_transpiration_w_m2=crop_transpiration.e_w_m2,
            vapour_sink_kg_m2_s=inputs.vapour_sink_kg_m2_s,
            vapour_ventilation_kg_s=ventilation.vapour_mass_flow_kg_s,
            co2_injection_mg_m2_s=inputs.co2_injection_mg_m2_s,
            co2_ventilation_exchange_m3_m2_s=co2_ventilation_exchange,
            co2_ventilation_mg_m2_s=co2_vent_mg_m2_s,
            crop_co2_exchange_mg_m2_s=crop_rates.co2_exchange_mg_m2_s,
        )
        next_state = GreenhouseUnitState(
            air_temperature_k=next_air_temperature_k,
            vapour_pressure_pa=next_vapour_pressure,
            co2_mg_m3=next_co2,
            crop=crop_next,
        )
        return GreenhouseUnitStep(
            state=next_state,
            fluxes=fluxes,
            air=AirState(temperature_k=next_air_temperature_k, vapour_pressure_pa=next_vapour_pressure),
        )
