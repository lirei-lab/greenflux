"""Forward heating-mode validation against the measured GreenLight HPS replay.

Runs the closed-loop forward heating driver over 12 strided one-day windows of the
Bleiswijk HPS measured-replay dataset and PRINTS a comparison table against the
open-loop replay baseline (temperature tracking RMSE, delivered heat, fuel gas,
capacity saturation). This is a diagnostic harness: it only prints and writes
numbers, it does NOT assert any pass/fail bar — the coordinator interprets the
figures.
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

from greenflux.analysis.greenlight_periods import split_greenlight_records_into_periods
from greenflux.analysis.greenlight_validation import (
    GreenLightCalibrationParameters,
    _inputs_from_record,
    simulate_greenlight_open_loop,
)
from greenflux.constants import celsius_to_kelvin, kelvin_to_celsius
from greenflux.control import (
    HeatingActuator,
    MeasuredSetpoint,
    PIControllerParameters,
)
from greenflux.crop import StagedTomatoCropModel
from greenflux.io.calibration_data import load_greenlight_raw_records
from greenflux.projects.builder import _apply_profile_to_project, build_greenhouse_unit
from greenflux.projects.store import load_project
from greenflux.simulators.forward import simulate_forward
from greenflux.systems.greenhouse_unit import GreenhouseUnitState

INSTALLATION = "HPS"
PROJECT_PATH = Path("projects/greenlight_hps_bleiswijk/project.json")
DATA_ROOT = Path("data/raw/greenlight_led_hps")
PROFILE_NAME = "measured_replay_physical"
CO2_SETPOINT_GAIN = 0.03
OUTPUT_PATH = Path("outputs/forward/validate_forward_heating.json")
#: How often the controllers act. The first published run held each command for the whole 300 s
#: recording step, which limit-cycles at these gains; every window is now run both ways, so the
#: record keeps what that configuration measured beside what a regulating loop measures.
CONTROL_DT_S = 60.0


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


def _run_window(project, unit, profile, kw, window):
    window_records = [r for r in window if r.indoor_temperature_c is not None]
    if len(window_records) < 3:
        return None

    replay = simulate_greenlight_open_loop(
        window,
        installation=INSTALLATION,
        project=project,
        **kw,
        co2_setpoint_gain_mg_m2_s_per_ppm=CO2_SETPOINT_GAIN,
    )
    replay_t_rmse = replay.metrics["air_temperature_c"].rmse
    replay_heat_kwh = sum(
        replay.samples[k].heating_power_w_m2
        * (replay.samples[k].time_s - replay.samples[k - 1].time_s)
        / 3.6e6
        for k in range(1, len(replay.samples))
    )
    peak = max((s.heating_power_w_m2 for s in replay.samples), default=0.0)
    rated = max(1.0, peak * 1.2)

    actuator = HeatingActuator(
        rated_capacity_w_m2=rated,
        efficiency=0.9,
        controller=PIControllerParameters(
            proportional_gain=rated / 2.0,
            integral_gain=rated / 2.0 / 600.0,
            output_max=rated,
        ),
    )

    setpoint = MeasuredSetpoint.from_records(window_records)
    state0 = GreenhouseUnitState(
        air_temperature_k=celsius_to_kelvin(window_records[0].indoor_temperature_c),
        vapour_pressure_pa=1200.0,
        co2_mg_m3=700.0,
        crop=StagedTomatoCropModel().initial_state(),
    )
    schedule = _build_schedule(project, profile, window_records)

    def run(control_dt_s):
        return simulate_forward(
            unit,
            input_schedule=schedule,
            setpoint=setpoint,
            heating_actuator=actuator,
            initial_state=state0,
            start_s=window_records[0].time_s,
            stop_s=window_records[-1].time_s,
            dt_s=300.0,
            solver="ivp",
            control_dt_s=control_dt_s,
        )

    def tracking_rmse(result):
        errors = [
            (kelvin_to_celsius(fwd.state.air_temperature_k) - record.indoor_temperature_c) ** 2
            for record, fwd in zip(window_records, result.records)
        ]
        return statistics.mean(errors) ** 0.5

    def step_stdev(temperatures_c):
        # regulation quality: a tracking RMSE against a moving setpoint can look acceptable on a
        # loop that oscillates every interval, so the step-to-step variability is recorded as well
        steps = [b - a for a, b in zip(temperatures_c, temperatures_c[1:])]
        return statistics.pstdev(steps) if len(steps) > 1 else 0.0

    single = run(None)
    forward = run(CONTROL_DT_S)
    forward_t_rmse = tracking_rmse(forward)

    return {
        "replay_t_rmse": replay_t_rmse,
        "forward_t_rmse": forward_t_rmse,
        "replay_heat_kwh_m2": replay_heat_kwh,
        "forward_heat_kwh_m2": forward.ledger.heat_delivered_kwh_m2,
        "forward_gas_kwh_m2": forward.ledger.fuel_gas_kwh_m2,
        "heating_hours_at_capacity": forward.ledger.heating_hours_at_capacity,
        "saturated_step_count": forward.saturated_step_count,
        "rated_w_m2": rated,
        "control_dt_s": CONTROL_DT_S,
        "forward_step_stdev_k": step_stdev([kelvin_to_celsius(r.state.air_temperature_k) for r in forward.records]),
        "measured_step_stdev_k": step_stdev([r.indoor_temperature_c for r in window_records]),
        "single_step_t_rmse": tracking_rmse(single),
        "single_step_step_stdev_k": step_stdev([kelvin_to_celsius(r.state.air_temperature_k) for r in single.records]),
        "single_step_heat_kwh_m2": single.ledger.heat_delivered_kwh_m2,
        "single_step_gas_kwh_m2": single.ledger.fuel_gas_kwh_m2,
        "single_step_hours_at_capacity": single.ledger.heating_hours_at_capacity,
    }


def main() -> int:
    project = load_project(PROJECT_PATH)
    profile = project.calibration_profile(PROFILE_NAME)
    params = GreenLightCalibrationParameters(
        **{n: getattr(profile, n) for n in GreenLightCalibrationParameters.__dataclass_fields__}
    )
    kw = {n: getattr(params, n) for n in GreenLightCalibrationParameters.__dataclass_fields__}

    unit = build_greenhouse_unit(_apply_profile_to_project(project, profile))

    records = load_greenlight_raw_records(DATA_ROOT, installation=INSTALLATION, limit=None)
    windows = split_greenlight_records_into_periods(
        records, period_days=1.0, stride_days=8.0, max_periods=12
    )

    rows = []
    for window in windows:
        row = _run_window(project, unit, profile, kw, window)
        if row is not None:
            rows.append(row)

    if not rows:
        print("No usable windows (need >= 3 records with measured indoor temperature).")
        return 0

    avg_replay_t = statistics.mean(r["replay_t_rmse"] for r in rows)
    avg_forward_t = statistics.mean(r["forward_t_rmse"] for r in rows)
    avg_replay_heat = statistics.mean(r["replay_heat_kwh_m2"] for r in rows)
    avg_forward_heat = statistics.mean(r["forward_heat_kwh_m2"] for r in rows)
    avg_forward_gas = statistics.mean(r["forward_gas_kwh_m2"] for r in rows)
    avg_hours_cap = statistics.mean(r["heating_hours_at_capacity"] for r in rows)
    avg_saturated = statistics.mean(r["saturated_step_count"] for r in rows)

    print(f"Forward heating validation vs measured replay ({INSTALLATION}, {len(rows)} windows)")
    print(f"  replay T RMSE                 : {avg_replay_t:8.3f} degC")
    print(f"  forward T RMSE                : {avg_forward_t:8.3f} degC")
    print(f"  replay heat (kWh/m2, 1d)      : {avg_replay_heat:8.3f}")
    print(f"  forward heat (kWh/m2, 1d)     : {avg_forward_heat:8.3f}")
    print(f"  forward gas (kWh/m2, 1d)      : {avg_forward_gas:8.3f}")
    print(f"  forward gas (~200d season)    : {avg_forward_gas * 200:8.3f}")
    print(f"  avg hours at capacity         : {avg_hours_cap:8.3f}")
    print(f"  avg saturated steps           : {avg_saturated:8.3f}  (control intervals)")
    mean_of = lambda key: statistics.mean(r[key] for r in rows)  # noqa: E731
    print(f"  control interval              : {CONTROL_DT_S:8.0f} s")
    print(f"  T step stdev, measured        : {mean_of('measured_step_stdev_k'):8.3f} K")
    print(f"  T step stdev, forward         : {mean_of('forward_step_stdev_k'):8.3f} K")
    print("  --- single-step control (each command held for the 300 s step) ---")
    print(f"  T step stdev                  : {mean_of('single_step_step_stdev_k'):8.3f} K")
    print(f"  T RMSE                        : {mean_of('single_step_t_rmse'):8.3f} degC")
    print(f"  heat (kWh/m2, 1d)             : {mean_of('single_step_heat_kwh_m2'):8.3f}")
    print(f"  gas (kWh/m2, 1d)              : {mean_of('single_step_gas_kwh_m2'):8.3f}")
    print(f"  hours at capacity             : {mean_of('single_step_hours_at_capacity'):8.3f}")

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(rows, indent=2, sort_keys=True))

    return 0


if __name__ == "__main__":
    sys.exit(main())
