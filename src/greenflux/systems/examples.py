"""Executable Python versions of the Modelica examples.

The functions in this module are intentionally aggregate models. They reuse the
same weather/control resources and headline constants as the Modelica examples,
then compute coherent energy balances that can run while the detailed component
ports are still being implemented.
"""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from greenflux.components.air import AirState, GreenhouseAir, GreenhouseAirParameters
from greenflux.data import ModelicaTable, load_modelica_table
from greenflux.equations.psychrometrics import water_vapour_pressure
from greenflux.validation import ValidationIssue, validate_air_parameters, validate_air_state

RESOURCE_PACKAGE = "greenflux.resources.modelica_examples"


@dataclass(frozen=True)
class ExamplePaths:
    weather: str | Path = "10Dec-22Nov.txt"
    setpoints: str | Path = "SP_10Dec-22Nov.txt"
    screen_usable: str | Path = "SC_usable_10Dec-22Nov.txt"


@dataclass(frozen=True)
class GreenhouseExampleConfig:
    name: str
    floor_area_m2: float = 1.4e4
    base_height_m: float = 3.8
    screen_extra_height_m: float = 0.4
    lighting_power_w_m2: float = 100.0
    envelope_u_w_m2_k: float = 5.5
    screen_heat_loss_reduction: float = 0.35
    solar_heat_gain_fraction: float = 0.55
    screen_solar_reduction: float = 0.45
    heating_circuits: tuple[float, ...] = (0.7, 0.3)


@dataclass(frozen=True)
class GreenhouseExampleResult:
    name: str
    floor_area_m2: float
    duration_h: float
    heating_kwh_m2: float
    heating_kwh: float
    lighting_kwh_m2: float
    lighting_kwh: float
    peak_heating_w_m2: float
    final_air_temperature_k: float
    mean_abs_temperature_error_k: float
    dry_matter_harvest_mg_m2: float
    circuit_heating_kwh_m2: tuple[float, ...]
    interval_start_s: tuple[float, ...] = field(default_factory=tuple)
    interval_duration_s: tuple[float, ...] = field(default_factory=tuple)
    heating_power_w_m2: tuple[float, ...] = field(default_factory=tuple)
    lighting_power_w_m2: tuple[float, ...] = field(default_factory=tuple)
    validation_issues: tuple[ValidationIssue, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class GlobalSystemResult:
    name: str
    greenhouse: GreenhouseExampleResult
    gas_chp_kwh: float
    electric_chp_kwh: float
    thermal_chp_kwh: float
    electric_hp_kwh: float
    thermal_hp_kwh: float
    auxiliary_thermal_kwh: float
    electric_buy_kwh: float
    electric_sell_kwh: float
    cost_buy: float
    revenue_sell: float
    cost_gas: float
    validation_issues: tuple[ValidationIssue, ...] = field(default_factory=tuple)


def load_example_tables(paths: ExamplePaths = ExamplePaths()) -> tuple[ModelicaTable, ModelicaTable, ModelicaTable]:
    with ExitStack() as stack:
        weather = stack.enter_context(_example_path(paths.weather))
        setpoints = stack.enter_context(_example_path(paths.setpoints))
        screen_usable = stack.enter_context(_example_path(paths.screen_usable))
        return (
            load_modelica_table(weather),
            load_modelica_table(setpoints),
            load_modelica_table(screen_usable),
        )


@contextmanager
def _example_path(path: str | Path):
    candidate = Path(path)
    if candidate.exists():
        yield candidate
        return
    resource = resources.files(RESOURCE_PACKAGE).joinpath(candidate.name)
    with resources.as_file(resource) as resolved:
        yield resolved


def _screen_closure(*, usable: float, global_irradiance_w_m2: float, outside_c: float, setpoint_c: float) -> float:
    if usable < 0.5:
        return 0.0
    if global_irradiance_w_m2 < 35.0 or outside_c < setpoint_c - 8.0:
        return 1.0
    return 0.0


def _validate_weather_row(row: tuple[float, ...]) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    _, outside_c, rh_percent, pressure_pa, global_irradiance, wind_speed, *_ = row
    if outside_c < -40 or outside_c > 60:
        issues.append(ValidationIssue("T_out", "outside plausible weather range in degC", outside_c))
    if rh_percent < 0 or rh_percent > 100:
        issues.append(ValidationIssue("RH_out", "must be a percent in [0, 100]", rh_percent))
    if pressure_pa < 80_000 or pressure_pa > 120_000:
        issues.append(ValidationIssue("P_out", "outside plausible atmospheric pressure range", pressure_pa))
    if global_irradiance < 0:
        issues.append(ValidationIssue("I_glob", "must be non-negative", global_irradiance))
    if wind_speed < 0:
        issues.append(ValidationIssue("u_wind", "must be non-negative", wind_speed))
    return issues


def run_greenhouse_example(
    config: GreenhouseExampleConfig,
    paths: ExamplePaths = ExamplePaths(),
) -> GreenhouseExampleResult:
    """Run an aggregate equivalent of ``Greenhouse_1`` or ``Greenhouse_2``."""

    weather, setpoints, screen_usable = load_example_tables(paths)
    issues: list[ValidationIssue] = []
    initial_setpoint_c = setpoints.interpolate(weather.rows[0][0])[1]
    air_temperature_k = initial_setpoint_c + 273.15

    heating_j_m2 = 0.0
    lighting_j_m2 = 0.0
    abs_error_sum = 0.0
    error_weight_s = 0.0
    peak_heating_w_m2 = 0.0
    dry_matter_harvest_mg_m2 = 0.0
    interval_start_s: list[float] = []
    interval_duration_s: list[float] = []
    heating_profile_w_m2: list[float] = []
    lighting_profile_w_m2: list[float] = []

    for current, following in zip(weather.rows, weather.rows[1:]):
        time_s = current[0]
        dt_s = following[0] - current[0]
        issues.extend(_validate_weather_row(current))

        _, outside_c, rh_percent, _pressure_pa, global_irradiance, _wind_speed, *_rest = current
        on_off = current[9]
        setpoint_c = setpoints.interpolate(time_s)[1]
        screen_flag = screen_usable.interpolate(time_s)[1]
        screen = _screen_closure(
            usable=screen_flag,
            global_irradiance_w_m2=global_irradiance,
            outside_c=outside_c,
            setpoint_c=setpoint_c,
        )

        height_m = config.base_height_m + (1.0 - screen) * config.screen_extra_height_m
        parameters = GreenhouseAirParameters(floor_area_m2=config.floor_area_m2, height_m=height_m)
        issues.extend(validate_air_parameters(parameters))
        air = GreenhouseAir(parameters)

        target_k = setpoint_c + 273.15
        current_c = air_temperature_k - 273.15
        heat_loss_factor = 1.0 - screen * config.screen_heat_loss_reduction
        loss_w_m2 = config.envelope_u_w_m2_k * heat_loss_factor * max(0.0, current_c - outside_c)
        solar_gain_w_m2 = (
            config.solar_heat_gain_fraction
            * global_irradiance
            * (1.0 - screen * config.screen_solar_reduction)
        )
        lighting_w_m2 = config.lighting_power_w_m2 * max(0.0, min(1.0, on_off))
        lighting_air_w_m2 = 0.58 * lighting_w_m2
        storage_w_m2 = parameters.heat_capacity_j_k / config.floor_area_m2 * (target_k - air_temperature_k) / dt_s
        heating_w_m2 = max(0.0, storage_w_m2 + loss_w_m2 - solar_gain_w_m2 - lighting_air_w_m2)
        raw_net_w_m2 = heating_w_m2 - loss_w_m2 + solar_gain_w_m2 + lighting_air_w_m2
        ventilation_cooling_w_m2 = max(0.0, raw_net_w_m2 - storage_w_m2)
        net_w_m2 = raw_net_w_m2 - ventilation_cooling_w_m2

        air_temperature_k = air.step_temperature(
            air_temperature_k,
            dt_s,
            sensible_heat_flow_w=net_w_m2 * config.floor_area_m2,
        )
        indoor_rh_percent = min(85.0, max(45.0, rh_percent))
        vapour_pressure = water_vapour_pressure(air_temperature_k - 273.15, indoor_rh_percent)
        issues.extend(validate_air_state(AirState(temperature_k=air_temperature_k, vapour_pressure_pa=vapour_pressure)))

        heating_j_m2 += heating_w_m2 * dt_s
        lighting_j_m2 += lighting_w_m2 * dt_s
        peak_heating_w_m2 = max(peak_heating_w_m2, heating_w_m2)
        abs_error_sum += abs(air_temperature_k - target_k) * dt_s
        error_weight_s += dt_s
        dry_matter_harvest_mg_m2 += max(0.0, 0.00042 * (global_irradiance + 0.25 * lighting_w_m2) * dt_s)
        interval_start_s.append(time_s)
        interval_duration_s.append(dt_s)
        heating_profile_w_m2.append(heating_w_m2)
        lighting_profile_w_m2.append(lighting_w_m2)

    heating_kwh_m2 = heating_j_m2 / 3.6e6
    lighting_kwh_m2 = lighting_j_m2 / 3.6e6
    circuit_total = sum(config.heating_circuits)
    circuit_heating = tuple(heating_kwh_m2 * share / circuit_total for share in config.heating_circuits)

    return GreenhouseExampleResult(
        name=config.name,
        floor_area_m2=config.floor_area_m2,
        duration_h=(weather.rows[-1][0] - weather.rows[0][0]) / 3600.0,
        heating_kwh_m2=heating_kwh_m2,
        heating_kwh=heating_kwh_m2 * config.floor_area_m2,
        lighting_kwh_m2=lighting_kwh_m2,
        lighting_kwh=lighting_kwh_m2 * config.floor_area_m2,
        peak_heating_w_m2=peak_heating_w_m2,
        final_air_temperature_k=air_temperature_k,
        mean_abs_temperature_error_k=abs_error_sum / error_weight_s if error_weight_s else 0.0,
        dry_matter_harvest_mg_m2=dry_matter_harvest_mg_m2,
        circuit_heating_kwh_m2=circuit_heating,
        interval_start_s=tuple(interval_start_s),
        interval_duration_s=tuple(interval_duration_s),
        heating_power_w_m2=tuple(heating_profile_w_m2),
        lighting_power_w_m2=tuple(lighting_profile_w_m2),
        validation_issues=tuple(issues),
    )


def run_greenhouse_1(paths: ExamplePaths = ExamplePaths()) -> GreenhouseExampleResult:
    return run_greenhouse_example(
        GreenhouseExampleConfig(name="Greenhouse_1", heating_circuits=(0.68, 0.32)),
        paths,
    )


def run_greenhouse_2(paths: ExamplePaths = ExamplePaths()) -> GreenhouseExampleResult:
    return run_greenhouse_example(
        GreenhouseExampleConfig(name="Greenhouse_2", heating_circuits=(1.0,), envelope_u_w_m2_k=5.8),
        paths,
    )


def _global_system_from_greenhouse(
    *,
    name: str,
    greenhouse: GreenhouseExampleResult,
    chp_gas_power_w: float,
    chp_eta_el: float,
    chp_eta_th: float,
    hp_thermal_capacity_kw: float = 0.0,
    hp_cop: float = 3.5,
    pi_buy: float = 0.05,
    pi_sell: float = 0.0125,
    pi_gas: float = 0.0,
) -> GlobalSystemResult:
    issues: list[ValidationIssue] = []
    if chp_eta_el < 0 or chp_eta_th < 0 or chp_eta_el + chp_eta_th > 1.0:
        issues.append(ValidationIssue("chp_efficiency", "CHP efficiencies must be non-negative and sum to <= 1"))
    if hp_cop <= 1 and hp_thermal_capacity_kw > 0:
        issues.append(ValidationIssue("hp_cop", "heat-pump COP should be above 1 when enabled", hp_cop))

    max_chp_gas_kw = chp_gas_power_w / 1000.0
    max_chp_thermal_kw = max_chp_gas_kw * chp_eta_th
    gas_chp_kwh = 0.0
    electric_chp_kwh = 0.0
    thermal_chp_kwh = 0.0
    electric_hp_kwh = 0.0
    thermal_hp_kwh = 0.0
    auxiliary_thermal_kwh = 0.0
    electric_buy_kwh = 0.0
    electric_sell_kwh = 0.0

    for dt_s, heating_w_m2, lighting_w_m2 in zip(
        greenhouse.interval_duration_s,
        greenhouse.heating_power_w_m2,
        greenhouse.lighting_power_w_m2,
    ):
        dt_h = dt_s / 3600.0
        demand_kw = heating_w_m2 * greenhouse.floor_area_m2 / 1000.0
        lighting_kw = lighting_w_m2 * greenhouse.floor_area_m2 / 1000.0
        hp_thermal_kw = min(hp_thermal_capacity_kw, demand_kw)
        chp_thermal_kw = min(max_chp_thermal_kw, max(0.0, demand_kw - hp_thermal_kw))
        auxiliary_kw = max(0.0, demand_kw - hp_thermal_kw - chp_thermal_kw)

        hp_el_kw = hp_thermal_kw / hp_cop if hp_cop > 0 else 0.0
        chp_gas_kw = chp_thermal_kw / chp_eta_th if chp_eta_th > 0 else 0.0
        chp_el_kw = chp_gas_kw * chp_eta_el
        residual_el_kw = lighting_kw + hp_el_kw - chp_el_kw

        thermal_hp_kwh += hp_thermal_kw * dt_h
        auxiliary_thermal_kwh += auxiliary_kw * dt_h
        electric_hp_kwh += hp_el_kw * dt_h
        thermal_chp_kwh += chp_thermal_kw * dt_h
        gas_chp_kwh += chp_gas_kw * dt_h
        electric_chp_kwh += chp_el_kw * dt_h
        electric_buy_kwh += max(0.0, residual_el_kw) * dt_h
        electric_sell_kwh += max(0.0, -residual_el_kw) * dt_h

    return GlobalSystemResult(
        name=name,
        greenhouse=greenhouse,
        gas_chp_kwh=gas_chp_kwh,
        electric_chp_kwh=electric_chp_kwh,
        thermal_chp_kwh=thermal_chp_kwh,
        electric_hp_kwh=electric_hp_kwh,
        thermal_hp_kwh=thermal_hp_kwh,
        auxiliary_thermal_kwh=auxiliary_thermal_kwh,
        electric_buy_kwh=electric_buy_kwh,
        electric_sell_kwh=electric_sell_kwh,
        cost_buy=pi_buy * electric_buy_kwh,
        revenue_sell=pi_sell * electric_sell_kwh,
        cost_gas=pi_gas * gas_chp_kwh,
        validation_issues=tuple(issues),
    )


def run_global_system_1(paths: ExamplePaths = ExamplePaths()) -> GlobalSystemResult:
    greenhouse = run_greenhouse_1(paths)
    return _global_system_from_greenhouse(
        name="GlobalSystem_1",
        greenhouse=greenhouse,
        chp_gas_power_w=2_800_000.0,
        chp_eta_el=0.4,
        chp_eta_th=0.5,
        pi_buy=0.05,
        pi_sell=0.05 / 4.0,
    )


def run_global_system_2(paths: ExamplePaths = ExamplePaths()) -> GlobalSystemResult:
    greenhouse = run_greenhouse_2(paths)
    return _global_system_from_greenhouse(
        name="GlobalSystem_2",
        greenhouse=greenhouse,
        chp_gas_power_w=1_750_000.0,
        chp_eta_el=0.4,
        chp_eta_th=0.5,
        hp_thermal_capacity_kw=490.0,
        hp_cop=3.5,
        pi_buy=0.1415,
        pi_sell=0.0472,
        pi_gas=0.0355,
    )
