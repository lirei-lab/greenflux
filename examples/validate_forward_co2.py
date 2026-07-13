"""Forward CO2-dosing validation over a warm GreenLight HPS window.

Runs the closed-loop forward driver with the heating actuator, the staged
ventilation actuator (natural roof vents + forced fan) AND the closed-loop CO2
dosing actuator over a single warm one-day window of the Bleiswijk HPS
measured-replay dataset, using SYNTHETIC setpoints (heat to 18 degC, ventilate
above 24 degC, dehumidify above 85 % RH, enrich CO2 to 800 ppm by day / 420 ppm
by night).

This is a diagnostic harness: it only PRINTS and writes numbers, it does NOT
assert any pass/fail bar -- the coordinator interprets the figures. The IVP
solver is used because ventilation cooling is stiff and the fixed-step Euler is
unstable there.
"""

from __future__ import annotations

import dataclasses
import json
import statistics
import sys
from pathlib import Path

from greenflux.analysis.greenlight_periods import split_greenlight_records_into_periods
from greenflux.analysis.greenlight_validation import _inputs_from_record
from greenflux.constants import celsius_to_kelvin, co2_mg_m3_to_ppm, kelvin_to_celsius
from greenflux.control import (
    CO2Actuator,
    ConstantHumiditySetpoint,
    ConstantSetpoint,
    ConstantVentilationSetpoint,
    DayNightCO2Setpoint,
    HeatingActuator,
    PIControllerParameters,
    VentilationActuator,
)
from greenflux.crop import StagedTomatoCropModel
from greenflux.equipment.co2 import CO2Tank
from greenflux.io.calibration_data import load_greenlight_raw_records
from greenflux.projects.builder import _apply_profile_to_project, build_greenhouse_unit
from greenflux.projects.store import load_project
from greenflux.simulators.forward import simulate_forward
from greenflux.systems.greenhouse_unit import GreenhouseUnit, GreenhouseUnitState

INSTALLATION = "HPS"
PROJECT_PATH = Path("projects/greenlight_hps_bleiswijk/project.json")
DATA_ROOT = Path("data/raw/greenlight_led_hps")
PROFILE_NAME = "measured_replay_physical"
OUTPUT_PATH = Path("outputs/forward/validate_forward_co2.json")

# Synthetic setpoints and actuator sizing.
HEATING_SETPOINT_C = 18.0
VENTILATION_SETPOINT_C = 24.0
HUMIDITY_SETPOINT_PERCENT = 85.0
FORCED_VENTILATION_FLOW_M3_S = 5.0
FAN_SPECIFIC_POWER_W_PER_M3_S = 600.0
CO2_DAY_PPM = 800.0
CO2_NIGHT_PPM = 420.0
CO2_BAND_PPM = 100.0
DAY_START_S = 6 * 3600
DAY_END_S = 20 * 3600
DT_S = 300.0


def _build_schedule(project, profile, window_records):
    """ZOH base-forcing closure: selects the record at/just-before ``time_s``."""

    times = [record.time_s for record in window_records]

    def schedule(time_s, state):
        index = 0
        for i, record_time in enumerate(times):
            if record_time <= time_s:
                index = i
            else:
                break
        record = window_records[index]
        return _inputs_from_record(
            project,
            record,
            state,
            pipe_heat_transfer_multiplier=profile.pipe_heat_transfer_multiplier,
            ventilation_opening_scale=profile.ventilation_opening_scale,
            co2_injection_duty_factor=profile.co2_injection_duty_factor,
            co2_effective_signal=0.0,
            condensation_multiplier=1.0,
            humidity_control=None,
        )

    return schedule


def _window_mean_indoor_c(window):
    values = [r.indoor_temperature_c for r in window if r.indoor_temperature_c is not None]
    if not values:
        return None
    return statistics.mean(values)


def _select_warmest_window(windows):
    """Return (index, window) of the window with the highest mean indoor temperature."""

    best_index = None
    best_mean = None
    best_window = None
    for index, window in enumerate(windows):
        mean_c = _window_mean_indoor_c(window)
        if mean_c is None:
            continue
        if best_mean is None or mean_c > best_mean:
            best_index, best_mean, best_window = index, mean_c, window
    return best_index, best_window, best_mean


def main() -> int:
    project = load_project(PROJECT_PATH)
    profile = project.calibration_profile(PROFILE_NAME)

    # Build the unit with the physical profile, then give it a fan (the base
    # GreenhouseUnitParameters ships forced_ventilation_flow_m3_s=0.0).
    unit = build_greenhouse_unit(_apply_profile_to_project(project, profile))
    unit = GreenhouseUnit(
        parameters=dataclasses.replace(
            unit.parameters, forced_ventilation_flow_m3_s=FORCED_VENTILATION_FLOW_M3_S
        ),
        crop_model=unit.crop_model,
        solar_model=unit.solar_model,
    )

    records = load_greenlight_raw_records(DATA_ROOT, installation=INSTALLATION, limit=None)
    windows = split_greenlight_records_into_periods(
        records, period_days=1.0, stride_days=8.0, max_periods=12
    )

    window_index, window, window_mean_c = _select_warmest_window(windows)
    if window is None:
        print("No usable windows (need records with measured indoor temperature).")
        return 0

    window_records = [r for r in window if r.indoor_temperature_c is not None]
    if len(window_records) < 3:
        print("Warmest window has < 3 records with measured indoor temperature.")
        return 0

    heating = HeatingActuator(
        rated_capacity_w_m2=150.0,
        controller=PIControllerParameters(
            proportional_gain=75.0, integral_gain=0.2, output_max=150.0
        ),
    )
    ventilation = VentilationActuator(
        temperature_controller=PIControllerParameters(
            proportional_gain=1.0, integral_gain=0.02, output_max=2.0
        ),
        humidity_controller=PIControllerParameters(
            proportional_gain=0.1, integral_gain=0.0, output_max=2.0
        ),
        forced_ventilation_flow_m3_s=FORCED_VENTILATION_FLOW_M3_S,
        fan_specific_power_w_per_m3_s=FAN_SPECIFIC_POWER_W_PER_M3_S,
    )
    co2 = CO2Actuator(
        controller=PIControllerParameters(
            proportional_gain=0.02, integral_gain=0.0, output_max=1.0
        ),
        source=CO2Tank(capacity_mg_m2_s=1.0),
        ventilation_dose_reduction=1.0,
    )
    co2_setpoint = DayNightCO2Setpoint(day_ppm=CO2_DAY_PPM, night_ppm=CO2_NIGHT_PPM)

    state0 = GreenhouseUnitState(
        air_temperature_k=celsius_to_kelvin(window_records[0].indoor_temperature_c),
        vapour_pressure_pa=1200.0,
        co2_mg_m3=700.0,
        crop=StagedTomatoCropModel().initial_state(),
    )
    schedule = _build_schedule(project, profile, window_records)

    result = simulate_forward(
        unit,
        input_schedule=schedule,
        setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(HEATING_SETPOINT_C)),
        heating_actuator=heating,
        ventilation_actuator=ventilation,
        ventilation_setpoint=ConstantVentilationSetpoint(
            temperature_k=celsius_to_kelvin(VENTILATION_SETPOINT_C)
        ),
        humidity_setpoint=ConstantHumiditySetpoint(
            relative_humidity_percent=HUMIDITY_SETPOINT_PERCENT
        ),
        co2_actuator=co2,
        co2_setpoint=co2_setpoint,
        initial_state=state0,
        start_s=window_records[0].time_s,
        stop_s=window_records[-1].time_s,
        dt_s=DT_S,
        solver="ivp",
    )

    co2_ppm = [co2_mg_m3_to_ppm(r.state.co2_mg_m3) for r in result.records]

    # Daytime = time-of-day in [6h, 20h); use each record's own time_s.
    day_flags = [DAY_START_S <= (r.time_s % 86400) < DAY_END_S for r in result.records]
    day_in_band = [
        1
        for ppm, is_day in zip(co2_ppm, day_flags)
        if is_day and abs(ppm - CO2_DAY_PPM) <= CO2_BAND_PPM
    ]
    n_day = sum(1 for is_day in day_flags if is_day)
    day_in_band_fraction = (len(day_in_band) / n_day) if n_day else 0.0

    # Fallback / cross-check: fraction of ALL steps in the [700, 900] ppm band.
    all_in_band = [1 for ppm in co2_ppm if 700.0 <= ppm <= 900.0]
    all_in_band_fraction = (len(all_in_band) / len(co2_ppm)) if co2_ppm else 0.0

    summary = {
        "installation": INSTALLATION,
        "window_index": window_index,
        "window_mean_indoor_c": window_mean_c,
        "n_steps": len(co2_ppm),
        "n_daytime_steps": n_day,
        "co2_day_setpoint_ppm": CO2_DAY_PPM,
        "co2_night_setpoint_ppm": CO2_NIGHT_PPM,
        "day_in_band_fraction": day_in_band_fraction,
        "all_in_band_fraction_700_900": all_in_band_fraction,
        "co2_dosed_kg_m2": result.ledger.co2_dosed_kg_m2,
        "co2_source_fuel_kwh_m2": result.ledger.co2_source_fuel_kwh_m2,
        "co2_dosing_hours": result.ledger.co2_dosing_hours,
        "co2_ppm_min": min(co2_ppm),
        "co2_ppm_mean": statistics.mean(co2_ppm),
        "co2_ppm_max": max(co2_ppm),
        "co2_ppm_per_step": co2_ppm,
    }

    print(
        f"Forward CO2-dosing validation ({INSTALLATION}, "
        f"warmest window #{window_index}, mean indoor {window_mean_c:.2f} degC)"
    )
    print(
        f"  synthetic setpoints           : heat {HEATING_SETPOINT_C:.0f} / "
        f"vent {VENTILATION_SETPOINT_C:.0f} degC / RH<= {HUMIDITY_SETPOINT_PERCENT:.0f} % / "
        f"CO2 {CO2_DAY_PPM:.0f} day / {CO2_NIGHT_PPM:.0f} night ppm"
    )
    print(f"  steps (daytime)               : {summary['n_steps']:8d} ({n_day} day)")
    print(f"  daytime frac +/-100 of 800ppm : {day_in_band_fraction:8.3f}")
    print(f"  all-step frac in [700,900]ppm : {all_in_band_fraction:8.3f}")
    print(f"  CO2 dosed (kg/m2)             : {summary['co2_dosed_kg_m2']:8.3f}")
    print(f"  CO2 source fuel (kWh/m2)      : {summary['co2_source_fuel_kwh_m2']:8.3f}")
    print(f"  CO2 dosing (hours)            : {summary['co2_dosing_hours']:8.3f}")
    print(f"  CO2 ppm min                   : {summary['co2_ppm_min']:8.2f}")
    print(f"  CO2 ppm mean                  : {summary['co2_ppm_mean']:8.2f}")
    print(f"  CO2 ppm max                   : {summary['co2_ppm_max']:8.2f}")

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(summary, indent=2, sort_keys=True))

    return 0


if __name__ == "__main__":
    sys.exit(main())
