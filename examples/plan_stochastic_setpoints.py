"""Stochastic optimal planning example (macro crop management + contracts).

Plans weekly macro climate targets (temperature/degree-days, supplemental light, CO2)
to fulfil fixed delivery contracts at minimum expected cost under weather x gas-price
uncertainty, as a two-stage stochastic LP (cvxpy). The nonlinear forward simulator is
used only to (a) calibrate the macro coefficients and (b) validate that low-level
control realizes the plan on a representative period. Prints a summary and writes JSON.

Requires the optional extras: greenflux[simulation] (IVP) and greenflux[planning] (cvxpy).
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

import numpy as np

from greenflux.analysis.economics import CropContract
from greenflux.analysis.planning_surrogate import MacroObservation, fit_macro_coefficients
from greenflux.analysis.scenarios import aggregate_weather_to_periods, build_scenarios
from greenflux.analysis.stochastic_planning import PlanningInputs, solve_stochastic_plan
from greenflux.constants import celsius_to_kelvin, kelvin_to_celsius
from greenflux.control import HeatingActuator, PIControllerParameters
from greenflux.control.heating_setpoint import ConstantSetpoint
from greenflux.crop import StagedTomatoCropModel
from greenflux.projects.builder import (
    GreenhouseUnitWeatherControls,
    _resolve_forcing_source,
    build_greenhouse_unit,
    greenhouse_unit_weather_input_schedule,
)
from greenflux.projects.store import load_project
from greenflux.simulators.forward import simulate_forward
from greenflux.systems.greenhouse_unit import GreenhouseUnitState

PROJECT_PATH = Path("projects/greenlight_led_bleiswijk/project.json")
FORCING_SOURCE = "greenlight:LED"
DATA_ROOT = Path("data/raw")
OUTPUT_PATH = Path("outputs/planning/plan_stochastic_setpoints.json")

PERIOD_DAYS = 7.0
N_PERIODS = 12
BASE_TEMPERATURE_C = 10.0
BOILER_EFFICIENCY = 0.9
RATED_HEAT_W_M2 = 300.0
CALIB_DT_S = 900.0  # 15-min control interval keeps the calibration runs fast
LIGHT_W_TO_MOL_M2_DAY = 0.05  # supplemental-lamp W/m² -> mol PAR/m²/day (shared with the LP)

# Calibration runs: (heating setpoint °C, supplemental lamp W/m²). The temperature spread
# fits the gas/degree-day coefficient; the lamp spread fits the light coefficient.
CALIB_RUNS = ((16.0, 0.0), (18.0, 0.0), (20.0, 0.0), (22.0, 0.0), (18.0, 60.0), (18.0, 120.0))


def _degree_days(states, times_s, base_c):
    total = 0.0
    for i in range(1, len(states)):
        t_air = kelvin_to_celsius(states[i - 1].air_temperature_k)
        dt_days = (times_s[i] - times_s[i - 1]) / 86400.0
        total += max(t_air - base_c, 0.0) * dt_days
    return total


def _mean_air_temperature_c(states):
    return statistics.mean(kelvin_to_celsius(s.air_temperature_k) for s in states)


def _biomass_kg_m2(state) -> float:
    crop = state.crop
    fruit = float(np.sum(crop.fruit.fruit_biomass_mg_m2))
    total = crop.buffer_mg_m2 + crop.leaf_mg_m2 + crop.stem_mg_m2 + fruit + crop.harvested_mg_m2
    return total / 1e6  # mg/m² -> kg/m² (dry)


def _run_forward(unit, weather, setpoint_c, lamp_w, start_s, stop_s):
    actuator = HeatingActuator(
        rated_capacity_w_m2=RATED_HEAT_W_M2,
        efficiency=BOILER_EFFICIENCY,
        controller=PIControllerParameters(
            proportional_gain=150.0, integral_gain=0.25, output_max=RATED_HEAT_W_M2
        ),
    )
    schedule = greenhouse_unit_weather_input_schedule(
        weather, controls=GreenhouseUnitWeatherControls(lighting_power_w_m2=lamp_w)
    )
    state0 = GreenhouseUnitState(
        air_temperature_k=celsius_to_kelvin(setpoint_c),
        vapour_pressure_pa=1200.0,
        co2_mg_m3=700.0,
        crop=StagedTomatoCropModel().initial_state(),
    )
    return simulate_forward(
        unit,
        input_schedule=schedule,
        setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(setpoint_c)),
        heating_actuator=actuator,
        initial_state=state0,
        start_s=start_s,
        stop_s=stop_s,
        dt_s=CALIB_DT_S,
        solver="ivp",
    )


def main() -> int:
    project = load_project(PROJECT_PATH)
    weather = _resolve_forcing_source(FORCING_SOURCE, data_root=DATA_ROOT)
    if weather is None:
        print(f"Could not resolve weather forcing '{FORCING_SOURCE}' under {DATA_ROOT}.")
        return 0

    periods = aggregate_weather_to_periods(weather, period_days=PERIOD_DAYS)
    if len(periods) < N_PERIODS:
        print(f"Need >= {N_PERIODS} weekly periods; got {len(periods)}.")
        return 0
    periods = periods[:N_PERIODS]

    unit = build_greenhouse_unit(project)
    t0 = weather.records[0].time_s

    # Calibrate on the warmest week (least heating saturation -> cleanest degree-day spread).
    warm_index = max(range(len(periods)), key=lambda i: periods[i].mean_outdoor_temperature_c)
    calib_start = t0 + warm_index * PERIOD_DAYS * 86400.0
    calib_stop = calib_start + PERIOD_DAYS * 86400.0
    calib_solar_dli = periods[warm_index].solar_light_sum_mol_m2_day

    observations = []
    for setpoint_c, lamp_w in CALIB_RUNS:
        result = _run_forward(unit, weather, setpoint_c, lamp_w, calib_start, calib_stop)
        states = result.states()
        realized_mean_t = _mean_air_temperature_c(states)
        outdoor_mean = periods[warm_index].mean_outdoor_temperature_c
        observations.append(
            MacroObservation(
                target_temperature_c=realized_mean_t,  # realized -> robust to saturation
                outdoor_temperature_c=outdoor_mean,
                light_sum_mol_m2_day=calib_solar_dli + LIGHT_W_TO_MOL_M2_DAY * lamp_w,
                co2_ppm_above_ambient=0.0,
                days=PERIOD_DAYS,
                gas_kwh_m2=result.ledger.fuel_gas_kwh_m2,
                biomass_gain_kg_m2=_biomass_kg_m2(states[-1]) - _biomass_kg_m2(states[0]),
            )
        )
    coeffs = fit_macro_coefficients(observations, boiler_efficiency=BOILER_EFFICIENCY)

    scenarios = build_scenarios(
        periods,
        temperature_offsets_c=(-3.0, 0.0, 3.0),
        solar_scales=(1.0,),
        gas_prices_per_kwh=(0.04, 0.08),
        seed=7,
    )
    # A fixed delivery contract: a dry-biomass target due at the horizon end.
    contracts = (
        CropContract(
            quantity_kg_m2=1.5,
            due_period=N_PERIODS,
            price_per_kg=3.0,
            shortfall_penalty_per_kg=6.0,
        ),
    )
    inputs = PlanningInputs(
        n_periods=N_PERIODS,
        period_days=PERIOD_DAYS,
        base_temperature_c=BASE_TEMPERATURE_C,
        min_temperature_c=16.0,
        max_temperature_c=24.0,
        max_light_w_m2=120.0,
        light_w_to_mol_m2_day=LIGHT_W_TO_MOL_M2_DAY,
        max_co2_ppm=400.0,
        electricity_price_per_kwh=0.20,
        co2_price_per_kg=0.10,
        spot_price_per_kg=1.0,
        boiler_efficiency=BOILER_EFFICIENCY,
        light_kwh_per_w=0.024,
        co2_kg_per_ppm=1e-4,
        cdd_required_per_contract={
            N_PERIODS: 0.6 * (18.0 - BASE_TEMPERATURE_C) * PERIOD_DAYS * N_PERIODS
        },
        coefficients=coeffs,
        scenarios=scenarios,
        contracts=contracts,
    )
    plan = solve_stochastic_plan(inputs)

    # Validate: run the planned period-0 temperature (as the heating setpoint) through the
    # simulator. "The low-level control follows." Two separate checks, kept distinct:
    #  (1) gas-per-degree-day coefficient: predict gas at the *realized* degree-days and
    #      compare to the simulator's gas -> tests the fitted coefficient alone.
    #  (2) planning vs realized degree-days: the plan assumes indoor air = the setpoint,
    #      but solar gain drives it warmer, so realized degree-days exceed the estimate.
    #      This gap is the surrogate's structural assumption, reported (not hidden).
    planned_t0 = plan.temperature_c[0] if plan.temperature_c else 18.0
    val = _run_forward(unit, weather, planned_t0, 0.0, calib_start, calib_stop)
    dd_sim = _degree_days(val.states(), val.times_s, BASE_TEMPERATURE_C)
    gas_sim = val.ledger.fuel_gas_kwh_m2
    dd_plan = max(planned_t0 - periods[warm_index].mean_outdoor_temperature_c, 0.0) * PERIOD_DAYS
    gas_macro_at_realized_dd = coeffs.gas_kwh_per_degreeday_m2 * dd_sim

    report = {
        "status": plan.status,
        "expected_margin": plan.expected_margin,
        "plan_temperature_c": list(plan.temperature_c),
        "plan_light_w_m2": list(plan.light_w_m2),
        "plan_co2_ppm": list(plan.co2_ppm),
        "coefficients": {
            "gas_kwh_per_degreeday_m2": coeffs.gas_kwh_per_degreeday_m2,
            "biomass_kg_per_light_mol": coeffs.biomass_kg_per_light_mol,
            "biomass_kg_per_co2_ppm": coeffs.biomass_kg_per_co2_ppm,
        },
        "validation": {
            "planned_period0_temperature_c": planned_t0,
            "gas_coefficient_check": {
                "gas_macro_at_realized_dd_kwh_m2": gas_macro_at_realized_dd,
                "gas_simulator_kwh_m2": gas_sim,
            },
            "degree_day_assumption_gap": {
                "degree_days_planned_setpoint_basis": dd_plan,
                "degree_days_simulator_realized": dd_sim,
            },
        },
        "notes": [
            "CO2 was held at ambient during calibration, so biomass_kg_per_co2_ppm ~ 0 "
            "(the CO2 lever carries no fitted benefit here); vary interior CO2 in the "
            "calibration runs to activate it.",
            "Production is short-cycle dry biomass gain, not harvested fruit.",
            "The plan treats the temperature decision as the heating setpoint; solar gain "
            "makes realized indoor degree-days exceed the setpoint-basis estimate. In this "
            "cold-but-lit LED season the crop meets its thermal-time target near the minimum "
            "setpoint, so the optimal plan sits at the temperature floor.",
        ],
    }

    print(f"Stochastic plan status         : {plan.status}")
    print(f"Expected margin (curr/m2)      : {plan.expected_margin:8.4f}")
    print(f"Plan temperature (degC)        : {[round(t, 2) for t in plan.temperature_c]}")
    print(f"Plan light (W/m2)              : {[round(x, 1) for x in plan.light_w_m2]}")
    print(f"Macro coeffs (gas/dd, bio/light, bio/co2): "
          f"{coeffs.gas_kwh_per_degreeday_m2:.4f}, "
          f"{coeffs.biomass_kg_per_light_mol:.5f}, {coeffs.biomass_kg_per_co2_ppm:.6f}")
    print(f"Gas coeff check (macro@realized-dd vs sim): "
          f"{gas_macro_at_realized_dd:.3f} vs {gas_sim:.3f} kWh/m2")
    print(f"Degree-days planned-basis vs realized     : {dd_plan:.1f} vs {dd_sim:.1f}")

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
