"""Operational anomaly detection example.

Injects three anomalies into a forward greenhouse simulation and detects/classifies them
from model-vs-observed residuals + controller saturation. Ground truth is known (we inject
the fault), so detection is scored. Prints a confusion summary and writes JSON.

Anomalies:
  - sensor drift            : additive drift on one measured channel (plant unaffected)
  - equipment degradation   : boiler capacity loss (plant under-delivers, controller saturates)
  - ventilation over-exchange: roof opening amplified (stuck/leaky vent, over-cooling/drying)

Requires greenflux[simulation] (IVP).
"""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

from greenflux.analysis.anomaly.classify import classify_anomaly
from greenflux.analysis.anomaly.detectors import cusum_first_alarm
from greenflux.analysis.anomaly.faults import SensorDrift
from greenflux.analysis.anomaly.residuals import build_residuals
from greenflux.constants import celsius_to_kelvin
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
from greenflux.simulators.forward import ForwardRecord, simulate_forward
from greenflux.systems.greenhouse_unit import GreenhouseUnitState

PROJECT_PATH = Path("projects/greenlight_led_bleiswijk/project.json")
FORCING_SOURCE = "greenlight:LED"
DATA_ROOT = Path("data/raw")
OUTPUT_PATH = Path("outputs/anomaly/detect_operational_anomalies.json")

RATED_HEAT_W_M2 = 250.0
DT_S = 900.0
WINDOW_DAYS = 3.0
WINDOW_START_DAY = 80  # a mild, well-lit window so vents open (needed for the vent case)


def _heating_actuator(rated):
    return HeatingActuator(
        rated_capacity_w_m2=rated,
        efficiency=0.9,
        controller=PIControllerParameters(
            proportional_gain=150.0, integral_gain=0.25, output_max=rated
        ),
    )


def _initial_state():
    return GreenhouseUnitState(
        air_temperature_k=celsius_to_kelvin(18.0),
        vapour_pressure_pa=1200.0,
        co2_mg_m3=700.0,
        crop=StagedTomatoCropModel().initial_state(),
    )


def _run(unit, schedule, rated, start_s, stop_s):
    return simulate_forward(
        unit,
        input_schedule=schedule,
        setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(19.0)),
        heating_actuator=_heating_actuator(rated),
        initial_state=_initial_state(),
        start_s=start_s,
        stop_s=stop_s,
        dt_s=DT_S,
        solver="ivp",
    )


def _apply_sensor_drift(records, fault: SensorDrift, window_start_s):
    out = []
    for r in records:
        # window-relative time so the fault's start_hour is honoured
        offset = fault.offset_at(time_s=r.time_s - window_start_s)
        new_state = replace(r.state, **{fault.channel: getattr(r.state, fault.channel) + offset})
        out.append(
            ForwardRecord(time_s=r.time_s, state=new_state, actuator=r.actuator, inputs=r.inputs)
        )
    return tuple(out)


def _vent_schedule(base_schedule, day_opening):
    # A vent stuck open during daytime hours: over-cooling/drying that MODULATES with the
    # roof state (unlike a constant leak, which is indistinguishable from under-heating).
    def schedule(time_s, state):
        base = base_schedule(time_s, state)
        time_of_day_s = time_s % 86400.0
        roof = day_opening if 8 * 3600 <= time_of_day_s < 18 * 3600 else 0.0
        return replace(base, roof_opening=roof)

    return schedule


def main() -> int:
    project = load_project(PROJECT_PATH)
    weather = _resolve_forcing_source(FORCING_SOURCE, data_root=DATA_ROOT)
    if weather is None:
        print(f"Could not resolve weather forcing '{FORCING_SOURCE}'.")
        return 0
    unit = build_greenhouse_unit(project)
    t0 = weather.records[0].time_s
    start_s = t0 + WINDOW_START_DAY * 86400.0
    stop_s = start_s + WINDOW_DAYS * 86400.0

    base_schedule = greenhouse_unit_weather_input_schedule(
        weather, controls=GreenhouseUnitWeatherControls()
    )
    # Expected (nominal, healthy) trajectory.
    expected = _run(unit, base_schedule, RATED_HEAT_W_M2, start_s, stop_s).records

    scenarios = []
    scenarios.append(("none", expected))  # false-alarm check

    drift = SensorDrift(channel="air_temperature_k", rate_per_hour=0.5, start_hour=12.0)
    scenarios.append(("sensor_drift", _apply_sensor_drift(expected, drift, start_s)))

    degraded = _run(unit, base_schedule, RATED_HEAT_W_M2 * 0.35, start_s, stop_s).records
    scenarios.append(("equipment_degradation", degraded))

    leaky = _run(unit, _vent_schedule(base_schedule, 0.9), RATED_HEAT_W_M2, start_s, stop_s).records
    scenarios.append(("ventilation_overexchange", leaky))

    results = []
    for injected, observed in scenarios:
        bundle = build_residuals(expected=expected, observed=observed)
        diag = classify_anomaly(bundle)
        dominant = max(bundle.residual, key=lambda ch: bundle.channel_drift_magnitude(ch))
        alarm_idx = cusum_first_alarm(bundle.residual[dominant], slack=0.2, threshold=2.0)
        latency_h = (
            None if alarm_idx is None else bundle.times_s[alarm_idx] / 3600.0 - start_s / 3600.0
        )
        detected = (alarm_idx is not None) if injected != "none" else (alarm_idx is None)
        results.append(
            {
                "injected": injected,
                "classified": diag.anomaly_type,
                "subject": diag.subject,
                "confidence": diag.confidence,
                "correct": diag.anomaly_type == injected,
                "detected": detected,
                "latency_hours": latency_h,
                "dominant_channel": dominant,
                "observed_saturation": bundle.observed_saturation,
                "expected_saturation": bundle.expected_saturation,
            }
        )

    correct = sum(1 for r in results if r["correct"])
    print(f"Anomaly detection ({len(results)} scenarios)")
    for r in results:
        print(
            f"  injected={r['injected']:24s} -> classified={r['classified']:24s} "
            f"correct={r['correct']} latency_h={r['latency_hours']}"
        )
    print(f"Correctly classified: {correct}/{len(results)}")

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(results, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
