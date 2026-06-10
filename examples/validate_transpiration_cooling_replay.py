"""Confirmation gate: transpiration latent cooling on the calibrated replay.

The free-running A/B in ``examples/test_transpiration_cooling.py`` showed the
transpiration latent cooling term reduces the hot bias, but on the crude
project-case forcing path. This script runs the same A/B on the *calibrated*
GreenLight replay (the path that tracks measured data to within a few degrees),
holding every calibrated parameter fixed and only toggling
``crop.transpiration_sensible_fraction``. It reports whether the term improves or
regresses the well-tracked baseline, the real promotion gate.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from greenflux.analysis.greenlight_validation import (
    build_greenlight_project,
    choose_climate_parameters,
    choose_co2_injection_duty_factor,
    choose_condensation_multiplier,
    simulate_greenlight_open_loop,
)
from greenflux.io.calibration_data import load_greenlight_raw_records

VARIABLES = ("air_temperature_c", "relative_humidity_percent", "vapour_pressure_pa", "co2_ppm")


def _metrics_row(result: Any) -> dict[str, dict[str, float]]:
    return {
        name: {"rmse": result.metrics[name].rmse, "bias": result.metrics[name].bias}
        for name in VARIABLES
        if name in result.metrics
    }


def _run_installation(
    installation: str,
    *,
    data_root: Path,
    hours: float,
    calibration_hours: float,
    fractions: tuple[float, ...],
) -> dict[str, Any]:
    samples = int(hours * 3600.0 / 300.0) + 1
    records = load_greenlight_raw_records(data_root, installation=installation, limit=samples)
    calibration_samples = max(2, int(calibration_hours * 3600.0 / 300.0) + 1)
    calibration_records = records[:calibration_samples]

    pipe, envelope_u, vent = choose_climate_parameters(calibration_records, installation=installation)
    co2_duty = choose_co2_injection_duty_factor(
        calibration_records,
        installation=installation,
        pipe_heat_transfer_multiplier=pipe,
        effective_envelope_u_w_m2_k=envelope_u,
        ventilation_opening_scale=vent,
    )
    condensation = choose_condensation_multiplier(
        calibration_records,
        installation=installation,
        pipe_heat_transfer_multiplier=pipe,
        effective_envelope_u_w_m2_k=envelope_u,
        ventilation_opening_scale=vent,
        co2_injection_duty_factor=co2_duty,
    )
    base_project = build_greenlight_project(installation)

    sweep: list[dict[str, Any]] = []
    for fraction in fractions:
        project = replace(
            base_project,
            crop=replace(base_project.crop, transpiration_sensible_fraction=fraction),
        )
        result = simulate_greenlight_open_loop(
            records,
            installation=installation,
            project=project,
            pipe_heat_transfer_multiplier=pipe,
            effective_envelope_u_w_m2_k=envelope_u,
            ventilation_opening_scale=vent,
            co2_injection_duty_factor=co2_duty,
            condensation_multiplier=condensation,
        )
        sweep.append({"transpiration_sensible_fraction": fraction, "metrics": _metrics_row(result)})
    return {
        "installation": installation,
        "calibrated_parameters": {
            "pipe_heat_transfer_multiplier": pipe,
            "effective_envelope_u_w_m2_k": envelope_u,
            "ventilation_opening_scale": vent,
            "co2_injection_duty_factor": co2_duty,
            "condensation_multiplier": condensation,
        },
        "sweep": sweep,
    }


def _write_report(payload: dict[str, Any], path: Path) -> None:
    lines = ["# Transpiration Cooling on Calibrated Replay", ""]
    for block in payload["installations"]:
        lines.append(f"## {block['installation']}")
        lines.append("")
        lines.append("| fraction | Temp RMSE | Temp bias | RH RMSE | VP RMSE | CO2 RMSE |")
        lines.append("| ---: | ---: | ---: | ---: | ---: | ---: |")
        for row in block["sweep"]:
            metrics = row["metrics"]
            lines.append(
                f"| {row['transpiration_sensible_fraction']:.2f} "
                f"| {metrics['air_temperature_c']['rmse']:.3f} "
                f"| {metrics['air_temperature_c']['bias']:+.3f} "
                f"| {metrics['relative_humidity_percent']['rmse']:.2f} "
                f"| {metrics['vapour_pressure_pa']['rmse']:.1f} "
                f"| {metrics['co2_ppm']['rmse']:.1f} |"
            )
        lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Transpiration cooling A/B on calibrated GreenLight replay")
    parser.add_argument("--installation", action="append", default=None, help="HPS and/or LED; repeatable")
    parser.add_argument("--data-root", type=Path, default=Path("data/raw/greenlight_led_hps"))
    parser.add_argument("--hours", type=float, default=24.0)
    parser.add_argument("--calibration-hours", type=float, default=6.0)
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/diagnostics/transpiration_cooling_replay"))
    parser.add_argument("--fractions", default="0.0,0.5,1.0", help="comma-separated fractions to sweep")
    args = parser.parse_args()

    installations = args.installation or ["HPS", "LED"]
    fractions = tuple(float(value) for value in args.fractions.split(","))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "installations": [
            _run_installation(
                installation,
                data_root=args.data_root,
                hours=args.hours,
                calibration_hours=args.calibration_hours,
                fractions=fractions,
            )
            for installation in installations
        ],
    }
    json_path = args.output_dir / "transpiration_cooling_replay.json"
    report_path = args.output_dir / "transpiration_cooling_replay.md"
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_report(payload, report_path)
    print(f"json={json_path}")
    print(f"report={report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
