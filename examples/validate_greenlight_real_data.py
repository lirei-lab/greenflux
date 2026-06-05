"""Validate a real GreenLight greenhouse compartment against measured data."""

from __future__ import annotations

import argparse

from greenflux.analysis.greenlight_validation import (
    choose_climate_parameters,
    choose_co2_injection_duty_factor,
    choose_condensation_multiplier,
    simulate_greenlight_open_loop,
    write_greenlight_validation_outputs,
)
from greenflux.io import load_greenlight_raw_records


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installation", choices=("HPS", "LED"), default="HPS")
    parser.add_argument("--hours", type=float, default=24.0)
    parser.add_argument("--calibration-hours", type=float, default=6.0)
    parser.add_argument("--pipe-heat-multiplier", type=float, default=None)
    parser.add_argument("--effective-envelope-u", type=float, default=None)
    parser.add_argument("--ventilation-opening-scale", type=float, default=None)
    parser.add_argument("--co2-duty-factor", type=float, default=None)
    parser.add_argument("--condensation-multiplier", type=float, default=None)
    parser.add_argument("--output", default=None)
    args = parser.parse_args()

    samples = int(args.hours * 3600.0 / 300.0) + 1
    records = load_greenlight_raw_records(installation=args.installation, limit=samples)
    calibration_samples = max(2, int(args.calibration_hours * 3600.0 / 300.0) + 1)
    calibration_records = records[:calibration_samples]
    calibrated_pipe, calibrated_u, calibrated_vent = choose_climate_parameters(calibration_records, installation=args.installation)
    pipe_heat_multiplier = args.pipe_heat_multiplier if args.pipe_heat_multiplier is not None else calibrated_pipe
    effective_envelope_u = args.effective_envelope_u if args.effective_envelope_u is not None else calibrated_u
    ventilation_opening_scale = args.ventilation_opening_scale if args.ventilation_opening_scale is not None else calibrated_vent
    if args.co2_duty_factor is None:
        co2_duty_factor = choose_co2_injection_duty_factor(
            calibration_records,
            installation=args.installation,
            pipe_heat_transfer_multiplier=pipe_heat_multiplier,
            effective_envelope_u_w_m2_k=effective_envelope_u,
            ventilation_opening_scale=ventilation_opening_scale,
        )
    else:
        co2_duty_factor = args.co2_duty_factor
    if args.condensation_multiplier is None:
        condensation_multiplier = choose_condensation_multiplier(
            calibration_records,
            installation=args.installation,
            pipe_heat_transfer_multiplier=pipe_heat_multiplier,
            effective_envelope_u_w_m2_k=effective_envelope_u,
            ventilation_opening_scale=ventilation_opening_scale,
            co2_injection_duty_factor=co2_duty_factor,
        )
    else:
        condensation_multiplier = args.condensation_multiplier

    result = simulate_greenlight_open_loop(
        records,
        installation=args.installation,
        pipe_heat_transfer_multiplier=pipe_heat_multiplier,
        effective_envelope_u_w_m2_k=effective_envelope_u,
        ventilation_opening_scale=ventilation_opening_scale,
        co2_injection_duty_factor=co2_duty_factor,
        condensation_multiplier=condensation_multiplier,
    )
    output = args.output or f"outputs/validation/greenlight_{args.installation.lower()}_{int(args.hours)}h"
    csv_path, report_path = write_greenlight_validation_outputs(result, output)

    print(f"assessment={result.assessment()}")
    print(f"pipe_heat_transfer_multiplier={result.pipe_heat_transfer_multiplier:.3g}")
    print(f"effective_envelope_u_w_m2_k={result.effective_envelope_u_w_m2_k:.3g}")
    print(f"ventilation_opening_scale={result.ventilation_opening_scale:.3g}")
    print(f"co2_injection_duty_factor={result.co2_injection_duty_factor:.3g}")
    print(f"condensation_multiplier={result.condensation_multiplier:.3g}")
    for name, metrics in result.metrics.items():
        print(f"{name}: rmse={metrics.rmse:.3g}, mae={metrics.mae:.3g}, bias={metrics.bias:.3g}")
    print(f"timeseries={csv_path}")
    print(f"report={report_path}")


if __name__ == "__main__":
    main()
