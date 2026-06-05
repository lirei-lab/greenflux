"""Calibrate GreenLight real-data parameters and evaluate a holdout split."""

from __future__ import annotations

import argparse

from greenflux.analysis.greenlight_validation import (
    calibrate_and_validate_greenlight,
    write_greenlight_calibration_split_report,
    write_greenlight_validation_outputs,
)
from greenflux.io import load_greenlight_raw_records


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installation", choices=("HPS", "LED"), default="HPS")
    parser.add_argument("--train-hours", type=float, default=24.0)
    parser.add_argument("--validation-hours", type=float, default=24.0)
    parser.add_argument("--output", default=None)
    args = parser.parse_args()

    hours = args.train_hours + args.validation_hours
    samples = int(hours * 3600.0 / 300.0) + 1
    records = load_greenlight_raw_records(installation=args.installation, limit=samples)
    result = calibrate_and_validate_greenlight(
        records,
        installation=args.installation,
        train_hours=args.train_hours,
        validation_hours=args.validation_hours,
    )

    output = args.output or f"outputs/calibration/greenlight_{args.installation.lower()}_{int(args.train_hours)}h_{int(args.validation_hours)}h"
    report = write_greenlight_calibration_split_report(result, output)
    write_greenlight_validation_outputs(result.train, f"{output}/train")
    write_greenlight_validation_outputs(result.validation, f"{output}/validation")

    print(f"report={report}")
    print(f"pipe_heat_transfer_multiplier={result.parameters.pipe_heat_transfer_multiplier:.3g}")
    print(f"effective_envelope_u_w_m2_k={result.parameters.effective_envelope_u_w_m2_k:.3g}")
    print(f"ventilation_opening_scale={result.parameters.ventilation_opening_scale:.3g}")
    print(f"co2_injection_duty_factor={result.parameters.co2_injection_duty_factor:.3g}")
    print(f"condensation_multiplier={result.parameters.condensation_multiplier:.3g}")
    for split_name, split in (("train", result.train), ("validation", result.validation)):
        print(f"{split_name}_assessment={split.assessment()}")
        for name, metrics in split.metrics.items():
            print(f"{split_name}_{name}: rmse={metrics.rmse:.3g}, mae={metrics.mae:.3g}, bias={metrics.bias:.3g}")


if __name__ == "__main__":
    main()
