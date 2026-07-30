"""Traceable Python scenario for ``Greenhouses.Examples.Greenhouse_1``.

This module keeps the same headline variables and component inventory as the
Modelica example while using the aggregate Python equations that are available
today. The intent is an executable bridge: every major Modelica subsystem has a
named Python-side signal, and the resulting time series can be compared against
future OpenModelica golden traces.

``air.T`` is a genuine integrated state. The sensible-heat assembly mirrors
``systems/greenhouse_unit.py`` (the project's validated simulator): every term
is summed into a signed ``sensible_heat_flow_w`` and handed to
:meth:`GreenhouseAir.temperature_derivative`. Heating is what the ``PID_Mdot``
controller *delivers* through the pipe circuits, capacity-limited, so the air
temperature is free to droop below the setpoint in cold weather and to run
above it whenever solar gain outruns the vents.
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field
from pathlib import Path

from greenflux.components.air import AirState, GreenhouseAir, GreenhouseAirParameters
from greenflux.constants import (
    CO2_PPM_TO_MG_M3,
    JOULES_PER_KWH,
    SECONDS_PER_HOUR,
    celsius_to_kelvin,
    kelvin_to_celsius,
)
from greenflux.crop.model import StagedTomatoCropModel
from greenflux.equations.psychrometrics import water_vapour_pressure
from greenflux.graph import Component, EquationGraph, PortConnection, Residual, Variable
from greenflux.graph_builders import TwoPortFlowSpec, assemble_two_port_flow
from greenflux.systems.examples import (
    ExamplePaths,
    _screen_closure,
    _validate_weather_row,
    load_example_tables,
)
from greenflux.validation import (
    ValidationIssue,
    validate_air_parameters,
    validate_air_state,
)


def envelope_heat_loss_w_m2(
    *,
    cover_u_w_m2_k: float,
    screen_closure: float,
    screen_heat_loss_reduction: float,
    air_temperature_k: float,
    outside_temperature_k: float,
) -> float:
    """Sensible exchange through the cover, per m2 of floor.

    Sign convention: positive leaves the greenhouse air (a loss), negative
    enters it. The term is deliberately *not* floored at zero. A
    ``max(0.0, T_in - T_out)`` guard makes the greenhouse adiabatic to a warm
    outside, which silently removes a real heating term on every day that is
    warmer than the indoor setpoint.
    """

    insulated_u_w_m2_k = cover_u_w_m2_k * (1.0 - screen_closure * screen_heat_loss_reduction)
    return insulated_u_w_m2_k * (air_temperature_k - outside_temperature_k)


def ventilation_air_exchange_per_hour(
    *,
    vent_opening: float,
    leakage_air_exchange_per_hour: float,
    vent_air_exchange_per_hour: float,
) -> float:
    """Air changes per hour: envelope leakage plus the vent-driven contribution."""

    return leakage_air_exchange_per_hour + vent_opening * (
        vent_air_exchange_per_hour - leakage_air_exchange_per_hour
    )


def ventilation_heat_loss_w_m2(
    *,
    air_exchange_per_hour: float,
    height_m: float,
    density_kg_m3: float,
    specific_heat_j_kg_k: float,
    air_temperature_k: float,
    outside_temperature_k: float,
) -> float:
    """Sensible heat carried out by air exchange, per m2 of floor.

    Sign convention: positive leaves the greenhouse air (a loss), negative
    enters it when the outside air is warmer than the inside air.
    """

    volumetric_flow_m3_m2_s = air_exchange_per_hour * height_m / SECONDS_PER_HOUR
    return (
        density_kg_m3
        * specific_heat_j_kg_k
        * volumetric_flow_m3_m2_s
        * (air_temperature_k - outside_temperature_k)
    )


def vent_opening(
    *,
    air_temperature_k: float,
    setpoint_temperature_k: float,
    outside_relative_humidity_percent: float,
    vent_temperature_gain: float,
    vent_rh_gain: float,
    vent_rh_threshold_percent: float,
) -> float:
    """``U_vents`` controller output in ``[0, 1]`` (Uvents_RH_T_Mdot)."""

    return min(
        1.0,
        max(
            0.0,
            vent_temperature_gain * max(0.0, air_temperature_k - setpoint_temperature_k)
            + vent_rh_gain * max(0.0, outside_relative_humidity_percent - vent_rh_threshold_percent),
        ),
    )


def heating_mass_flow_kg_s(
    *,
    air_temperature_k: float,
    setpoint_temperature_k: float,
    pid_mdot_gain_kg_s_k: float,
    pid_mdot_max_kg_s: float,
) -> float:
    """``PID_Mdot`` controller output: pipe-water mass flow, saturated at the pump limit."""

    return min(
        pid_mdot_max_kg_s,
        max(0.0, pid_mdot_gain_kg_s_k * max(0.0, setpoint_temperature_k - air_temperature_k)),
    )


@dataclass(frozen=True)
class ModelicaComponentSpec:
    name: str
    modelica_type: str
    role: str


@dataclass(frozen=True)
class Greenhouse1EmpiricalCoefficients:
    vent_temperature_gain: float = 0.12
    vent_rh_gain: float = 0.012
    vent_rh_threshold_percent: float = 80.0
    # Re-tuned when air.T became a real state: the old 0.7 kg/s/K drove nothing
    # (PID_Mdot was recorded but unused), so it had never been sized against a
    # closed loop. 35 kg/s/K maps, through the pipe capacity below, to a
    # proportional gain of ~60 W/m2/K -- roughly a 2 K droop at design load.
    pid_mdot_gain_kg_s_k: float = 35.0
    pid_mdot_max_kg_s: float = 86.75
    leakage_air_exchange_per_hour: float = 0.75
    vent_air_exchange_per_hour: float = 40.0
    rh_min_percent: float = 45.0
    rh_max_percent: float = 85.0
    rh_screen_gain_percent: float = 8.0
    rh_vent_reduction_percent: float = 12.0
    top_screen_temperature_drop_k: float = 0.5
    top_vent_temperature_drop_k: float = 0.25
    top_vp_air_weight: float = 0.65
    cover_air_temperature_weight: float = 0.35
    screen_temperature_drop_k: float = 0.8
    floor_solar_temperature_gain_k_m2_w: float = 0.03
    floor_screen_temperature_drop_k: float = 0.2
    canopy_solar_temperature_gain_k_m2_w: float = 0.015
    canopy_vent_temperature_drop_k: float = 0.1
    solar_par_umol_per_w: float = 2.3
    lighting_par_umol_per_w: float = 1.8
    canopy_extinction_coefficient: float = 0.7
    co2_control_gain_mg_m2_s_ppm: float = 0.03
    co2_vent_loss_s_per_opening: float = 2.0e-4
    co2_ppm_to_mg_m3: float = CO2_PPM_TO_MG_M3
    co2_mixing_depth_m: float = 4.0
    co2_top_previous_weight: float = 0.75
    co2_top_outside_weight: float = 0.25
    q_cnv_can_air_solar_fraction: float = 0.22
    q_cnv_flr_air_solar_fraction: float = 0.18
    q_cnv_air_cov_envelope_fraction: float = 0.42
    q_cnv_air_scr_envelope_fraction: float = 0.22
    q_ven_air_out_cooling_fraction: float = 0.75
    q_ven_top_out_cooling_fraction: float = 0.25
    q_ven_air_top_screen_gain: float = 0.12
    q_rad_can_cov_solar_fraction: float = 0.16
    q_rad_flr_can_solar_fraction: float = 0.10
    q_rad_flr_cov_solar_fraction: float = 0.08
    cover_sky_emissivity: float = 0.84
    stefan_boltzmann_w_m2_k4: float = 5.67e-8
    soil_reference_temperature_k: float = 276.15
    soil_conduction_w_m2_k: float = 1.7
    mv_can_air_lai_solar_gain: float = 1.0e-7


@dataclass(frozen=True)
class Greenhouse1Parameters:
    surface_m2: float = 1.4e4
    base_height_m: float = 3.8
    screen_extra_height_m: float = 0.4
    cover_slope_rad: float = 0.43633231299858
    cover_u_w_m2_k: float = 5.5
    screen_heat_loss_reduction: float = 0.35
    screen_solar_reduction: float = 0.45
    solar_heat_gain_fraction: float = 0.55
    illumination_power_w_m2: float = 100.0
    illumination_heat_fraction: float = 0.58
    low_pipe_heat_share: float = 0.68
    upper_pipe_heat_share: float = 0.32
    outside_co2_ppm: float = 340.0
    co2_injection_capacity_mg_m2_s: float = 27.0
    #: Installed pipe heating capacity (both circuits) delivered to the air.
    heating_capacity_w_m2: float = 150.0
    #: Explicit-Euler sub-step for the air energy balance. The weather table is
    #: hourly, but the air node's time constant against an open vent is ~40 s,
    #: so a 3600 s explicit step is unconditionally unstable. Sub-stepping keeps
    #: the integration deterministic without changing the record cadence.
    max_integration_substep_s: float = 20.0
    empirical: Greenhouse1EmpiricalCoefficients = field(default_factory=Greenhouse1EmpiricalCoefficients)


@dataclass(frozen=True)
class Greenhouse1Record:
    time_s: float
    dt_s: float
    t_out_c: float
    rh_out_percent: float
    pressure_pa: float
    global_radiation_w_m2: float
    wind_speed_m_s: float
    sky_temperature_c: float
    lighting_on: float
    air_setpoint_c: float
    co2_setpoint_ppm: float
    vapour_pressure_out_pa: float
    screen_usable: float
    screen_closure: float
    h_air_m: float
    u_vents: float
    pid_mdot_kg_s: float
    air_temperature_k: float
    top_air_temperature_k: float
    cover_temperature_k: float
    canopy_temperature_k: float
    floor_temperature_k: float
    screen_temperature_k: float
    air_relative_humidity_percent: float
    air_vapour_pressure_pa: float
    top_vapour_pressure_pa: float
    co2_air_ppm: float
    co2_top_ppm: float
    lai: float
    crop_leaf_mg_m2: float
    crop_stem_mg_m2: float
    crop_fruit_mg_m2: float
    dm_harvest_mg_m2: float
    q_low_w_m2: float
    q_up_w_m2: float
    q_tot_w_m2: float
    #: Heat the controller asked for but the pipe capacity could not deliver,
    #: interval-averaged. Non-zero means the air temperature was allowed to
    #: fall below the setpoint rather than the demand being back-solved.
    q_heating_clipping_w_m2: float
    envelope_loss_w_m2: float
    ventilation_loss_w_m2: float
    q_cnv_can_air_w_m2: float
    q_cnv_flr_air_w_m2: float
    q_cnv_air_cov_w_m2: float
    q_cnv_air_scr_w_m2: float
    q_ven_air_out_w_m2: float
    q_ven_top_out_w_m2: float
    q_ven_air_top_w_m2: float
    q_rad_can_cov_w_m2: float
    q_rad_flr_can_w_m2: float
    q_rad_flr_cov_w_m2: float
    q_rad_cov_sky_w_m2: float
    q_cd_soil_w_m2: float
    mv_can_air_kg_m2_s: float
    mc_air_can_mg_co2_m2_s: float
    mc_ext_air_mg_co2_m2_s: float
    e_th_tot_kwh_m2: float
    e_th_tot_kwh: float
    w_el_illu_kwh_m2: float
    e_el_tot_kwh_m2: float
    e_el_tot_kwh: float


@dataclass(frozen=True)
class Greenhouse1FullResult:
    parameters: Greenhouse1Parameters
    components: tuple[ModelicaComponentSpec, ...]
    records: tuple[Greenhouse1Record, ...]
    validation_issues: tuple[ValidationIssue, ...] = field(default_factory=tuple)

    @property
    def final_record(self) -> Greenhouse1Record:
        return self.records[-1]


GREENHOUSE_1_COMPONENTS: tuple[ModelicaComponentSpec, ...] = (
    ModelicaComponentSpec("cover", "Components.Greenhouse.Cover", "cover heat capacity and solar absorption"),
    ModelicaComponentSpec("air", "Components.Greenhouse.Air", "main air heat, vapour and RH state"),
    ModelicaComponentSpec("air_Top", "Components.Greenhouse.Air_Top", "top air zone above screen"),
    ModelicaComponentSpec("canopy", "Components.Greenhouse.Canopy", "canopy heat state and LAI coupling"),
    ModelicaComponentSpec("floor", "Components.Greenhouse.Floor", "floor heat state and solar receiver"),
    ModelicaComponentSpec("thScreen", "Components.Greenhouse.ThermalScreen", "movable thermal screen"),
    ModelicaComponentSpec("solar_model", "Components.Greenhouse.Solar_model", "solar split to cover, canopy and floor"),
    ModelicaComponentSpec("illu", "Components.Greenhouse.Illumination", "supplemental lighting and electric energy"),
    ModelicaComponentSpec("pipe_low", "Components.Greenhouse.HeatingPipe", "lower heating pipe circuit"),
    ModelicaComponentSpec("pipe_up", "Components.Greenhouse.HeatingPipe", "upper heating pipe circuit"),
    ModelicaComponentSpec("TYM", "Components.CropYield.TomatoYieldModel", "tomato crop biomass and harvest"),
    ModelicaComponentSpec("CO2_air", "Flows.CO2MassTransfer.CO2_Air", "main-zone CO2 storage"),
    ModelicaComponentSpec("CO2_top", "Flows.CO2MassTransfer.CO2_Air", "top-zone CO2 storage"),
    ModelicaComponentSpec("SC", "ControlSystems.Climate.Control_ThScreen", "thermal-screen controller"),
    ModelicaComponentSpec("U_vents", "ControlSystems.Climate.Uvents_RH_T_Mdot", "vent opening controller"),
    ModelicaComponentSpec("PID_Mdot", "ControlSystems.PID", "pipe-water mass-flow control"),
    ModelicaComponentSpec("PID_CO2", "ControlSystems.PID", "CO2 injection control"),
    ModelicaComponentSpec("Q_rad_CanCov", "Flows.HeatTransfer.Radiation_T4", "canopy-cover longwave radiation"),
    ModelicaComponentSpec("Q_rad_FlrCan", "Flows.HeatTransfer.Radiation_T4", "floor-canopy longwave radiation"),
    ModelicaComponentSpec("Q_rad_CovSky", "Flows.HeatTransfer.Radiation_T4", "cover-sky radiation"),
    ModelicaComponentSpec("Q_rad_FlrCov", "Flows.HeatTransfer.Radiation_T4", "floor-cover radiation"),
    ModelicaComponentSpec("Q_rad_CanScr", "Flows.HeatTransfer.Radiation_T4", "canopy-screen radiation"),
    ModelicaComponentSpec("Q_rad_FlrScr", "Flows.HeatTransfer.Radiation_T4", "floor-screen radiation"),
    ModelicaComponentSpec("Q_rad_ScrCov", "Flows.HeatTransfer.Radiation_T4", "screen-cover radiation"),
    ModelicaComponentSpec("Q_rad_LowFlr", "Flows.HeatTransfer.Radiation_N", "lower pipe-floor radiation"),
    ModelicaComponentSpec("Q_rad_LowCan", "Flows.HeatTransfer.Radiation_N", "lower pipe-canopy radiation"),
    ModelicaComponentSpec("Q_rad_LowCov", "Flows.HeatTransfer.Radiation_N", "lower pipe-cover radiation"),
    ModelicaComponentSpec("Q_rad_LowScr", "Flows.HeatTransfer.Radiation_N", "lower pipe-screen radiation"),
    ModelicaComponentSpec("Q_rad_UpFlr", "Flows.HeatTransfer.Radiation_N", "upper pipe-floor radiation"),
    ModelicaComponentSpec("Q_rad_UpCan", "Flows.HeatTransfer.Radiation_N", "upper pipe-canopy radiation"),
    ModelicaComponentSpec("Q_rad_UpCov", "Flows.HeatTransfer.Radiation_N", "upper pipe-cover radiation"),
    ModelicaComponentSpec("Q_rad_UpScr", "Flows.HeatTransfer.Radiation_N", "upper pipe-screen radiation"),
    ModelicaComponentSpec("Q_cnv_CanAir", "Flows.HeatTransfer.CanopyFreeConvection", "canopy-air sensible convection"),
    ModelicaComponentSpec("Q_cnv_FlrAir", "Flows.HeatTransfer.FreeConvection", "floor-air sensible convection"),
    ModelicaComponentSpec("Q_cnv_CovOut", "Flows.HeatTransfer.OutsideAirConvection", "cover-outside convection"),
    ModelicaComponentSpec("Q_cnv_LowAir", "Flows.HeatTransfer.PipeFreeConvection_N", "lower pipe-air convection"),
    ModelicaComponentSpec("Q_cnv_UpAir", "Flows.HeatTransfer.PipeFreeConvection_N", "upper pipe-air convection"),
    ModelicaComponentSpec("Q_cnv_AirScr", "Flows.HeatAndVapourTransfer.Convection_Condensation", "air-screen heat and condensation"),
    ModelicaComponentSpec("Q_cnv_AirCov", "Flows.HeatAndVapourTransfer.Convection_Condensation", "air-cover heat and condensation"),
    ModelicaComponentSpec("Q_cnv_TopCov", "Flows.HeatAndVapourTransfer.Convection_Condensation", "top-cover heat and condensation"),
    ModelicaComponentSpec("Q_cnv_ScrTop", "Flows.HeatAndVapourTransfer.Convection_Evaporation", "screen-top heat and evaporation"),
    ModelicaComponentSpec("Q_ven_AirOut", "Flows.HeatAndVapourTransfer.Ventilation", "main-air outside ventilation"),
    ModelicaComponentSpec("Q_ven_TopOut", "Flows.HeatAndVapourTransfer.Ventilation", "top-air outside ventilation"),
    ModelicaComponentSpec("Q_ven_AirTop", "Flows.HeatAndVapourTransfer.AirThroughScreen", "air exchange through thermal screen"),
    ModelicaComponentSpec("MV_CanAir", "Flows.VapourMassTransfer.MV_CanopyTranspiration", "canopy transpiration vapour flow"),
    ModelicaComponentSpec("Q_cd_Soil", "Flows.HeatTransfer.SoilConduction", "floor-soil conduction"),
    ModelicaComponentSpec("MC_AirTop", "Flows.CO2MassTransfer.MC_ventilation2", "CO2 exchange between main and top air"),
    ModelicaComponentSpec("MC_AirOut", "Flows.CO2MassTransfer.MC_ventilation2", "main-air CO2 ventilation loss"),
    ModelicaComponentSpec("MC_TopOut", "Flows.CO2MassTransfer.MC_ventilation2", "top-air CO2 ventilation loss"),
    ModelicaComponentSpec("MC_AirCan", "Flows.CO2MassTransfer.MC_AirCan", "crop CO2 uptake/release"),
    ModelicaComponentSpec("MC_ExtAir", "Flows.Sources.CO2.PrescribedCO2Flow", "CO2 injection source"),
    ModelicaComponentSpec("TMY_and_control", "Modelica.Blocks.Sources.CombiTimeTable", "weather and lighting input table"),
    ModelicaComponentSpec("SP_new", "Modelica.Blocks.Sources.CombiTimeTable", "temperature and CO2 setpoint table"),
    ModelicaComponentSpec("SC_usable", "Modelica.Blocks.Sources.CombiTimeTable", "thermal-screen availability table"),
    ModelicaComponentSpec("sourceMdot_1ry", "Flows.FluidFlow.Reservoirs.SourceMdot", "primary heating-water mass-flow source"),
    ModelicaComponentSpec("sinkP_2ry", "Flows.FluidFlow.Reservoirs.SinkP", "secondary heating-water pressure sink"),
    ModelicaComponentSpec("out", "Modelica.Thermal.HeatTransfer.Celsius.PrescribedTemperature", "outside temperature boundary"),
    ModelicaComponentSpec("sky", "Modelica.Thermal.HeatTransfer.Celsius.PrescribedTemperature", "sky temperature boundary"),
    ModelicaComponentSpec("prescribedVPout", "Flows.Sources.Vapour.PrescribedPressure", "outside vapour pressure boundary"),
    ModelicaComponentSpec("CO2out", "Flows.Sources.CO2.PrescribedConcentration", "outside CO2 concentration boundary"),
    ModelicaComponentSpec("Tair_sensor", "Modelica.Thermal.HeatTransfer.Sensors.TemperatureSensor", "main air temperature sensor"),
    ModelicaComponentSpec("RH_air_sensor", "Flows.Sensors.RHSensor", "main air relative-humidity sensor"),
    ModelicaComponentSpec("RH_out_sensor", "Flows.Sensors.RHSensor", "outside relative-humidity sensor"),
    ModelicaComponentSpec("T_ex_2ry", "Modelica.Fluid.Sensors.Temperature", "secondary return water temperature sensor"),
    ModelicaComponentSpec("T_su_1ry", "Modelica.Fluid.Sensors.Temperature", "primary supply water temperature sensor"),
    ModelicaComponentSpec("T_ex_1ry", "Modelica.Fluid.Sensors.Temperature", "primary return water temperature sensor"),
)


MODELICA_VARIABLES = {
    "q_low_w_m2": "q_low",
    "q_up_w_m2": "q_up",
    "q_tot_w_m2": "q_tot",
    "e_th_tot_kwh_m2": "E_th_tot_kWhm2",
    "e_th_tot_kwh": "E_th_tot",
    "dm_harvest_mg_m2": "DM_Har",
    "w_el_illu_kwh_m2": "W_el_illu",
    "e_el_tot_kwh_m2": "E_el_tot_kWhm2",
    "e_el_tot_kwh": "E_el_tot",
    "lai": "TYM.LAI",
    "crop_leaf_mg_m2": "TYM.C_Leaf",
    "crop_stem_mg_m2": "TYM.C_Stem",
    "crop_fruit_mg_m2": "sum(TYM.C_Fruit)",
    "co2_air_ppm": "CO2_air.CO2_ppm",
    "air_temperature_k": "air.T",
    "air_relative_humidity_percent": "air.RH",
    "screen_closure": "SC.y",
    "h_air_m": "h_Air.y",
    "u_vents": "U_vents.y",
    "pid_mdot_kg_s": "PID_Mdot.CS",
    "q_cnv_can_air_w_m2": "Q_cnv_CanAir.Q_flow / surface.k",
    "q_cnv_flr_air_w_m2": "Q_cnv_FlrAir.Q_flow / surface.k",
    "q_cnv_air_cov_w_m2": "Q_cnv_AirCov.Q_flow / surface.k",
    "q_cnv_air_scr_w_m2": "Q_cnv_AirScr.Q_flow / surface.k",
    "q_ven_air_out_w_m2": "Q_ven_AirOut.Q_flow / surface.k",
    "q_ven_top_out_w_m2": "Q_ven_TopOut.Q_flow / surface.k",
    "q_ven_air_top_w_m2": "Q_ven_AirTop.Q_flow / surface.k",
    "q_rad_can_cov_w_m2": "Q_rad_CanCov.Q_flow / surface.k",
    "q_rad_flr_can_w_m2": "Q_rad_FlrCan.Q_flow / surface.k",
    "q_rad_flr_cov_w_m2": "Q_rad_FlrCov.Q_flow / surface.k",
    "q_rad_cov_sky_w_m2": "Q_rad_CovSky.Q_flow / surface.k",
    "q_cd_soil_w_m2": "Q_cd_Soil.Q_flow / surface.k",
    "mv_can_air_kg_m2_s": "MV_CanAir.MV_flow / surface.k",
    "mc_air_can_mg_co2_m2_s": "MC_AirCan.MC_AirCan",
    "mc_ext_air_mg_co2_m2_s": "MC_ExtAir.phi_ExtCO2",
}


def build_greenhouse_1_residual_graph(
    record: Greenhouse1Record,
    previous: Greenhouse1Record | None = None,
    parameters: Greenhouse1Parameters = Greenhouse1Parameters(),
) -> EquationGraph:
    """Build a residual graph for the executable ``Greenhouse_1`` signals.

    The graph is intentionally limited to equalities that can be checked from
    the stored trace without hidden state reconstruction. This makes it useful
    as a stable bridge between the aggregate Python scenario and a future
    connected DAE assembly.
    """

    previous_e_th = previous.e_th_tot_kwh_m2 if previous is not None else 0.0
    previous_e_el = previous.e_el_tot_kwh_m2 if previous is not None else 0.0
    previous_co2_top = previous.co2_top_ppm if previous is not None else record.co2_top_ppm
    empirical = parameters.empirical
    air_reference = GreenhouseAirParameters(floor_area_m2=parameters.surface_m2, height_m=record.h_air_m)

    variables: list[Variable] = [
        Variable("time_s", record.time_s, "input"),
        Variable("dt_s", record.dt_s, "input"),
        Variable("surface_m2", parameters.surface_m2, "parameter"),
        Variable("base_height_m", parameters.base_height_m, "parameter"),
        Variable("screen_extra_height_m", parameters.screen_extra_height_m, "parameter"),
        Variable("screen_heat_loss_reduction", parameters.screen_heat_loss_reduction, "parameter"),
        Variable("screen_solar_reduction", parameters.screen_solar_reduction, "parameter"),
        Variable("solar_heat_gain_fraction", parameters.solar_heat_gain_fraction, "parameter"),
        Variable("illumination_power_w_m2", parameters.illumination_power_w_m2, "parameter"),
        Variable("illumination_heat_fraction", parameters.illumination_heat_fraction, "parameter"),
        Variable("low_pipe_heat_share", parameters.low_pipe_heat_share, "parameter"),
        Variable("upper_pipe_heat_share", parameters.upper_pipe_heat_share, "parameter"),
        Variable("outside_co2_ppm", parameters.outside_co2_ppm, "parameter"),
        Variable("cover_u_w_m2_k", parameters.cover_u_w_m2_k, "parameter"),
        Variable("heating_capacity_w_m2", parameters.heating_capacity_w_m2, "parameter"),
        Variable("air_density_kg_m3", air_reference.density_kg_m3, "parameter"),
        Variable("air_specific_heat_j_kg_k", air_reference.specific_heat_j_kg_k, "parameter"),
        Variable("empirical.leakage_air_exchange_per_hour", empirical.leakage_air_exchange_per_hour, "parameter"),
        Variable("empirical.vent_air_exchange_per_hour", empirical.vent_air_exchange_per_hour, "parameter"),
        Variable("empirical.vent_temperature_gain", empirical.vent_temperature_gain, "parameter"),
        Variable("empirical.vent_rh_gain", empirical.vent_rh_gain, "parameter"),
        Variable("empirical.vent_rh_threshold_percent", empirical.vent_rh_threshold_percent, "parameter"),
        Variable("empirical.pid_mdot_gain_kg_s_k", empirical.pid_mdot_gain_kg_s_k, "parameter"),
        Variable("empirical.pid_mdot_max_kg_s", empirical.pid_mdot_max_kg_s, "parameter"),
        Variable("empirical.rh_min_percent", empirical.rh_min_percent, "parameter"),
        Variable("empirical.rh_max_percent", empirical.rh_max_percent, "parameter"),
        Variable("empirical.rh_screen_gain_percent", empirical.rh_screen_gain_percent, "parameter"),
        Variable("empirical.rh_vent_reduction_percent", empirical.rh_vent_reduction_percent, "parameter"),
        Variable("empirical.top_screen_temperature_drop_k", empirical.top_screen_temperature_drop_k, "parameter"),
        Variable("empirical.top_vent_temperature_drop_k", empirical.top_vent_temperature_drop_k, "parameter"),
        Variable("empirical.top_vp_air_weight", empirical.top_vp_air_weight, "parameter"),
        Variable("empirical.cover_air_temperature_weight", empirical.cover_air_temperature_weight, "parameter"),
        Variable("empirical.screen_temperature_drop_k", empirical.screen_temperature_drop_k, "parameter"),
        Variable("empirical.floor_solar_temperature_gain_k_m2_w", empirical.floor_solar_temperature_gain_k_m2_w, "parameter"),
        Variable("empirical.floor_screen_temperature_drop_k", empirical.floor_screen_temperature_drop_k, "parameter"),
        Variable("empirical.canopy_solar_temperature_gain_k_m2_w", empirical.canopy_solar_temperature_gain_k_m2_w, "parameter"),
        Variable("empirical.canopy_vent_temperature_drop_k", empirical.canopy_vent_temperature_drop_k, "parameter"),
        Variable("empirical.co2_top_previous_weight", empirical.co2_top_previous_weight, "parameter"),
        Variable("empirical.co2_top_outside_weight", empirical.co2_top_outside_weight, "parameter"),
        Variable("t_out_c", record.t_out_c, "input"),
        Variable("rh_out_percent", record.rh_out_percent, "input"),
        Variable("global_radiation_w_m2", record.global_radiation_w_m2, "input"),
        Variable("sky_temperature_c", record.sky_temperature_c, "input"),
        Variable("lighting_on", record.lighting_on, "input"),
        Variable("air_setpoint_c", record.air_setpoint_c, "input"),
        Variable("co2_setpoint_ppm", record.co2_setpoint_ppm, "input"),
        Variable("vapour_pressure_out_pa", record.vapour_pressure_out_pa, "input"),
        Variable("screen_usable", record.screen_usable, "input"),
        Variable("screen_closure", record.screen_closure, "algebraic"),
        Variable("h_air_m", record.h_air_m, "algebraic"),
        Variable("u_vents", record.u_vents, "algebraic"),
        Variable("pid_mdot_kg_s", record.pid_mdot_kg_s, "algebraic"),
        Variable("air_temperature_k", record.air_temperature_k, "state"),
        Variable("top_air_temperature_k", record.top_air_temperature_k, "state"),
        Variable("cover_temperature_k", record.cover_temperature_k, "state"),
        Variable("canopy_temperature_k", record.canopy_temperature_k, "state"),
        Variable("floor_temperature_k", record.floor_temperature_k, "state"),
        Variable("screen_temperature_k", record.screen_temperature_k, "state"),
        Variable("air_relative_humidity_percent", record.air_relative_humidity_percent, "state"),
        Variable("air_vapour_pressure_pa", record.air_vapour_pressure_pa, "state"),
        Variable("top_vapour_pressure_pa", record.top_vapour_pressure_pa, "state"),
        Variable("co2_air_ppm", record.co2_air_ppm, "state"),
        Variable("co2_top_ppm", record.co2_top_ppm, "state"),
        Variable("previous_co2_top_ppm", previous_co2_top, "parameter"),
        Variable("q_low_w_m2", record.q_low_w_m2, "algebraic"),
        Variable("q_up_w_m2", record.q_up_w_m2, "algebraic"),
        Variable("q_tot_w_m2", record.q_tot_w_m2, "algebraic"),
        Variable("e_th_tot_kwh_m2", record.e_th_tot_kwh_m2, "state"),
        Variable("previous_e_th_tot_kwh_m2", previous_e_th, "parameter"),
        Variable("e_th_tot_kwh", record.e_th_tot_kwh, "state"),
        Variable("w_el_illu_kwh_m2", record.w_el_illu_kwh_m2, "state"),
        Variable("e_el_tot_kwh_m2", record.e_el_tot_kwh_m2, "state"),
        Variable("previous_e_el_tot_kwh_m2", previous_e_el, "parameter"),
        Variable("e_el_tot_kwh", record.e_el_tot_kwh, "state"),
    ]

    additional_flow_fields = (
        "q_cnv_can_air_w_m2",
        "q_cnv_flr_air_w_m2",
        "q_cnv_air_cov_w_m2",
        "q_cnv_air_scr_w_m2",
        "q_ven_air_out_w_m2",
        "q_ven_top_out_w_m2",
        "q_ven_air_top_w_m2",
        "q_rad_can_cov_w_m2",
        "q_rad_flr_can_w_m2",
        "q_rad_flr_cov_w_m2",
        "q_rad_cov_sky_w_m2",
        "q_cd_soil_w_m2",
        "mv_can_air_kg_m2_s",
        "mc_air_can_mg_co2_m2_s",
        "mc_ext_air_mg_co2_m2_s",
        "envelope_loss_w_m2",
        "ventilation_loss_w_m2",
        "q_heating_clipping_w_m2",
    )
    variables.extend(Variable(field, getattr(record, field), "algebraic") for field in additional_flow_fields)

    canopy_vapour_pressure_pa = water_vapour_pressure(kelvin_to_celsius(record.canopy_temperature_k), 100.0)
    variables.extend(
        (
            Variable("outside_temperature_k", celsius_to_kelvin(record.t_out_c), "input"),
            Variable("sky_temperature_k", celsius_to_kelvin(record.sky_temperature_c), "input"),
            Variable("soil_temperature_k", empirical.soil_reference_temperature_k, "parameter"),
            Variable("canopy_vapour_pressure_pa", canopy_vapour_pressure_pa, "algebraic"),
            Variable("canopy_co2_ppm", record.co2_air_ppm, "algebraic"),
            Variable("co2_source_air_ppm", record.co2_air_ppm, "algebraic"),
        )
    )

    state_fields = (
        "air_temperature_k",
        "top_air_temperature_k",
        "cover_temperature_k",
        "canopy_temperature_k",
        "floor_temperature_k",
        "screen_temperature_k",
        "air_relative_humidity_percent",
        "air_vapour_pressure_pa",
        "top_vapour_pressure_pa",
        "co2_air_ppm",
        "co2_top_ppm",
        "e_th_tot_kwh_m2",
        "e_el_tot_kwh_m2",
    )
    for field in state_fields:
        previous_value = getattr(previous, field) if previous is not None else getattr(record, field)
        derivative = 0.0 if previous is None else (getattr(record, field) - previous_value) / record.dt_s
        variables.append(Variable(f"previous_state.{field}", previous_value, "parameter"))
        variables.append(Variable(f"der.{field}", derivative, "derivative"))

    port_connections: list[PortConnection] = []
    port_flow_residuals: list[Residual] = []

    heat_area = parameters.surface_m2
    two_port_specs = [
        TwoPortFlowSpec("Q_cnv_CanAir", "q_cnv_can_air_w_m2", "canopy_temperature_k", "air_temperature_k", "canopy", "air", "T", "Q_flow", heat_area),
        TwoPortFlowSpec("Q_cnv_FlrAir", "q_cnv_flr_air_w_m2", "floor_temperature_k", "air_temperature_k", "floor", "air", "T", "Q_flow", heat_area),
        TwoPortFlowSpec("Q_cnv_AirCov", "q_cnv_air_cov_w_m2", "air_temperature_k", "cover_temperature_k", "air", "cover", "T", "Q_flow", heat_area),
        TwoPortFlowSpec("Q_cnv_AirScr", "q_cnv_air_scr_w_m2", "air_temperature_k", "screen_temperature_k", "air", "screen", "T", "Q_flow", heat_area),
        TwoPortFlowSpec("Q_ven_AirOut", "q_ven_air_out_w_m2", "air_temperature_k", "outside_temperature_k", "air", "outside", "T", "Q_flow", heat_area),
        TwoPortFlowSpec("Q_ven_TopOut", "q_ven_top_out_w_m2", "top_air_temperature_k", "outside_temperature_k", "top", "outside", "T", "Q_flow", heat_area),
        TwoPortFlowSpec("Q_ven_AirTop", "q_ven_air_top_w_m2", "air_temperature_k", "top_air_temperature_k", "air", "top", "T", "Q_flow", heat_area),
        TwoPortFlowSpec("Q_rad_CanCov", "q_rad_can_cov_w_m2", "canopy_temperature_k", "cover_temperature_k", "canopy", "cover", "T", "Q_flow", heat_area),
        TwoPortFlowSpec("Q_rad_FlrCan", "q_rad_flr_can_w_m2", "floor_temperature_k", "canopy_temperature_k", "floor", "canopy", "T", "Q_flow", heat_area),
        TwoPortFlowSpec("Q_rad_FlrCov", "q_rad_flr_cov_w_m2", "floor_temperature_k", "cover_temperature_k", "floor", "cover", "T", "Q_flow", heat_area),
        TwoPortFlowSpec("Q_rad_CovSky", "q_rad_cov_sky_w_m2", "cover_temperature_k", "sky_temperature_k", "cover", "sky", "T", "Q_flow", heat_area),
        TwoPortFlowSpec("Q_cd_Soil", "q_cd_soil_w_m2", "floor_temperature_k", "soil_temperature_k", "floor", "soil", "T", "Q_flow", heat_area),
        TwoPortFlowSpec("MV_CanAir", "mv_can_air_kg_m2_s", "canopy_vapour_pressure_pa", "air_vapour_pressure_pa", "canopy", "air", "vp", "MV_flow"),
        TwoPortFlowSpec("MC_AirCan", "mc_air_can_mg_co2_m2_s", "co2_air_ppm", "canopy_co2_ppm", "air", "canopy", "co2", "MC_flow"),
        TwoPortFlowSpec("MC_ExtAir", "mc_ext_air_mg_co2_m2_s", "co2_source_air_ppm", "co2_air_ppm", "co2_source", "air", "co2", "MC_flow"),
    ]
    for spec in two_port_specs:
        assembly = assemble_two_port_flow(spec, values={variable.name: variable.value for variable in variables})
        variables.extend(assembly.variables)
        port_connections.extend(assembly.connections)
        port_flow_residuals.extend(assembly.residuals)

    state_derivative_residuals: tuple[Residual, ...] = ()
    if previous is not None:
        state_derivative_residuals = tuple(
            Residual(
                field,
                lambda values, field=field: values[f"der.{field}"]
                - (values[field] - values[f"previous_state.{field}"]) / values["dt_s"],
            )
            for field in state_fields
        )

    air_top_residuals = (
        Residual(
            "temperature",
            lambda values: values["top_air_temperature_k"]
            - (
                values["air_temperature_k"]
                - values["empirical.top_screen_temperature_drop_k"] * values["screen_closure"]
                - values["empirical.top_vent_temperature_drop_k"] * values["u_vents"]
            ),
        ),
        Residual(
            "vapour_pressure",
            lambda values: values["top_vapour_pressure_pa"]
            - (
                values["empirical.top_vp_air_weight"] * values["air_vapour_pressure_pa"]
                + (1.0 - values["empirical.top_vp_air_weight"]) * values["vapour_pressure_out_pa"]
            ),
        ),
    )
    if previous is not None:
        air_top_residuals = air_top_residuals + (
            Residual(
                "co2",
                lambda values: values["co2_top_ppm"]
                - (
                    values["empirical.co2_top_previous_weight"] * values["previous_co2_top_ppm"]
                    + values["empirical.co2_top_outside_weight"]
                    * (values["outside_co2_ppm"] + values["u_vents"] * (values["co2_air_ppm"] - values["outside_co2_ppm"]))
                ),
            ),
        )

    components: list[Component] = [
        Component(
            "SC",
            (
                Residual(
                    "screen_closure",
                    lambda values: values["screen_closure"]
                    - _screen_closure(
                        usable=values["screen_usable"],
                        global_irradiance_w_m2=values["global_radiation_w_m2"],
                        outside_c=values["t_out_c"],
                        setpoint_c=values["air_setpoint_c"],
                    ),
                ),
                Residual(
                    "h_air",
                    lambda values: values["h_air_m"]
                    - (values["base_height_m"] + (1.0 - values["screen_closure"]) * values["screen_extra_height_m"]),
                ),
            ),
        ),
        Component(
            "U_vents",
            (
                Residual(
                    "opening",
                    lambda values: values["u_vents"]
                    - vent_opening(
                        air_temperature_k=values["air_temperature_k"],
                        setpoint_temperature_k=celsius_to_kelvin(values["air_setpoint_c"]),
                        outside_relative_humidity_percent=values["rh_out_percent"],
                        vent_temperature_gain=values["empirical.vent_temperature_gain"],
                        vent_rh_gain=values["empirical.vent_rh_gain"],
                        vent_rh_threshold_percent=values["empirical.vent_rh_threshold_percent"],
                    ),
                ),
            ),
        ),
        Component(
            "PID_Mdot",
            (
                Residual(
                    "control_signal",
                    lambda values: values["pid_mdot_kg_s"]
                    - heating_mass_flow_kg_s(
                        air_temperature_k=values["air_temperature_k"],
                        setpoint_temperature_k=celsius_to_kelvin(values["air_setpoint_c"]),
                        pid_mdot_gain_kg_s_k=values["empirical.pid_mdot_gain_kg_s_k"],
                        pid_mdot_max_kg_s=values["empirical.pid_mdot_max_kg_s"],
                    ),
                ),
            ),
        ),
        Component(
            "pipe_low",
            (
                Residual("heat_share", lambda values: values["q_low_w_m2"] - values["q_tot_w_m2"] * values["low_pipe_heat_share"]),
            ),
        ),
        Component(
            "pipe_up",
            (
                Residual("heat_share", lambda values: values["q_up_w_m2"] - values["q_tot_w_m2"] * values["upper_pipe_heat_share"]),
            ),
        ),
        Component(
            "heating_energy",
            (
                Residual("q_total", lambda values: values["q_tot_w_m2"] - values["q_low_w_m2"] - values["q_up_w_m2"]),
                Residual(
                    "thermal_integral",
                    lambda values: values["e_th_tot_kwh_m2"]
                    - values["previous_e_th_tot_kwh_m2"]
                    - max(0.0, values["q_tot_w_m2"]) * values["dt_s"] / JOULES_PER_KWH,
                ),
                Residual("thermal_area", lambda values: values["e_th_tot_kwh"] - values["e_th_tot_kwh_m2"] * values["surface_m2"]),
            ),
        ),
        Component(
            "illu",
            (
                Residual(
                    "electric_integral",
                    lambda values: values["e_el_tot_kwh_m2"]
                    - values["previous_e_el_tot_kwh_m2"]
                    - values["illumination_power_w_m2"] * values["lighting_on"] * values["dt_s"] / JOULES_PER_KWH,
                ),
                Residual("w_el_identity", lambda values: values["w_el_illu_kwh_m2"] - values["e_el_tot_kwh_m2"]),
                Residual("electric_area", lambda values: values["e_el_tot_kwh"] - values["e_el_tot_kwh_m2"] * values["surface_m2"]),
            ),
        ),
        Component(
            "air",
            (
                Residual(
                    "relative_humidity",
                    lambda values: values["air_relative_humidity_percent"]
                    - min(
                        values["empirical.rh_max_percent"],
                        max(
                            values["empirical.rh_min_percent"],
                            values["rh_out_percent"]
                            + values["empirical.rh_screen_gain_percent"] * values["screen_closure"]
                            - values["empirical.rh_vent_reduction_percent"] * values["u_vents"],
                        ),
                    ),
                ),
                Residual(
                    "vapour_pressure",
                    lambda values: values["air_vapour_pressure_pa"]
                    - water_vapour_pressure(kelvin_to_celsius(values["air_temperature_k"]), values["air_relative_humidity_percent"]),
                ),
            ),
        ),
        Component(
            "air_Top",
            air_top_residuals,
        ),
        Component(
            "thermal_states",
            (
                Residual(
                    "cover_temperature",
                    lambda values: values["cover_temperature_k"]
                    - (
                        celsius_to_kelvin(values["t_out_c"])
                        + values["empirical.cover_air_temperature_weight"]
                        * (values["air_temperature_k"] - celsius_to_kelvin(values["t_out_c"]))
                    ),
                ),
                Residual(
                    "screen_temperature",
                    lambda values: values["screen_temperature_k"]
                    - (values["air_temperature_k"] - values["empirical.screen_temperature_drop_k"] * values["screen_closure"]),
                ),
                Residual(
                    "floor_temperature",
                    lambda values: values["floor_temperature_k"]
                    - (
                        values["air_temperature_k"]
                        + values["empirical.floor_solar_temperature_gain_k_m2_w"]
                        * values["solar_heat_gain_fraction"]
                        * max(0.0, values["global_radiation_w_m2"])
                        * (1.0 - values["screen_closure"] * values["screen_solar_reduction"])
                        - values["empirical.floor_screen_temperature_drop_k"] * values["screen_closure"]
                    ),
                ),
                Residual(
                    "canopy_temperature",
                    lambda values: values["canopy_temperature_k"]
                    - (
                        values["air_temperature_k"]
                        + values["empirical.canopy_solar_temperature_gain_k_m2_w"]
                        * values["solar_heat_gain_fraction"]
                        * max(0.0, values["global_radiation_w_m2"])
                        * (1.0 - values["screen_closure"] * values["screen_solar_reduction"])
                        - values["empirical.canopy_vent_temperature_drop_k"] * values["u_vents"]
                    ),
                ),
            ),
        ),
    ]
    # Appended after ``thermal_states`` on purpose: the residual ordering of the
    # components above is pinned by the Jacobian sparsity test, so new residuals
    # go at the end.
    components.append(
        Component(
            "air_energy_balance",
            (
                Residual(
                    "envelope_exchange",
                    lambda values: values["envelope_loss_w_m2"]
                    - envelope_heat_loss_w_m2(
                        cover_u_w_m2_k=values["cover_u_w_m2_k"],
                        screen_closure=values["screen_closure"],
                        screen_heat_loss_reduction=values["screen_heat_loss_reduction"],
                        air_temperature_k=values["air_temperature_k"],
                        outside_temperature_k=values["outside_temperature_k"],
                    ),
                ),
                Residual(
                    "ventilation_exchange",
                    lambda values: values["ventilation_loss_w_m2"]
                    - ventilation_heat_loss_w_m2(
                        air_exchange_per_hour=ventilation_air_exchange_per_hour(
                            vent_opening=values["u_vents"],
                            leakage_air_exchange_per_hour=values["empirical.leakage_air_exchange_per_hour"],
                            vent_air_exchange_per_hour=values["empirical.vent_air_exchange_per_hour"],
                        ),
                        height_m=values["h_air_m"],
                        density_kg_m3=values["air_density_kg_m3"],
                        specific_heat_j_kg_k=values["air_specific_heat_j_kg_k"],
                        air_temperature_k=values["air_temperature_k"],
                        outside_temperature_k=values["outside_temperature_k"],
                    ),
                ),
            ),
        )
    )
    if state_derivative_residuals:
        components.append(Component("state_derivatives", state_derivative_residuals))
    components.append(Component("port_flow_identities", tuple(port_flow_residuals)))
    components.extend(connection.as_component() for connection in port_connections)

    return EquationGraph(variables=tuple(variables), components=tuple(components))


def simulate_greenhouse_1_full(
    paths: ExamplePaths = ExamplePaths(),
    parameters: Greenhouse1Parameters = Greenhouse1Parameters(),
) -> Greenhouse1FullResult:
    """Run a traceable Python approximation of ``Greenhouse_1.mo``."""

    weather, setpoints, screen_usable = load_example_tables(paths)
    empirical = parameters.empirical
    crop_model = StagedTomatoCropModel()
    crop_state = crop_model.initial_state()
    initial_setpoint_c = setpoints.interpolate(weather.rows[0][0])[1]
    air_temperature_k = celsius_to_kelvin(initial_setpoint_c)
    top_temperature_k = air_temperature_k - empirical.top_screen_temperature_drop_k
    floor_temperature_k = air_temperature_k + 1.5
    cover_temperature_k = air_temperature_k - 2.0
    screen_temperature_k = air_temperature_k - 1.0
    co2_air_ppm = setpoints.interpolate(weather.rows[0][0])[2]
    co2_top_ppm = 0.5 * (co2_air_ppm + parameters.outside_co2_ppm)
    e_th_kwh_m2 = 0.0
    e_el_kwh_m2 = 0.0
    issues: list[ValidationIssue] = []
    records: list[Greenhouse1Record] = []

    for current, following in zip(weather.rows, weather.rows[1:]):
        time_s = current[0]
        dt_s = following[0] - current[0]
        issues.extend(_validate_weather_row(current))
        _, outside_c, rh_out, pressure_pa, global_rad, wind_speed, sky_c, *_rest = current
        lighting_on = max(0.0, min(1.0, current[9]))
        setpoint = setpoints.interpolate(time_s)
        air_setpoint_c = setpoint[1]
        co2_setpoint_ppm = setpoint[2]
        vp_out = water_vapour_pressure(outside_c, rh_out)
        screen_flag = screen_usable.interpolate(time_s)[1]
        screen = _screen_closure(
            usable=screen_flag,
            global_irradiance_w_m2=global_rad,
            outside_c=outside_c,
            setpoint_c=air_setpoint_c,
        )
        h_air = parameters.base_height_m + (1.0 - screen) * parameters.screen_extra_height_m
        air_params = GreenhouseAirParameters(floor_area_m2=parameters.surface_m2, height_m=h_air)
        issues.extend(validate_air_parameters(air_params))

        target_k = celsius_to_kelvin(air_setpoint_c)
        outside_temperature_k = celsius_to_kelvin(outside_c)
        solar_gain_w_m2 = (
            parameters.solar_heat_gain_fraction
            * max(0.0, global_rad)
            * (1.0 - screen * parameters.screen_solar_reduction)
        )
        lighting_w_m2 = parameters.illumination_power_w_m2 * lighting_on
        lighting_heat_w_m2 = parameters.illumination_heat_fraction * lighting_w_m2

        # Air energy balance. Boundary conditions (weather, setpoint, screen,
        # lighting) are constant across the hourly interval; the controllers and
        # the temperature-driven losses are re-evaluated every sub-step, so this
        # is a genuine closed loop and not a back-solved setpoint.
        air_model = GreenhouseAir(air_params)
        heating_w_m2_per_kg_s = parameters.heating_capacity_w_m2 / empirical.pid_mdot_max_kg_s
        substeps = max(1, math.ceil(dt_s / parameters.max_integration_substep_s))
        dt_sub_s = dt_s / substeps
        delivered_heat_j_m2 = 0.0
        unmet_heat_j_m2 = 0.0
        for _ in range(substeps):
            mdot_kg_s = heating_mass_flow_kg_s(
                air_temperature_k=air_temperature_k,
                setpoint_temperature_k=target_k,
                pid_mdot_gain_kg_s_k=empirical.pid_mdot_gain_kg_s_k,
                pid_mdot_max_kg_s=empirical.pid_mdot_max_kg_s,
            )
            # Unclipped demand first, then the pump/pipe saturation, so the
            # shortfall can be recorded instead of being absorbed silently.
            demanded_mdot_kg_s = empirical.pid_mdot_gain_kg_s_k * max(0.0, target_k - air_temperature_k)
            delivered_w_m2 = heating_w_m2_per_kg_s * mdot_kg_s
            demanded_w_m2 = heating_w_m2_per_kg_s * demanded_mdot_kg_s
            opening = vent_opening(
                air_temperature_k=air_temperature_k,
                setpoint_temperature_k=target_k,
                outside_relative_humidity_percent=rh_out,
                vent_temperature_gain=empirical.vent_temperature_gain,
                vent_rh_gain=empirical.vent_rh_gain,
                vent_rh_threshold_percent=empirical.vent_rh_threshold_percent,
            )
            envelope_w_m2 = envelope_heat_loss_w_m2(
                cover_u_w_m2_k=parameters.cover_u_w_m2_k,
                screen_closure=screen,
                screen_heat_loss_reduction=parameters.screen_heat_loss_reduction,
                air_temperature_k=air_temperature_k,
                outside_temperature_k=outside_temperature_k,
            )
            ventilation_w_m2 = ventilation_heat_loss_w_m2(
                air_exchange_per_hour=ventilation_air_exchange_per_hour(
                    vent_opening=opening,
                    leakage_air_exchange_per_hour=empirical.leakage_air_exchange_per_hour,
                    vent_air_exchange_per_hour=empirical.vent_air_exchange_per_hour,
                ),
                height_m=air_params.height_m,
                density_kg_m3=air_params.density_kg_m3,
                specific_heat_j_kg_k=air_params.specific_heat_j_kg_k,
                air_temperature_k=air_temperature_k,
                outside_temperature_k=outside_temperature_k,
            )
            sensible_w = parameters.surface_m2 * (
                delivered_w_m2
                + lighting_heat_w_m2
                + solar_gain_w_m2
                - envelope_w_m2
                - ventilation_w_m2
            )
            air_temperature_k = air_model.step_temperature(
                air_temperature_k,
                dt_sub_s,
                sensible_heat_flow_w=sensible_w,
            )
            delivered_heat_j_m2 += delivered_w_m2 * dt_sub_s
            unmet_heat_j_m2 += (demanded_w_m2 - delivered_w_m2) * dt_sub_s

        # Interval means, so the reported q_tot integrates exactly to E_th.
        q_tot = delivered_heat_j_m2 / dt_s
        q_heating_clipping = unmet_heat_j_m2 / dt_s
        q_low = q_tot * parameters.low_pipe_heat_share
        q_up = q_tot * parameters.upper_pipe_heat_share
        e_th_kwh_m2 += q_tot * dt_s / JOULES_PER_KWH
        e_el_kwh_m2 += lighting_w_m2 * dt_s / JOULES_PER_KWH

        # Controller and passive-flux readings at the recorded (end-of-interval)
        # state; the same laws the sub-step loop ran on.
        u_vents = vent_opening(
            air_temperature_k=air_temperature_k,
            setpoint_temperature_k=target_k,
            outside_relative_humidity_percent=rh_out,
            vent_temperature_gain=empirical.vent_temperature_gain,
            vent_rh_gain=empirical.vent_rh_gain,
            vent_rh_threshold_percent=empirical.vent_rh_threshold_percent,
        )
        pid_mdot = heating_mass_flow_kg_s(
            air_temperature_k=air_temperature_k,
            setpoint_temperature_k=target_k,
            pid_mdot_gain_kg_s_k=empirical.pid_mdot_gain_kg_s_k,
            pid_mdot_max_kg_s=empirical.pid_mdot_max_kg_s,
        )
        envelope_loss_w_m2 = envelope_heat_loss_w_m2(
            cover_u_w_m2_k=parameters.cover_u_w_m2_k,
            screen_closure=screen,
            screen_heat_loss_reduction=parameters.screen_heat_loss_reduction,
            air_temperature_k=air_temperature_k,
            outside_temperature_k=outside_temperature_k,
        )
        ventilation_loss_w_m2 = ventilation_heat_loss_w_m2(
            air_exchange_per_hour=ventilation_air_exchange_per_hour(
                vent_opening=u_vents,
                leakage_air_exchange_per_hour=empirical.leakage_air_exchange_per_hour,
                vent_air_exchange_per_hour=empirical.vent_air_exchange_per_hour,
            ),
            height_m=air_params.height_m,
            density_kg_m3=air_params.density_kg_m3,
            specific_heat_j_kg_k=air_params.specific_heat_j_kg_k,
            air_temperature_k=air_temperature_k,
            outside_temperature_k=outside_temperature_k,
        )
        indoor_rh = min(
            empirical.rh_max_percent,
            max(
                empirical.rh_min_percent,
                rh_out + empirical.rh_screen_gain_percent * screen - empirical.rh_vent_reduction_percent * u_vents,
            ),
        )
        vp_air = water_vapour_pressure(kelvin_to_celsius(air_temperature_k), indoor_rh)
        top_temperature_k = air_temperature_k - empirical.top_screen_temperature_drop_k * screen - empirical.top_vent_temperature_drop_k * u_vents
        top_vp = empirical.top_vp_air_weight * vp_air + (1.0 - empirical.top_vp_air_weight) * vp_out
        cover_temperature_k = outside_temperature_k + empirical.cover_air_temperature_weight * (air_temperature_k - outside_temperature_k)
        screen_temperature_k = air_temperature_k - empirical.screen_temperature_drop_k * screen
        floor_temperature_k = (
            air_temperature_k + empirical.floor_solar_temperature_gain_k_m2_w * solar_gain_w_m2 - empirical.floor_screen_temperature_drop_k * screen
        )
        canopy_temperature_k = (
            air_temperature_k + empirical.canopy_solar_temperature_gain_k_m2_w * solar_gain_w_m2 - empirical.canopy_vent_temperature_drop_k * u_vents
        )

        lai = crop_model.lai(crop_state)
        par_umol_m2_s = (
            empirical.solar_par_umol_per_w
            * solar_gain_w_m2
            * (1.0 - math.exp(-empirical.canopy_extinction_coefficient * max(0.0, lai)))
            + empirical.lighting_par_umol_per_w * lighting_w_m2
        )
        next_crop, crop_rates, fruit_rates = crop_model.step(
            crop_state,
            dt_s=dt_s,
            par_umol_m2_s=max(0.0, par_umol_m2_s),
            co2_umol_mol=co2_air_ppm,
            temperature_c=kelvin_to_celsius(canopy_temperature_k),
            time_s=time_s,
        )
        co2_error = max(0.0, co2_setpoint_ppm - co2_air_ppm)
        mc_ext = min(parameters.co2_injection_capacity_mg_m2_s, empirical.co2_control_gain_mg_m2_s_ppm * co2_error)
        co2_vent_loss_ppm_s = empirical.co2_vent_loss_s_per_opening * u_vents * max(0.0, co2_air_ppm - parameters.outside_co2_ppm)
        co2_air_ppm = max(
            parameters.outside_co2_ppm,
            co2_air_ppm
            + dt_s
            * (
                mc_ext / empirical.co2_ppm_to_mg_m3 / empirical.co2_mixing_depth_m
                - crop_rates.co2_exchange_mg_m2_s / empirical.co2_ppm_to_mg_m3 / empirical.co2_mixing_depth_m
                - co2_vent_loss_ppm_s
            ),
        )
        co2_top_ppm = empirical.co2_top_previous_weight * co2_top_ppm + empirical.co2_top_outside_weight * (
            parameters.outside_co2_ppm + u_vents * (co2_air_ppm - parameters.outside_co2_ppm)
        )

        q_cnv_can_air = empirical.q_cnv_can_air_solar_fraction * solar_gain_w_m2
        q_cnv_flr_air = empirical.q_cnv_flr_air_solar_fraction * solar_gain_w_m2
        q_cnv_air_cov = empirical.q_cnv_air_cov_envelope_fraction * envelope_loss_w_m2
        q_cnv_air_scr = screen * empirical.q_cnv_air_scr_envelope_fraction * envelope_loss_w_m2
        q_ven_air_out = empirical.q_ven_air_out_cooling_fraction * ventilation_loss_w_m2
        q_ven_top_out = empirical.q_ven_top_out_cooling_fraction * ventilation_loss_w_m2
        q_ven_air_top = screen * empirical.q_ven_air_top_screen_gain * abs(air_temperature_k - top_temperature_k)
        q_rad_can_cov = empirical.q_rad_can_cov_solar_fraction * solar_gain_w_m2
        q_rad_flr_can = empirical.q_rad_flr_can_solar_fraction * solar_gain_w_m2
        q_rad_flr_cov = empirical.q_rad_flr_cov_solar_fraction * solar_gain_w_m2
        q_rad_cov_sky = max(
            0.0,
            empirical.cover_sky_emissivity
            * empirical.stefan_boltzmann_w_m2_k4
            * ((cover_temperature_k**4) - (celsius_to_kelvin(sky_c) ** 4)),
        )
        q_cd_soil = empirical.soil_conduction_w_m2_k * max(0.0, floor_temperature_k - empirical.soil_reference_temperature_k)
        mv_can_air = max(0.0, empirical.mv_can_air_lai_solar_gain * lai * max(0.0, solar_gain_w_m2))

        issues.extend(validate_air_state(AirState(temperature_k=air_temperature_k, vapour_pressure_pa=vp_air)))
        records.append(
            Greenhouse1Record(
                time_s=time_s,
                dt_s=dt_s,
                t_out_c=outside_c,
                rh_out_percent=rh_out,
                pressure_pa=pressure_pa,
                global_radiation_w_m2=global_rad,
                wind_speed_m_s=wind_speed,
                sky_temperature_c=sky_c,
                lighting_on=lighting_on,
                air_setpoint_c=air_setpoint_c,
                co2_setpoint_ppm=co2_setpoint_ppm,
                vapour_pressure_out_pa=vp_out,
                screen_usable=screen_flag,
                screen_closure=screen,
                h_air_m=h_air,
                u_vents=u_vents,
                pid_mdot_kg_s=pid_mdot,
                air_temperature_k=air_temperature_k,
                top_air_temperature_k=top_temperature_k,
                cover_temperature_k=cover_temperature_k,
                canopy_temperature_k=canopy_temperature_k,
                floor_temperature_k=floor_temperature_k,
                screen_temperature_k=screen_temperature_k,
                air_relative_humidity_percent=indoor_rh,
                air_vapour_pressure_pa=vp_air,
                top_vapour_pressure_pa=top_vp,
                co2_air_ppm=co2_air_ppm,
                co2_top_ppm=co2_top_ppm,
                # Post-step crop, to line up with the post-step climate above.
                # The record used to mix post-step climate with pre-step crop.
                lai=crop_model.lai(next_crop),
                crop_leaf_mg_m2=next_crop.leaf_mg_m2,
                crop_stem_mg_m2=next_crop.stem_mg_m2,
                crop_fruit_mg_m2=float(next_crop.fruit.fruit_biomass_mg_m2.sum()),
                dm_harvest_mg_m2=next_crop.harvested_mg_m2,
                q_low_w_m2=q_low,
                q_up_w_m2=q_up,
                q_tot_w_m2=q_tot,
                q_heating_clipping_w_m2=q_heating_clipping,
                envelope_loss_w_m2=envelope_loss_w_m2,
                ventilation_loss_w_m2=ventilation_loss_w_m2,
                q_cnv_can_air_w_m2=q_cnv_can_air,
                q_cnv_flr_air_w_m2=q_cnv_flr_air,
                q_cnv_air_cov_w_m2=q_cnv_air_cov,
                q_cnv_air_scr_w_m2=q_cnv_air_scr,
                q_ven_air_out_w_m2=q_ven_air_out,
                q_ven_top_out_w_m2=q_ven_top_out,
                q_ven_air_top_w_m2=q_ven_air_top,
                q_rad_can_cov_w_m2=q_rad_can_cov,
                q_rad_flr_can_w_m2=q_rad_flr_can,
                q_rad_flr_cov_w_m2=q_rad_flr_cov,
                q_rad_cov_sky_w_m2=q_rad_cov_sky,
                q_cd_soil_w_m2=q_cd_soil,
                mv_can_air_kg_m2_s=mv_can_air,
                mc_air_can_mg_co2_m2_s=crop_rates.co2_exchange_mg_m2_s,
                mc_ext_air_mg_co2_m2_s=mc_ext,
                e_th_tot_kwh_m2=e_th_kwh_m2,
                e_th_tot_kwh=e_th_kwh_m2 * parameters.surface_m2,
                w_el_illu_kwh_m2=e_el_kwh_m2,
                e_el_tot_kwh_m2=e_el_kwh_m2,
                e_el_tot_kwh=e_el_kwh_m2 * parameters.surface_m2,
            )
        )
        crop_state = next_crop

    return Greenhouse1FullResult(
        parameters=parameters,
        components=GREENHOUSE_1_COMPONENTS,
        records=tuple(records),
        validation_issues=tuple(issues),
    )


def write_greenhouse_1_full_csv(result: Greenhouse1FullResult, path: str | Path) -> Path:
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fields = tuple(Greenhouse1Record.__dataclass_fields__)
    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(fields)
        for record in result.records:
            writer.writerow(getattr(record, field) for field in fields)
    return output_path


def write_greenhouse_1_full_report(result: Greenhouse1FullResult, path: str | Path) -> Path:
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    final = result.final_record
    with output_path.open("w", encoding="utf-8") as handle:
        handle.write("# Greenhouse_1 full Python scenario\n\n")
        handle.write("## Headline Variables\n\n")
        handle.write(f"- q_tot_final_w_m2: {final.q_tot_w_m2:.6g}\n")
        handle.write(f"- E_th_tot_kWhm2: {final.e_th_tot_kwh_m2:.6g}\n")
        handle.write(f"- E_th_tot_kWh: {final.e_th_tot_kwh:.6g}\n")
        handle.write(f"- DM_Har_mg_m2: {final.dm_harvest_mg_m2:.6g}\n")
        handle.write(f"- E_el_tot_kWhm2: {final.e_el_tot_kwh_m2:.6g}\n")
        handle.write(f"- E_el_tot_kWh: {final.e_el_tot_kwh:.6g}\n\n")
        handle.write("## Component Inventory\n\n")
        for component in result.components:
            handle.write(f"- `{component.name}`: `{component.modelica_type}` - {component.role}\n")
        handle.write("\n## Modelica Variable Map\n\n")
        for field, modelica_name in MODELICA_VARIABLES.items():
            handle.write(f"- `{field}` -> `{modelica_name}`\n")
        handle.write("\n## Validation\n\n")
        handle.write(f"- records: {len(result.records)}\n")
        handle.write(f"- validation_issues: {len(result.validation_issues)}\n")
    return output_path
