"""Joint recalibration gate for crop-transpiration latent cooling.

The calibrated-replay A/B showed that turning on ``transpiration_sensible_fraction``
regresses temperature because the existing calibration already absorbed the
missing sink into the other heat parameters. The fair question is therefore:
re-fit those heat parameters *with the term active* and check whether the
physically-explicit model matches or beats the implicitly-compensated baseline.

This re-runs the same grid search the project calibration uses (identical
candidate grids and physical bounds), but drives every trial simulation with a
project that has the transpiration term enabled. It calibrates on an early window
and reports metrics on the full window, for both fraction 0 (baseline) and the
requested fraction, so the comparison is apples-to-apples.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from greenflux.analysis.greenlight_validation import build_greenlight_project, simulate_greenlight_open_loop
from greenflux.io.calibration_data import CalibrationClimateRecord, load_greenlight_raw_records
from greenflux.projects.schema import GreenhouseProject

VARIABLES = ("air_temperature_c", "relative_humidity_percent", "vapour_pressure_pa", "co2_ppm")

PIPE_CANDIDATES = (1.0, 1.5, 2.0, 2.5, 3.0)
U_CANDIDATES = (1.5, 2.0, 2.5, 3.0, 4.0, 5.5)
VENT_CANDIDATES = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5)
DUTY_CANDIDATES = (0.0, 0.05, 0.1, 0.2, 0.35, 0.5, 0.75, 1.0)
CONDENSATION_CANDIDATES = (0.0, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0)


def _project_for_fraction(installation: str, fraction: float) -> GreenhouseProject:
    base = build_greenlight_project(installation)
    return replace(base, crop=replace(base.crop, transpiration_sensible_fraction=fraction))


def _simulate(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str,
    project: GreenhouseProject,
    pipe: float,
    envelope_u: float,
    vent: float,
    duty: float,
    condensation: float,
) -> Any:
    return simulate_greenlight_open_loop(
        records,
        installation=installation,
        project=project,
        pipe_heat_transfer_multiplier=pipe,
        effective_envelope_u_w_m2_k=envelope_u,
        ventilation_opening_scale=vent,
        co2_injection_duty_factor=duty,
        condensation_multiplier=condensation,
    )


def _climate_score(metrics: dict[str, Any]) -> float:
    return (
        metrics["air_temperature_c"].rmse / 5.0
        + metrics["relative_humidity_percent"].rmse / 20.0
        + metrics["co2_ppm"].rmse / 350.0
    )


def _calibrate(
    calibration_records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str,
    project: GreenhouseProject,
) -> dict[str, float]:
    """Replicate the project climate/co2/condensation grid with a given project."""

    best = min(
        (
            (
                _climate_score(
                    _simulate(
                        calibration_records,
                        installation=installation,
                        project=project,
                        pipe=pipe,
                        envelope_u=envelope_u,
                        vent=vent,
                        duty=0.0,
                        condensation=0.0,
                    ).metrics
                ),
                pipe,
                envelope_u,
                vent,
            )
            for pipe in PIPE_CANDIDATES
            for envelope_u in U_CANDIDATES
            for vent in VENT_CANDIDATES
        )
    )
    _score, pipe, envelope_u, vent = best
    duty = min(
        (
            (
                _simulate(
                    calibration_records,
                    installation=installation,
                    project=project,
                    pipe=pipe,
                    envelope_u=envelope_u,
                    vent=vent,
                    duty=candidate,
                    condensation=0.0,
                ).metrics["co2_ppm"].rmse,
                candidate,
            )
            for candidate in DUTY_CANDIDATES
        )
    )[1]
    condensation = min(
        (
            (
                _simulate(
                    calibration_records,
                    installation=installation,
                    project=project,
                    pipe=pipe,
                    envelope_u=envelope_u,
                    vent=vent,
                    duty=duty,
                    condensation=candidate,
                ).metrics["relative_humidity_percent"].rmse,
                candidate,
            )
            for candidate in CONDENSATION_CANDIDATES
        )
    )[1]
    return {
        "pipe_heat_transfer_multiplier": pipe,
        "effective_envelope_u_w_m2_k": envelope_u,
        "ventilation_opening_scale": vent,
        "co2_injection_duty_factor": duty,
        "condensation_multiplier": condensation,
    }


def _metrics_row(metrics: dict[str, Any]) -> dict[str, dict[str, float]]:
    return {
        name: {"rmse": metrics[name].rmse, "bias": metrics[name].bias}
        for name in VARIABLES
        if name in metrics
    }


def _run_installation(
    installation: str,
    *,
    data_root: Path,
    hours: float,
    calibration_hours: float,
    fraction: float,
) -> dict[str, Any]:
    samples = int(hours * 3600.0 / 300.0) + 1
    records = load_greenlight_raw_records(data_root, installation=installation, limit=samples)
    calibration_samples = max(2, int(calibration_hours * 3600.0 / 300.0) + 1)
    calibration_records = records[:calibration_samples]

    arms = []
    for label, frac in (("baseline_fraction_0", 0.0), ("recalibrated_fraction", fraction)):
        project = _project_for_fraction(installation, frac)
        params = _calibrate(calibration_records, installation=installation, project=project)
        metrics = _simulate(
            records,
            installation=installation,
            project=project,
            pipe=params["pipe_heat_transfer_multiplier"],
            envelope_u=params["effective_envelope_u_w_m2_k"],
            vent=params["ventilation_opening_scale"],
            duty=params["co2_injection_duty_factor"],
            condensation=params["condensation_multiplier"],
        ).metrics
        arms.append(
            {
                "label": label,
                "transpiration_sensible_fraction": frac,
                "parameters": params,
                "metrics": _metrics_row(metrics),
                "climate_score": _climate_score(metrics),
            }
        )
    return {"installation": installation, "arms": arms}


def _write_report(payload: dict[str, Any], path: Path) -> None:
    lines = ["# Joint Recalibration With Transpiration Cooling", ""]
    for block in payload["installations"]:
        lines.append(f"## {block['installation']}")
        lines.append("")
        lines.append("| arm | frac | Temp RMSE | Temp bias | RH RMSE | VP RMSE | CO2 RMSE | pipe | U | vent |")
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for arm in block["arms"]:
            m = arm["metrics"]
            p = arm["parameters"]
            lines.append(
                f"| {arm['label']} | {arm['transpiration_sensible_fraction']:.2f} "
                f"| {m['air_temperature_c']['rmse']:.3f} | {m['air_temperature_c']['bias']:+.3f} "
                f"| {m['relative_humidity_percent']['rmse']:.2f} | {m['vapour_pressure_pa']['rmse']:.1f} "
                f"| {m['co2_ppm']['rmse']:.1f} | {p['pipe_heat_transfer_multiplier']:.2f} "
                f"| {p['effective_envelope_u_w_m2_k']:.2f} | {p['ventilation_opening_scale']:.2f} |"
            )
        lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Joint recalibration gate for transpiration latent cooling")
    parser.add_argument("--installation", action="append", default=None, help="HPS and/or LED; repeatable")
    parser.add_argument("--data-root", type=Path, default=Path("data/raw/greenlight_led_hps"))
    parser.add_argument("--hours", type=float, default=24.0)
    parser.add_argument("--calibration-hours", type=float, default=6.0)
    parser.add_argument("--fraction", type=float, default=1.0, help="transpiration_sensible_fraction to recalibrate at")
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/diagnostics/recalibrate_transpiration"))
    args = parser.parse_args()

    installations = args.installation or ["HPS", "LED"]
    args.output_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "fraction": args.fraction,
        "installations": [
            _run_installation(
                installation,
                data_root=args.data_root,
                hours=args.hours,
                calibration_hours=args.calibration_hours,
                fraction=args.fraction,
            )
            for installation in installations
        ],
    }
    json_path = args.output_dir / "recalibrate_transpiration.json"
    report_path = args.output_dir / "recalibrate_transpiration.md"
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_report(payload, report_path)
    print(f"json={json_path}")
    print(f"report={report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
