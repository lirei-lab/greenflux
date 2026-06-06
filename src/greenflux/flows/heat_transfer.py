"""Heat-transfer equations ported from ``Greenhouses.Flows.HeatTransfer``."""

from __future__ import annotations

from dataclasses import dataclass
from math import cos, exp, pi

from greenflux.constants import AIR_SPECIFIC_HEAT_J_KG_K, DRY_AIR_DENSITY_KG_M3
from greenflux.flows.ventilation import natural_ventilation_rate_1

STEFAN_BOLTZMANN = 5.670374419e-8


def thermal_conductor_heat_flow(*, conductance_w_k: float, temperature_a_k: float, temperature_b_k: float) -> float:
    return conductance_w_k * (temperature_a_k - temperature_b_k)


def radiation_t4_heat_flow(
    *,
    floor_area_m2: float,
    epsilon_a: float,
    epsilon_b: float,
    temperature_a_k: float,
    temperature_b_k: float,
    view_factor_a: float = 1.0,
    view_factor_b: float = 1.0,
    intermediate_view_factors: tuple[float, ...] = (),
) -> float:
    reduction = 1.0
    for factor in intermediate_view_factors:
        reduction *= 1 - factor
    rec_ab = epsilon_a * epsilon_b * view_factor_a * view_factor_b * reduction * STEFAN_BOLTZMANN
    return floor_area_m2 * rec_ab * (temperature_a_k**4 - temperature_b_k**4)


def radiation_n_heat_flows(
    *,
    floor_area_m2: float,
    epsilon_a: float,
    epsilon_b: float,
    temperatures_a_k: tuple[float, ...] | list[float],
    temperature_b_k: float,
    view_factor_a: float = 1.0,
    view_factor_b: float = 1.0,
    intermediate_view_factors: tuple[float, ...] = (),
) -> tuple[tuple[float, ...], float]:
    if not temperatures_a_k:
        raise ValueError("temperatures_a_k must not be empty")
    reduction = 1.0
    for factor in intermediate_view_factors:
        reduction *= 1 - factor
    rec_ab = epsilon_a * epsilon_b * view_factor_a * view_factor_b * reduction * STEFAN_BOLTZMANN
    n = len(temperatures_a_k)
    flows = tuple(floor_area_m2 / n * rec_ab * (temperature_k**4 - temperature_b_k**4) for temperature_k in temperatures_a_k)
    return flows, sum(flows)


def canopy_free_convection_heat_flow(
    *,
    floor_area_m2: float,
    temperature_canopy_k: float,
    temperature_air_k: float,
    leaf_area_index: float = 1.0,
    leaf_heat_transfer_w_m2_k: float = 5.0,
) -> float:
    heat_exchange_coefficient = 2 * leaf_area_index * leaf_heat_transfer_w_m2_k
    return floor_area_m2 * heat_exchange_coefficient * (temperature_canopy_k - temperature_air_k)


def outside_air_convection_heat_flow(
    *,
    floor_area_m2: float,
    surface_temperature_k: float,
    outside_temperature_k: float,
    roof_slope_rad: float,
    wind_speed_m_s: float = 0.0,
    switch_slope: float = 11.0,
) -> float:
    if wind_speed_m_s < 0:
        raise ValueError("wind_speed_m_s must be non-negative")
    du = 4.0 - wind_speed_m_s
    alpha_a = 1 / (1 + exp(-switch_slope * du)) * (2.8 + 1.2 * wind_speed_m_s)
    alpha_b = 1 / (1 + exp(switch_slope * du)) * 2.5 * wind_speed_m_s**0.8
    heat_exchange_coefficient = (alpha_a + alpha_b) / cos(roof_slope_rad)
    return floor_area_m2 * heat_exchange_coefficient * (surface_temperature_k - outside_temperature_k)


def pipe_free_convection_heat_flow(
    *,
    floor_area_m2: float,
    pipe_diameter_m: float,
    pipe_length_per_floor_area_m_m2: float,
    pipe_temperature_k: float,
    air_temperature_k: float,
    free_pipe: bool = True,
) -> float:
    if pipe_diameter_m <= 0:
        raise ValueError("pipe_diameter_m must be positive")
    delta_t = pipe_temperature_k - air_temperature_k
    if abs(delta_t) == 0:
        alpha = 0.0
    elif free_pipe:
        alpha = 1.28 * pipe_diameter_m ** (-0.25) * max(1e-9, abs(delta_t)) ** 0.25
    else:
        alpha = 1.99 * max(1e-9, abs(delta_t)) ** 0.32
    heat_exchange_coefficient = alpha * pi * pipe_diameter_m * pipe_length_per_floor_area_m_m2
    return floor_area_m2 * heat_exchange_coefficient * delta_t


@dataclass(frozen=True)
class FreeConvectionResult:
    heat_flow_w: float
    heat_exchange_coefficient_w_m2_k: float
    upward_floor_coefficient_w_m2_k: float = 0.0
    downward_floor_coefficient_w_m2_k: float = 0.0


def free_convection_heat_flow(
    *,
    floor_area_m2: float,
    temperature_a_k: float,
    temperature_b_k: float,
    surface_slope_rad: float,
    floor: bool = False,
    thermal_screen: bool = False,
    air_cover: bool = True,
    top_air: bool = False,
    screen_closure: float = 0.0,
    switch_slope: float = 11.0,
) -> FreeConvectionResult:
    """Exact scalar form of ``Flows.HeatTransfer.FreeConvection``."""

    if floor_area_m2 <= 0:
        raise ValueError("floor_area_m2 must be positive")
    delta_t = temperature_a_k - temperature_b_k
    abs_delta = max(1e-9, abs(delta_t))
    if not floor:
        if thermal_screen:
            if air_cover:
                coefficient = 0.0 if not top_air else 1.7 * abs_delta**0.33 * cos(surface_slope_rad) ** (-0.66)
            else:
                coefficient = screen_closure * 1.7 * abs_delta**0.33
        else:
            coefficient = 1.7 * abs_delta**0.33 * cos(surface_slope_rad) ** (-0.66)
        up_floor = 0.0
        down_floor = 0.0
    else:
        up_floor = 1 / (1 + exp(-switch_slope * delta_t)) * 1.7 * abs_delta**0.33
        down_floor = 1 / (1 + exp(switch_slope * delta_t)) * 1.3 * abs_delta**0.25
        coefficient = up_floor + down_floor
    return FreeConvectionResult(
        heat_flow_w=floor_area_m2 * coefficient * delta_t,
        heat_exchange_coefficient_w_m2_k=coefficient,
        upward_floor_coefficient_w_m2_k=up_floor,
        downward_floor_coefficient_w_m2_k=down_floor,
    )


@dataclass(frozen=True)
class PipeFreeConvectionNResult:
    heat_flows_w: tuple[float, ...]
    total_heat_flow_w: float
    heat_exchange_coefficients_w_m2_k: tuple[float, ...]
    alpha_w_m2_pipe_k: tuple[float, ...]


def pipe_free_convection_n_heat_flow(
    *,
    floor_area_m2: float,
    pipe_diameter_m: float,
    pipe_length_m: float,
    parallel_pipes: int,
    pipe_temperatures_k: tuple[float, ...] | list[float],
    air_temperature_k: float,
    free_pipe: bool = True,
) -> PipeFreeConvectionNResult:
    """Exact scalar/vector form of ``Flows.HeatTransfer.PipeFreeConvection_N``."""

    if floor_area_m2 <= 0:
        raise ValueError("floor_area_m2 must be positive")
    if pipe_diameter_m <= 0:
        raise ValueError("pipe_diameter_m must be positive")
    if pipe_length_m <= 0:
        raise ValueError("pipe_length_m must be positive")
    if parallel_pipes <= 0:
        raise ValueError("parallel_pipes must be positive")
    if not pipe_temperatures_k:
        raise ValueError("pipe_temperatures_k must not be empty")
    count = len(pipe_temperatures_k)
    heat_flows: list[float] = []
    coefficients: list[float] = []
    alphas: list[float] = []
    area_factor = pi * pipe_diameter_m * pipe_length_m * parallel_pipes / floor_area_m2
    for temperature_k in pipe_temperatures_k:
        delta_t = temperature_k - air_temperature_k
        abs_delta = max(1e-9, abs(delta_t))
        if free_pipe:
            alpha = 1.28 * pipe_diameter_m ** (-0.25) * abs_delta**0.25
        else:
            alpha = 1.99 * abs_delta**0.32
        coefficient = alpha * area_factor
        heat_flows.append(floor_area_m2 / count * coefficient * delta_t)
        coefficients.append(coefficient)
        alphas.append(alpha)
    return PipeFreeConvectionNResult(
        heat_flows_w=tuple(heat_flows),
        total_heat_flow_w=sum(heat_flows),
        heat_exchange_coefficients_w_m2_k=tuple(coefficients),
        alpha_w_m2_pipe_k=tuple(alphas),
    )


@dataclass(frozen=True)
class SoilConductionParameters:
    floor_area_m2: float
    concrete_layers: int = 2
    soil_layers: int = 5
    concrete_conductivity_w_m_k: float = 1.7
    soil_conductivity_w_m_k: float = 0.85


@dataclass(frozen=True)
class SoilConductionGeometry:
    concrete_thickness_m: tuple[float, ...]
    soil_thickness_m: tuple[float, ...]
    concrete_conductance_w_k: tuple[float, ...]
    soil_conductance_w_k: tuple[float, ...]
    concrete_soil_conductance_w_k: float
    deep_soil_conductance_w_k: float


def soil_conduction_geometry(parameters: SoilConductionParameters) -> SoilConductionGeometry:
    """Layer thickness/conductance setup from ``Flows.HeatTransfer.SoilConduction``."""

    if parameters.floor_area_m2 <= 0:
        raise ValueError("floor_area_m2 must be positive")
    if parameters.concrete_layers < 0:
        raise ValueError("concrete_layers must be non-negative")
    if parameters.soil_layers <= 0:
        raise ValueError("soil_layers must be positive")
    if parameters.concrete_conductivity_w_m_k <= 0 or parameters.soil_conductivity_w_m_k <= 0:
        raise ValueError("thermal conductivities must be positive")

    area = parameters.floor_area_m2
    n_c = parameters.concrete_layers
    n_s = parameters.soil_layers
    lambda_c = parameters.concrete_conductivity_w_m_k
    lambda_s = parameters.soil_conductivity_w_m_k
    concrete_thickness: list[float] = []
    concrete_conductance: list[float] = []
    if n_c == 0:
        soil_first = 0.02
        concrete_soil = 0.0
    else:
        soil_first = 0.02 * 2 ** (n_c - 1)
        if n_c == 1:
            concrete_soil = lambda_c / 0.005 * area
        else:
            concrete_thickness = [0.02 * 2**j for j in range(n_c - 1)]
            concrete_conductance = [lambda_c / (thickness / 4 * 3) * area for thickness in concrete_thickness]
            concrete_soil = lambda_c / (concrete_thickness[-1] / 2) * area
    soil_thickness = [soil_first * 2**i for i in range(n_s)]
    if n_c == 0:
        first_soil_conductance = lambda_s / (soil_thickness[0] / 4 * 3) * area
    else:
        first_soil_conductance = lambda_s / (soil_thickness[0] / 2) * area
    soil_conductance = [first_soil_conductance]
    soil_conductance.extend(lambda_s / (thickness / 4 * 3) * area for thickness in soil_thickness[1:])
    deep_soil = lambda_s / (soil_thickness[-1] / 2) * area
    return SoilConductionGeometry(
        concrete_thickness_m=tuple(concrete_thickness),
        soil_thickness_m=tuple(soil_thickness),
        concrete_conductance_w_k=tuple(concrete_conductance),
        soil_conductance_w_k=tuple(soil_conductance),
        concrete_soil_conductance_w_k=concrete_soil,
        deep_soil_conductance_w_k=deep_soil,
    )


def soil_conduction_steady_heat_flow(
    *,
    parameters: SoilConductionParameters,
    floor_temperature_k: float,
    deep_soil_temperature_k: float,
) -> float:
    """Equivalent steady heat flow through the Modelica soil/concrete stack."""

    geometry = soil_conduction_geometry(parameters)
    conductances = list(geometry.concrete_conductance_w_k)
    if geometry.concrete_soil_conductance_w_k > 0:
        conductances.append(geometry.concrete_soil_conductance_w_k)
    conductances.extend(geometry.soil_conductance_w_k)
    conductances.append(geometry.deep_soil_conductance_w_k)
    resistance = sum(1.0 / conductance for conductance in conductances if conductance > 0)
    if resistance <= 0:
        raise ValueError("soil stack resistance must be positive")
    return (floor_temperature_k - deep_soil_temperature_k) / resistance


def free_ventilation_heat_flow(
    *,
    floor_area_m2: float,
    temperature_a_k: float,
    temperature_b_k: float,
    window_length_m: float,
    window_width_m: float,
    wind_speed_m_s: float,
    theta_l: float = 0.0,
    theta_w: float = 0.0,
    phi: float = 25 / 180 * 3.141592653589793,
    fr_window: float = 0.078,
    leakage_coefficient: float = 1.5e-4,
    thermal_screen: bool = False,
    top_air: bool = False,
) -> float:
    rates = natural_ventilation_rate_1(
        phi=phi,
        fr_window=fr_window,
        length_m=window_length_m,
        width_m=window_width_m,
        thermal_screen=thermal_screen,
        wind_speed_m_s=wind_speed_m_s,
        theta_l=theta_l,
        theta_w=theta_w,
        delta_t_k=temperature_a_k - temperature_b_k,
    )
    f_vent = rates.f_vent_top if top_air else rates.f_vent_air
    rho_air = DRY_AIR_DENSITY_KG_M3
    cp_air = AIR_SPECIFIC_HEAT_J_KG_K
    if thermal_screen and not top_air:
        heat_exchange_coefficient = 0.0
    else:
        heat_exchange_coefficient = rho_air * cp_air * (f_vent + max(0.25, wind_speed_m_s) * leakage_coefficient)
    return floor_area_m2 * heat_exchange_coefficient * (temperature_a_k - temperature_b_k)
