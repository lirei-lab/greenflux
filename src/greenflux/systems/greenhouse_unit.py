"""Composable greenhouse unit model.

This module is the Python-side assembly point for the physical helpers ported
from the Modelica library. It is intentionally explicit: every flux returned by
``GreenhouseUnit.step`` is visible, so future equation-level parity work can
replace individual terms without changing the public shape of the model.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from greenflux.components.air import AirState, GreenhouseAir, GreenhouseAirParameters
from greenflux.constants import co2_mg_m3_to_ppm, kelvin_to_celsius
from greenflux.equipment.co2 import CO2LocalMixing
from greenflux.equipment.humidity import CondensationSurface, Dehumidifier, FoggingSystem
from greenflux.equipment.ventilation import RoofVent
from greenflux.equipment.envelope import EnvelopeAssembly, EnvelopeBoundaryHeatLoss
from greenflux.crop.model import StagedTomatoCropModel
from greenflux.crop.state import TomatoStagedCropState
from greenflux.flows.heat_and_vapour import ventilation_heat_and_vapour
from greenflux.flows.mass_transfer import co2_ventilation2_flow
from greenflux.flows.canopy_transpiration import canopy_transpiration
from greenflux.equations.fluid_heat_transfer import linear_exchange
from greenflux.equations.psychrometrics import saturated_vapour_pressure, water_vapour_pressure
from greenflux.components.solar import SolarModel, SolarModelParameters


@dataclass(frozen=True)
class CanopyEnergyBalance:
    """Quasi-steady canopy node coupling the air sensible and vapour balances."""

    canopy_temperature_k: float
    transpiration: object
    canopy_air_heat_w_m2: float


def solve_canopy_equilibrium(
    *,
    floor_area_m2: float,
    air_temperature_k: float,
    vapour_pressure_air_pa: float,
    leaf_area_index: float,
    canopy_radiation_w_m2: float,
    canopy_irradiance_w_m2: float,
    co2_ppm: float,
    water_stress: float,
    heat_exchange_w_m2_k: float,
) -> CanopyEnergyBalance:
    """Solve the canopy temperature where absorbed radiation balances the
    sensible exchange with the air plus the latent heat of transpiration.

    The canopy leaf time constant (~minutes) is short relative to typical
    simulation steps, so the canopy is treated as quasi-steady: a separate
    canopy temperature is found algebraically each step rather than integrated as
    a stiff state. The returned ``canopy_air_heat_w_m2`` is the sensible heat the
    canopy delivers to the air (``+`` warms the air), equal at equilibrium to
    ``canopy_radiation_w_m2 - transpiration_latent``.
    """

    def _transpiration(canopy_temperature_k: float):
        return canopy_transpiration(
            floor_area_m2=floor_area_m2,
            vapour_pressure_canopy_pa=saturated_vapour_pressure(kelvin_to_celsius(canopy_temperature_k)),
            vapour_pressure_air_pa=vapour_pressure_air_pa,
            leaf_area_index=leaf_area_index,
            canopy_irradiance_w_m2=canopy_irradiance_w_m2,
            co2_ppm=co2_ppm,
            canopy_temperature_k=canopy_temperature_k,
            water_stress=water_stress,
        )

    if leaf_area_index <= 0.0 or heat_exchange_w_m2_k <= 0.0:
        return CanopyEnergyBalance(
            canopy_temperature_k=air_temperature_k,
            transpiration=_transpiration(air_temperature_k),
            canopy_air_heat_w_m2=0.0,
        )

    def _residual(canopy_temperature_k: float) -> float:
        transpiration = _transpiration(canopy_temperature_k)
        return (
            canopy_radiation_w_m2
            - heat_exchange_w_m2_k * (canopy_temperature_k - air_temperature_k)
            - transpiration.e_w_m2
        )

    # The residual decreases monotonically in canopy temperature, so bisect a
    # bracket wide enough to cover strong radiative heating or evaporative
    # cooling relative to the air.
    low = air_temperature_k - 20.0
    high = air_temperature_k + 40.0
    for _ in range(60):
        if high - low < 1.0e-3:
            break
        mid = 0.5 * (low + high)
        if _residual(mid) > 0.0:
            low = mid
        else:
            high = mid
    canopy_temperature_k = 0.5 * (low + high)
    return CanopyEnergyBalance(
        canopy_temperature_k=canopy_temperature_k,
        transpiration=_transpiration(canopy_temperature_k),
        canopy_air_heat_w_m2=heat_exchange_w_m2_k * (canopy_temperature_k - air_temperature_k),
    )


# Reference air temperature for the vapour capacitance. dVP/dt = (R_v*T/h)*net_kg_m2_s is
# weakly temperature dependent; the coefficient is frozen at this reference so it stays a
# calibratable parameter rather than a state-dependent term.
VAPOUR_CAPACITY_REFERENCE_TEMPERATURE_K = 293.15


@dataclass(frozen=True, kw_only=True)
class GreenhouseUnitParameters:
    floor_area_m2: float = 1.4e4
    height_m: float = 4.0
    window_length_m: float = 1.0
    window_width_m: float = 1.0
    roof_vent: RoofVent = field(default_factory=RoofVent)
    forced_ventilation_flow_m3_s: float = 0.0
    envelope_u_w_m2_k: float = 5.5
    # Fraction of the scalar-U envelope loss removed at full thermal-screen
    # closure: U_eff = envelope_u * (1 - factor * screen_closure). Credits the
    # energy screen's insulation, which the lumped scalar loss otherwise ignores.
    # 0.0 (default) reproduces the screen-independent loss byte-for-byte. Range
    # [0, 1]; only affects the scalar-U branch (the GreenLight replay), never the
    # detailed envelope_assembly branch.
    envelope_screen_insulation_factor: float = 0.0
    envelope_assembly: EnvelopeAssembly | None = None
    lighting_heat_fraction: float = 0.58
    transpiration_sensible_fraction: float = 0.0
    canopy_node_enabled: bool = False
    canopy_air_heat_exchange_w_m2_k_per_lai: float = 5.0
    thermal_mass_node_enabled: bool = False
    thermal_mass_heat_capacity_j_m2_k: float = 1.0e5
    thermal_mass_air_heat_exchange_w_m2_k: float = 3.0
    thermal_mass_solar_absorption_fraction: float = 0.5
    moisture_buffer_node_enabled: bool = False
    moisture_buffer_capacity_kg_m2_pa: float = 5.0e-5
    moisture_buffer_air_exchange_kg_m2_s_pa: float = 2.0e-8
    # Saturation-relaxation time constant (s) for the IVP smooth condensation
    # sink (Plan 03). Calibratable physics, not a solver knob — Phase 5 Optuna can
    # tune it and it can differ HPS vs LED. The explicit path keeps its hard min().
    tau_sat_s: float = 60.0
    lighting_par_umol_j: float = 2.3
    # The air node stores heat over `height_m`, CO2 over `co2_capacity_m` and vapour with
    # `vapour_capacity_pa_s_kg`. All three describe the SAME air volume, so a project must
    # derive the latter two from its geometry (see GreenhouseProject.to_greenhouse_unit_parameters);
    # left at these defaults they imply 4.0 m and 1.35 m against a 6.2 m house.
    co2_capacity_m: float = 4.0
    co2_ventilation_exchange_multiplier: float = 1.0
    co2_local_mixing: CO2LocalMixing = field(default_factory=CO2LocalMixing)
    cover_condensation: CondensationSurface = field(default_factory=CondensationSurface)
    screen_condensation: CondensationSurface = field(default_factory=CondensationSurface)
    floor_condensation: CondensationSurface = field(default_factory=CondensationSurface)
    dehumidifier: Dehumidifier | None = None
    fogging_system: FoggingSystem | None = None
    vapour_capacity_pa_s_kg: float = 1.0e5
    solar: SolarModelParameters = field(default_factory=SolarModelParameters)

    def __post_init__(self) -> None:
        if not 0.0 <= self.envelope_screen_insulation_factor <= 1.0:
            raise ValueError("envelope_screen_insulation_factor must be in [0, 1]")


@dataclass(frozen=True)
class GreenhouseUnitState:
    air_temperature_k: float
    vapour_pressure_pa: float
    co2_mg_m3: float
    crop: TomatoStagedCropState
    local_co2_mg_m3: float | None = None
    cover_temperature_k: float | None = None
    screen_temperature_k: float | None = None
    floor_temperature_k: float | None = None
    thermal_mass_temperature_k: float | None = None
    moisture_buffer_vapour_pressure_pa: float | None = None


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
    local_co2_injection_fraction: float = 1.0
    co2_sensor_global_weight: float | None = None
    crop_water_stress: float = 1.0
    vapour_source_kg_m2_s: float = 0.0
    vapour_sink_kg_m2_s: float = 0.0
    cover_condensation_exposure_fraction: float = 1.0
    screen_condensation_exposure_fraction: float | None = None
    floor_condensation_exposure_fraction: float = 1.0
    dehumidifier_control: float = 0.0
    fogging_control: float = 0.0
    forced_ventilation_control: float = 0.0


@dataclass(frozen=True)
class GreenhouseUnitFluxes:
    solar_air_w_m2: float
    solar_canopy_w_m2: float
    solar_floor_w_m2: float
    heating_w_m2: float
    lighting_electric_power_w_m2: float
    lighting_heat_w_m2: float
    ventilation_exchange_m3_m2_s: float
    ventilation_natural_exchange_m3_m2_s: float
    ventilation_leakage_exchange_m3_m2_s: float
    ventilation_flow_reduction_factor: float
    ventilation_heat_w_m2: float
    envelope_loss_w_m2: float
    air_temperature_tendency_k_s: float
    vapour_source_kg_m2_s: float
    crop_transpiration_kg_m2_s: float
    crop_transpiration_w_m2: float
    vapour_sink_kg_m2_s: float
    total_vapour_sink_kg_m2_s: float
    vapour_pressure_tendency_pa_s: float
    vapour_pressure_clipping_pa: float
    dehumidifier_vapour_removed_kg_m2_s: float
    dehumidifier_sensible_heat_w_m2: float
    dehumidifier_latent_power_w_m2: float
    dehumidifier_electric_power_w_m2: float
    fogging_vapour_added_kg_m2_s: float
    fogging_latent_power_w_m2: float
    fogging_electric_power_w_m2: float
    cover_condensation_kg_m2_s: float
    cover_temperature_k: float
    cover_surface_vapour_pressure_pa: float
    cover_condensation_heat_exchange_w_m2_k: float
    screen_condensation_kg_m2_s: float
    screen_temperature_k: float
    screen_surface_vapour_pressure_pa: float
    screen_condensation_heat_exchange_w_m2_k: float
    floor_condensation_kg_m2_s: float
    floor_temperature_k: float
    floor_surface_vapour_pressure_pa: float
    floor_condensation_heat_exchange_w_m2_k: float
    vapour_ventilation_kg_s: float
    co2_injection_mg_m2_s: float
    co2_ventilation_exchange_m3_m2_s: float
    co2_ventilation_mg_m2_s: float
    crop_co2_exchange_mg_m2_s: float
    co2_tendency_mg_m3_s: float
    co2_clipping_mg_m3: float
    local_co2_mg_m3: float
    sensor_co2_mg_m3: float
    local_co2_injection_gain_mg_m3_s: float
    local_co2_exchange_mg_m3_s: float
    envelope_boundary_losses: tuple[EnvelopeBoundaryHeatLoss, ...] = field(default_factory=tuple)
    canopy_temperature_k: float = 0.0
    canopy_air_heat_w_m2: float = 0.0
    thermal_mass_temperature_k: float = 0.0
    thermal_mass_air_heat_w_m2: float = 0.0
    moisture_buffer_air_flux_kg_m2_s: float = 0.0
    vapour_pressure_supersaturation_clipping_pa: float = 0.0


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
        if not 0.0 <= inputs.crop_water_stress <= 1.0:
            raise ValueError("crop_water_stress must be in [0, 1]")
        p = self.parameters
        air = GreenhouseAir(self.air_parameters())
        outside_vp = water_vapour_pressure(
            kelvin_to_celsius(inputs.outside_temperature_k),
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
            co2_umol_mol=co2_mg_m3_to_ppm(state.co2_mg_m3),
            temperature_c=kelvin_to_celsius(state.air_temperature_k),
            time_s=time_s,
            water_stress=inputs.crop_water_stress,
        )
        ventilation = ventilation_heat_and_vapour(
            floor_area_m2=p.floor_area_m2,
            forced_ventilation=True,
            forced_flow_m3_s=p.forced_ventilation_flow_m3_s,
            forced_control=inputs.forced_ventilation_control,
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
        # Credit the thermal screen's insulation in the lumped scalar-U loss
        # (factor 0 → unchanged; the detailed envelope_assembly branch is untouched).
        screen_insulated_u_w_m2_k = p.envelope_u_w_m2_k * (
            1.0 - p.envelope_screen_insulation_factor * inputs.screen_closure
        )
        envelope_loss_w_m2 = (
            sum(loss.heat_loss_w_m2 for loss in envelope_boundary_losses)
            if envelope_boundary_losses
            else screen_insulated_u_w_m2_k * (state.air_temperature_k - inputs.outside_temperature_k)
        )
        canopy_irradiance_w_m2 = max(0.0, solar.canopy_global_w_m2 + inputs.lighting_power_w_m2)
        if p.canopy_node_enabled:
            canopy = solve_canopy_equilibrium(
                floor_area_m2=p.floor_area_m2,
                air_temperature_k=state.air_temperature_k,
                vapour_pressure_air_pa=state.vapour_pressure_pa,
                leaf_area_index=lai,
                canopy_radiation_w_m2=max(0.0, solar.canopy_global_w_m2),
                canopy_irradiance_w_m2=canopy_irradiance_w_m2,
                co2_ppm=max(0.0, co2_mg_m3_to_ppm(state.co2_mg_m3)),
                water_stress=inputs.crop_water_stress,
                heat_exchange_w_m2_k=p.canopy_air_heat_exchange_w_m2_k_per_lai * lai,
            )
            crop_transpiration = canopy.transpiration
            canopy_temperature_k = canopy.canopy_temperature_k
            canopy_air_term_w_m2 = canopy.canopy_air_heat_w_m2
        else:
            crop_transpiration = canopy_transpiration(
                floor_area_m2=p.floor_area_m2,
                vapour_pressure_canopy_pa=saturated_vapour_pressure(kelvin_to_celsius(state.air_temperature_k)),
                vapour_pressure_air_pa=state.vapour_pressure_pa,
                leaf_area_index=lai,
                canopy_irradiance_w_m2=canopy_irradiance_w_m2,
                co2_ppm=max(0.0, co2_mg_m3_to_ppm(state.co2_mg_m3)),
                canopy_temperature_k=state.air_temperature_k,
                water_stress=inputs.crop_water_stress,
            )
            canopy_temperature_k = state.air_temperature_k
            canopy_air_term_w_m2 = -p.transpiration_sensible_fraction * crop_transpiration.e_w_m2
        if p.thermal_mass_node_enabled:
            thermal_mass_temperature_k = (
                state.thermal_mass_temperature_k
                if state.thermal_mass_temperature_k is not None
                else state.air_temperature_k
            )
            thermal_mass_air_heat_w_m2 = linear_exchange(coefficient=p.thermal_mass_air_heat_exchange_w_m2_k, driver=thermal_mass_temperature_k, local=state.air_temperature_k)
            thermal_mass_net_w_m2 = (
                -thermal_mass_air_heat_w_m2
                + p.thermal_mass_solar_absorption_fraction * solar.floor_global_w_m2
            )
            next_thermal_mass_temperature_k = (
                thermal_mass_temperature_k + dt_s * thermal_mass_net_w_m2 / p.thermal_mass_heat_capacity_j_m2_k
            )
        else:
            thermal_mass_temperature_k = state.air_temperature_k
            thermal_mass_air_heat_w_m2 = 0.0
            next_thermal_mass_temperature_k = None
        lighting_heat_w_m2 = inputs.lighting_power_w_m2 * p.lighting_heat_fraction
        dehumidifier = (
            p.dehumidifier.output(control=inputs.dehumidifier_control)
            if p.dehumidifier is not None
            else None
        )
        fogging = p.fogging_system.output(inputs.fogging_control) if p.fogging_system is not None else None
        sensible_w = p.floor_area_m2 * (
            inputs.heating_power_w_m2
            + lighting_heat_w_m2
            + (dehumidifier.sensible_heat_w_m2 if dehumidifier is not None else 0.0)
            + (fogging.latent_power_w_m2 if fogging is not None else 0.0)
            + solar.air_global_w_m2
            - envelope_loss_w_m2
            + canopy_air_term_w_m2
            + thermal_mass_air_heat_w_m2
        ) - ventilation.heat_flow_w
        air_temperature_tendency_k_s = air.temperature_derivative(
            sensible_heat_flow_w=sensible_w,
        )
        next_air_temperature_k = state.air_temperature_k + dt_s * air_temperature_tendency_k_s
        cover_condensation = p.cover_condensation.step(
            surface_temperature_k=state.cover_temperature_k,
            air_temperature_k=state.air_temperature_k,
            outside_temperature_k=inputs.outside_temperature_k,
            vapour_pressure_air_pa=state.vapour_pressure_pa,
            wind_speed_m_s=inputs.wind_speed_m_s,
            floor_area_m2=p.floor_area_m2,
            dt_s=dt_s,
            exposure_fraction=inputs.cover_condensation_exposure_fraction,
        )
        screen_condensation_exposure = (
            inputs.screen_condensation_exposure_fraction
            if inputs.screen_condensation_exposure_fraction is not None
            else inputs.screen_closure
        )
        screen_condensation = p.screen_condensation.step(
            surface_temperature_k=state.screen_temperature_k,
            air_temperature_k=state.air_temperature_k,
            outside_temperature_k=inputs.outside_temperature_k,
            vapour_pressure_air_pa=state.vapour_pressure_pa,
            wind_speed_m_s=inputs.wind_speed_m_s,
            floor_area_m2=p.floor_area_m2,
            dt_s=dt_s,
            exposure_fraction=screen_condensation_exposure,
        )
        floor_condensation = p.floor_condensation.step(
            surface_temperature_k=state.floor_temperature_k,
            air_temperature_k=state.air_temperature_k,
            outside_temperature_k=inputs.outside_temperature_k,
            vapour_pressure_air_pa=state.vapour_pressure_pa,
            wind_speed_m_s=inputs.wind_speed_m_s,
            floor_area_m2=p.floor_area_m2,
            dt_s=dt_s,
            exposure_fraction=inputs.floor_condensation_exposure_fraction,
        )
        dehumidifier_removed = dehumidifier.vapour_removed_kg_m2_s if dehumidifier is not None else 0.0
        fogging_added = fogging.vapour_added_kg_m2_s if fogging is not None else 0.0
        total_vapour_sink_kg_m2_s = (
            inputs.vapour_sink_kg_m2_s
            + dehumidifier_removed
            + cover_condensation.vapour_removed_kg_m2_s
            + screen_condensation.vapour_removed_kg_m2_s
            + floor_condensation.vapour_removed_kg_m2_s
        )
        if p.moisture_buffer_node_enabled:
            moisture_buffer_vapour_pressure_pa = (
                state.moisture_buffer_vapour_pressure_pa
                if state.moisture_buffer_vapour_pressure_pa is not None
                else state.vapour_pressure_pa
            )
            # Vapour flux from the buffer to the air: positive humidifies the air.
            moisture_buffer_air_flux_kg_m2_s = linear_exchange(coefficient=p.moisture_buffer_air_exchange_kg_m2_s_pa, driver=moisture_buffer_vapour_pressure_pa, local=state.vapour_pressure_pa)
            next_moisture_buffer_vapour_pressure_pa = (
                moisture_buffer_vapour_pressure_pa
                - dt_s * moisture_buffer_air_flux_kg_m2_s / p.moisture_buffer_capacity_kg_m2_pa
            )
        else:
            moisture_buffer_vapour_pressure_pa = state.vapour_pressure_pa
            moisture_buffer_air_flux_kg_m2_s = 0.0
            next_moisture_buffer_vapour_pressure_pa = None
        vapour_net_kg_s = (
            p.floor_area_m2
            * (
                inputs.vapour_source_kg_m2_s
                + fogging_added
                + crop_transpiration.e_kg_m2_s
                - total_vapour_sink_kg_m2_s
                + moisture_buffer_air_flux_kg_m2_s
            )
            - ventilation.vapour_mass_flow_kg_s
        )
        vapour_pressure_tendency_pa_s = vapour_net_kg_s * p.vapour_capacity_pa_s_kg / p.floor_area_m2
        unclipped_next_vapour_pressure = state.vapour_pressure_pa + dt_s * vapour_pressure_tendency_pa_s
        floored_next_vapour_pressure = max(0.0, unclipped_next_vapour_pressure)
        # Bulk air cannot stay supersaturated: any excess above saturation at the
        # post-step air temperature condenses out. This caps relative humidity at
        # 100% and removes the stiff explicit-Euler oscillation that otherwise lets
        # the vapour state ring between 0 and >300% RH across the saturation line.
        saturation_vapour_pressure_pa = saturated_vapour_pressure(kelvin_to_celsius(next_air_temperature_k))
        next_vapour_pressure = min(floored_next_vapour_pressure, saturation_vapour_pressure_pa)
        vapour_pressure_clipping_pa = max(0.0, -unclipped_next_vapour_pressure)
        vapour_pressure_supersaturation_clipping_pa = max(
            0.0, floored_next_vapour_pressure - saturation_vapour_pressure_pa
        )
        co2_ventilation_exchange = ventilation.total_air_exchange_rate_m3_m2_s * p.co2_ventilation_exchange_multiplier
        co2_vent_mg_m2_s = co2_ventilation2_flow(
            f_vent=co2_ventilation_exchange,
            concentration_a_mg_m3=state.co2_mg_m3,
            concentration_b_mg_m3=inputs.outside_co2_mg_m3,
        )
        co2_net_mg_m2_s = inputs.co2_injection_mg_m2_s - co2_vent_mg_m2_s - crop_rates.co2_exchange_mg_m2_s
        co2_tendency_mg_m3_s = co2_net_mg_m2_s / p.co2_capacity_m
        unclipped_next_co2 = state.co2_mg_m3 + dt_s * co2_tendency_mg_m3_s
        next_co2 = max(0.0, unclipped_next_co2)
        co2_clipping_mg_m3 = max(0.0, -unclipped_next_co2)
        local_mixing = (
            p.co2_local_mixing
            if inputs.co2_sensor_global_weight is None
            else CO2LocalMixing(
                local_volume_fraction=p.co2_local_mixing.local_volume_fraction,
                exchange_rate_s=p.co2_local_mixing.exchange_rate_s,
                injection_capture_fraction=p.co2_local_mixing.injection_capture_fraction,
                sensor_global_weight=inputs.co2_sensor_global_weight,
            )
        )
        local_co2 = local_mixing.step(
            global_co2_mg_m3=next_co2,
            local_co2_mg_m3=state.local_co2_mg_m3,
            co2_injection_mg_m2_s=inputs.co2_injection_mg_m2_s * inputs.local_co2_injection_fraction,
            co2_capacity_m=p.co2_capacity_m,
            dt_s=dt_s,
        )

        fluxes = GreenhouseUnitFluxes(
            solar_air_w_m2=solar.air_global_w_m2,
            solar_canopy_w_m2=solar.canopy_global_w_m2,
            solar_floor_w_m2=solar.floor_global_w_m2,
            heating_w_m2=inputs.heating_power_w_m2,
            lighting_electric_power_w_m2=inputs.lighting_power_w_m2,
            lighting_heat_w_m2=lighting_heat_w_m2,
            ventilation_exchange_m3_m2_s=ventilation.total_air_exchange_rate_m3_m2_s,
            ventilation_natural_exchange_m3_m2_s=ventilation.natural_air_exchange_rate_m3_m2_s,
            ventilation_leakage_exchange_m3_m2_s=ventilation.leakage_exchange_rate_m3_m2_s,
            ventilation_flow_reduction_factor=ventilation.flow_reduction_factor,
            ventilation_heat_w_m2=ventilation.heat_flow_w / p.floor_area_m2,
            envelope_loss_w_m2=envelope_loss_w_m2,
            air_temperature_tendency_k_s=air_temperature_tendency_k_s,
            envelope_boundary_losses=envelope_boundary_losses,
            vapour_source_kg_m2_s=inputs.vapour_source_kg_m2_s,
            crop_transpiration_kg_m2_s=crop_transpiration.e_kg_m2_s,
            crop_transpiration_w_m2=crop_transpiration.e_w_m2,
            vapour_sink_kg_m2_s=inputs.vapour_sink_kg_m2_s,
            total_vapour_sink_kg_m2_s=total_vapour_sink_kg_m2_s,
            vapour_pressure_tendency_pa_s=vapour_pressure_tendency_pa_s,
            vapour_pressure_clipping_pa=vapour_pressure_clipping_pa,
            vapour_pressure_supersaturation_clipping_pa=vapour_pressure_supersaturation_clipping_pa,
            dehumidifier_vapour_removed_kg_m2_s=dehumidifier_removed,
            dehumidifier_sensible_heat_w_m2=dehumidifier.sensible_heat_w_m2 if dehumidifier is not None else 0.0,
            dehumidifier_latent_power_w_m2=dehumidifier.latent_power_w_m2 if dehumidifier is not None else 0.0,
            dehumidifier_electric_power_w_m2=dehumidifier.electric_power_w_m2 if dehumidifier is not None else 0.0,
            fogging_vapour_added_kg_m2_s=fogging_added,
            fogging_latent_power_w_m2=fogging.latent_power_w_m2 if fogging is not None else 0.0,
            fogging_electric_power_w_m2=fogging.electric_power_w_m2 if fogging is not None else 0.0,
            cover_condensation_kg_m2_s=cover_condensation.vapour_removed_kg_m2_s,
            cover_temperature_k=cover_condensation.surface_temperature_k,
            cover_surface_vapour_pressure_pa=cover_condensation.surface_vapour_pressure_pa,
            cover_condensation_heat_exchange_w_m2_k=cover_condensation.heat_exchange_coefficient_w_m2_k,
            screen_condensation_kg_m2_s=screen_condensation.vapour_removed_kg_m2_s,
            screen_temperature_k=screen_condensation.surface_temperature_k,
            screen_surface_vapour_pressure_pa=screen_condensation.surface_vapour_pressure_pa,
            screen_condensation_heat_exchange_w_m2_k=screen_condensation.heat_exchange_coefficient_w_m2_k,
            floor_condensation_kg_m2_s=floor_condensation.vapour_removed_kg_m2_s,
            floor_temperature_k=floor_condensation.surface_temperature_k,
            floor_surface_vapour_pressure_pa=floor_condensation.surface_vapour_pressure_pa,
            floor_condensation_heat_exchange_w_m2_k=floor_condensation.heat_exchange_coefficient_w_m2_k,
            vapour_ventilation_kg_s=ventilation.vapour_mass_flow_kg_s,
            co2_injection_mg_m2_s=inputs.co2_injection_mg_m2_s,
            co2_ventilation_exchange_m3_m2_s=co2_ventilation_exchange,
            co2_ventilation_mg_m2_s=co2_vent_mg_m2_s,
            crop_co2_exchange_mg_m2_s=crop_rates.co2_exchange_mg_m2_s,
            co2_tendency_mg_m3_s=co2_tendency_mg_m3_s,
            co2_clipping_mg_m3=co2_clipping_mg_m3,
            local_co2_mg_m3=local_co2.local_co2_mg_m3,
            sensor_co2_mg_m3=local_co2.sensor_co2_mg_m3,
            local_co2_injection_gain_mg_m3_s=local_co2.local_injection_gain_mg_m3_s,
            local_co2_exchange_mg_m3_s=local_co2.exchange_mg_m3_s,
            canopy_temperature_k=canopy_temperature_k,
            # Report the term the balance actually adds. With the canopy node off this is
            # -transpiration_sensible_fraction * transpiration latent, which line 411's
            # sensible balance adds unconditionally -- reporting 0.0 there made a routed
            # term invisible to every diagnostic.
            canopy_air_heat_w_m2=canopy_air_term_w_m2,
            thermal_mass_temperature_k=thermal_mass_temperature_k,
            thermal_mass_air_heat_w_m2=thermal_mass_air_heat_w_m2,
            moisture_buffer_air_flux_kg_m2_s=moisture_buffer_air_flux_kg_m2_s,
        )
        next_state = GreenhouseUnitState(
            air_temperature_k=next_air_temperature_k,
            vapour_pressure_pa=next_vapour_pressure,
            co2_mg_m3=next_co2,
            crop=crop_next,
            local_co2_mg_m3=local_co2.local_co2_mg_m3,
            cover_temperature_k=cover_condensation.surface_temperature_k,
            screen_temperature_k=screen_condensation.surface_temperature_k,
            floor_temperature_k=floor_condensation.surface_temperature_k,
            thermal_mass_temperature_k=next_thermal_mass_temperature_k,
            moisture_buffer_vapour_pressure_pa=next_moisture_buffer_vapour_pressure_pa,
        )
        return GreenhouseUnitStep(
            state=next_state,
            fluxes=fluxes,
            air=AirState(temperature_k=next_air_temperature_k, vapour_pressure_pa=next_vapour_pressure),
        )
