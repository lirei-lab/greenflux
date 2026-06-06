"""Calibrate GreenLight measured replay from raw real-data records."""

from __future__ import annotations

import argparse
from pathlib import Path

from greenflux.analysis.greenlight_validation import (
    calibrate_greenlight_environment,
    calibrate_greenlight_replay,
    write_greenlight_replay_calibration_outputs,
)
from greenflux.io.calibration_data import load_greenlight_raw_records


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installation", choices=("HPS", "LED"), default="HPS")
    parser.add_argument("--limit", type=int, default=289, help="maximum raw records to load; 289 is about 24 h at 5 min")
    parser.add_argument("--data-root", default="data/raw/greenlight_led_hps")
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--strategy", choices=("environment", "sequential"), default="environment")
    parser.add_argument("--no-scipy", action="store_true", help="disable SciPy continuous refinement")
    parser.add_argument("--scipy-max-evaluations", type=int, default=300)
    args = parser.parse_args()

    records = load_greenlight_raw_records(args.data_root, installation=args.installation, limit=args.limit)
    if args.strategy == "environment":
        result = calibrate_greenlight_environment(
            records,
            installation=args.installation,
            use_scipy=not args.no_scipy,
            scipy_max_evaluations=args.scipy_max_evaluations,
        )
    else:
        result = calibrate_greenlight_replay(records, installation=args.installation)
    output_dir = Path(args.output_dir or f"outputs/calibration/greenlight_{args.installation.lower()}_replay")
    parameters_path, report_path, csv_path = write_greenlight_replay_calibration_outputs(result, output_dir)

    print(f"installation={result.installation}")
    print(f"score={result.score:.4g}")
    print(f"valid_record_count={result.valid_record_count}")
    print(f"dropped_record_count={result.dropped_record_count}")
    print(f"pipe_heat_transfer_multiplier={result.parameters.pipe_heat_transfer_multiplier:.3g}")
    print(f"effective_envelope_u_w_m2_k={result.parameters.effective_envelope_u_w_m2_k:.3g}")
    print(f"ventilation_opening_scale={result.parameters.ventilation_opening_scale:.3g}")
    print(f"vent_area_multiplier={result.parameters.vent_area_multiplier:.3g}")
    print(f"vent_discharge_coefficient={result.parameters.vent_discharge_coefficient:.3g}")
    print(f"vent_flow_resistance_coefficient={result.parameters.vent_flow_resistance_coefficient:.3g}")
    print(f"co2_capacity_multiplier={result.parameters.co2_capacity_multiplier:.3g}")
    print(f"co2_ventilation_loss_multiplier={result.parameters.co2_ventilation_loss_multiplier:.3g}")
    print(f"co2_injection_timing_blend={result.parameters.co2_injection_timing_blend:.3g}")
    print(f"co2_pulse_gain={result.parameters.co2_pulse_gain:.3g}")
    print(f"co2_pulse_time_constant_s={result.parameters.co2_pulse_time_constant_s:.3g}")
    print(f"co2_local_volume_fraction={result.parameters.co2_local_volume_fraction:.3g}")
    print(f"co2_local_exchange_rate_s={result.parameters.co2_local_exchange_rate_s:.3g}")
    print(f"co2_local_injection_capture_fraction={result.parameters.co2_local_injection_capture_fraction:.3g}")
    print(f"co2_sensor_global_weight={result.parameters.co2_sensor_global_weight:.3g}")
    print(f"dynamic_condensation_enabled={result.parameters.dynamic_condensation_enabled}")
    print(f"cover_condensation_area_fraction={result.parameters.cover_condensation_area_fraction:.3g}")
    print(f"cover_condensation_air_temperature_weight={result.parameters.cover_condensation_air_temperature_weight:.3g}")
    print(f"cover_condensation_time_constant_s={result.parameters.cover_condensation_time_constant_s:.3g}")
    print(
        "cover_condensation_heat_exchange_base_w_m2_k="
        f"{result.parameters.cover_condensation_heat_exchange_base_w_m2_k:.3g}"
    )
    print(
        "cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s="
        f"{result.parameters.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s:.3g}"
    )
    print(f"co2_injection_duty_factor={result.parameters.co2_injection_duty_factor:.3g}")
    print(f"condensation_multiplier={result.parameters.condensation_multiplier:.3g}")
    print(f"parameters_json={parameters_path}")
    print(f"report={report_path}")
    print(f"validation_csv={csv_path}")


if __name__ == "__main__":
    main()
