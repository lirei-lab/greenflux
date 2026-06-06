"""Replay GreenLight data with an external humidity-control schedule."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from greenflux.analysis.greenlight_validation import (
    GreenLightCalibrationParameters,
    load_greenlight_humidity_control_schedule,
    simulate_greenlight_open_loop,
    write_greenlight_validation_outputs,
)
from greenflux.io.calibration_data import load_greenlight_raw_records


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installation", choices=("HPS", "LED"), default="HPS")
    parser.add_argument("--data-root", default="data/raw/greenlight_led_hps")
    parser.add_argument("--parameters", type=Path, required=True, help="Replay parameters JSON from calibration")
    parser.add_argument("--schedule", type=Path, required=True, help="humidity_control_inference.csv or compatible CSV")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--dehumidifier-capacity", type=float, default=5.0e-6)
    parser.add_argument("--fogging-capacity", type=float, default=5.0e-6)
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()

    installation = args.installation.upper()
    parameters = _load_parameters(args.parameters)
    schedule = load_greenlight_humidity_control_schedule(args.schedule)
    records = load_greenlight_raw_records(args.data_root, installation=installation, limit=args.limit)
    baseline = simulate_greenlight_open_loop(
        records,
        installation=installation,
        **_parameters_kwargs(parameters),
    )
    humidity_informed = simulate_greenlight_open_loop(
        records,
        installation=installation,
        humidity_control_schedule=schedule,
        dehumidifier_capacity_kg_m2_s=args.dehumidifier_capacity,
        fogging_capacity_kg_m2_s=args.fogging_capacity,
        **_parameters_kwargs(parameters),
    )

    output_dir = args.output_dir or Path(f"outputs/validation/greenlight_{installation.lower()}_humidity_informed_replay")
    baseline_csv, baseline_report = write_greenlight_validation_outputs(baseline, output_dir / "baseline")
    informed_csv, informed_report = write_greenlight_validation_outputs(humidity_informed, output_dir / "humidity_informed")
    summary_path = output_dir / "humidity_informed_summary.json"
    summary = _summary_payload(baseline, humidity_informed)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    print(f"installation={installation}")
    print(f"records={len(records)}")
    print(f"schedule_commands={len(schedule)}")
    for name in ("relative_humidity_percent", "vapour_pressure_pa", "air_temperature_c", "co2_ppm"):
        before = baseline.metrics[name].rmse
        after = humidity_informed.metrics[name].rmse
        print(f"{name}: baseline_rmse={before:.3g}, humidity_informed_rmse={after:.3g}, delta={after - before:.3g}")
    print(f"baseline_csv={baseline_csv}")
    print(f"baseline_report={baseline_report}")
    print(f"humidity_informed_csv={informed_csv}")
    print(f"humidity_informed_report={informed_report}")
    print(f"summary={summary_path}")


def _load_parameters(path: Path) -> GreenLightCalibrationParameters:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return GreenLightCalibrationParameters(**payload["parameters"])


def _parameters_kwargs(parameters: GreenLightCalibrationParameters) -> dict[str, float | bool]:
    return {
        "pipe_heat_transfer_multiplier": parameters.pipe_heat_transfer_multiplier,
        "effective_envelope_u_w_m2_k": parameters.effective_envelope_u_w_m2_k,
        "ventilation_opening_scale": parameters.ventilation_opening_scale,
        "vent_area_multiplier": parameters.vent_area_multiplier,
        "vent_discharge_coefficient": parameters.vent_discharge_coefficient,
        "vent_flow_resistance_coefficient": parameters.vent_flow_resistance_coefficient,
        "co2_capacity_multiplier": parameters.co2_capacity_multiplier,
        "co2_ventilation_loss_multiplier": parameters.co2_ventilation_loss_multiplier,
        "co2_injection_timing_blend": parameters.co2_injection_timing_blend,
        "co2_pulse_gain": parameters.co2_pulse_gain,
        "co2_pulse_time_constant_s": parameters.co2_pulse_time_constant_s,
        "co2_local_volume_fraction": parameters.co2_local_volume_fraction,
        "co2_local_exchange_rate_s": parameters.co2_local_exchange_rate_s,
        "co2_local_injection_capture_fraction": parameters.co2_local_injection_capture_fraction,
        "co2_sensor_global_weight": parameters.co2_sensor_global_weight,
        "dynamic_condensation_enabled": parameters.dynamic_condensation_enabled,
        "cover_condensation_area_fraction": parameters.cover_condensation_area_fraction,
        "cover_condensation_air_temperature_weight": parameters.cover_condensation_air_temperature_weight,
        "cover_condensation_time_constant_s": parameters.cover_condensation_time_constant_s,
        "cover_condensation_heat_exchange_base_w_m2_k": parameters.cover_condensation_heat_exchange_base_w_m2_k,
        "cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s": (
            parameters.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s
        ),
        "co2_injection_duty_factor": parameters.co2_injection_duty_factor,
        "condensation_multiplier": parameters.condensation_multiplier,
    }


def _summary_payload(baseline, humidity_informed) -> dict[str, object]:
    return {
        "baseline": _metrics_payload(baseline),
        "humidity_informed": _metrics_payload(humidity_informed),
        "delta_rmse": {
            name: humidity_informed.metrics[name].rmse - baseline.metrics[name].rmse
            for name in baseline.metrics
        },
    }


def _metrics_payload(result) -> dict[str, object]:
    residual = result.residual_summary()
    return {
        "assessment": result.assessment(),
        "metrics": {
            name: {
                "rmse": metrics.rmse,
                "mae": metrics.mae,
                "bias": metrics.bias,
            }
            for name, metrics in result.metrics.items()
        },
        "residual_rms": {
            "heat_correction_w_m2": residual.heat_correction_w_m2.rms,
            "vapour_source_kg_m2_s": residual.vapour_source_kg_m2_s.rms,
            "co2_source_mg_m2_s": residual.co2_source_mg_m2_s.rms,
        },
    }


if __name__ == "__main__":
    main()
