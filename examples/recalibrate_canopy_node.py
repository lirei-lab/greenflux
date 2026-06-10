"""Holdout recalibration: GreenLight environment fit with the canopy node on.

Runs the project's environment calibration (grid rounds + SciPy refinement, with
its physical bounds and residual-aware objective) twice per installation -- once
with the canopy node off (current model) and once with it on -- training on an
early window and scoring on a disjoint holdout window. This is the adoption gate:
the node should match or beat the baseline on data it was not fitted to.

Writes the node-on calibrated parameters in the parameters.json layout consumed
by examples/export_greenlight_calibrated_projects.py.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from greenflux.analysis.greenlight_validation import (
    build_greenlight_project,
    calibrate_greenlight_environment,
    filter_greenlight_replay_records,
    validate_greenlight_with_parameters,
)
from greenflux.io.calibration_data import load_greenlight_raw_records
from greenflux.projects.schema import GreenhouseProject

VARIABLES = ("air_temperature_c", "relative_humidity_percent", "vapour_pressure_pa", "co2_ppm")


def _node_project(installation: str, *, enabled: bool) -> GreenhouseProject:
    base = build_greenlight_project(installation)
    return replace(base, crop=replace(base.crop, canopy_node_enabled=enabled))


def _metrics_row(result: Any) -> dict[str, dict[str, float]]:
    return {
        name: {"rmse": result.metrics[name].rmse, "bias": result.metrics[name].bias}
        for name in VARIABLES
        if name in result.metrics
    }


def _parameters_payload(parameters: Any) -> dict[str, float | bool | None]:
    from dataclasses import asdict

    return asdict(parameters)


def _run_arm(
    label: str,
    *,
    installation: str,
    project: GreenhouseProject | None,
    train: tuple,
    holdout: tuple,
    scipy_max_evaluations: int,
) -> dict[str, Any]:
    result = calibrate_greenlight_environment(
        train,
        installation=installation,
        use_scipy=True,
        scipy_max_evaluations=scipy_max_evaluations,
        project=project,
    )
    holdout_validation = validate_greenlight_with_parameters(
        holdout, result.parameters, installation=installation, project=project
    )
    return {
        "label": label,
        "train_metrics": _metrics_row(result.validation),
        "holdout_metrics": _metrics_row(holdout_validation),
        "parameters": _parameters_payload(result.parameters),
    }


def _run_installation(
    installation: str,
    *,
    data_root: Path,
    train_hours: float,
    holdout_hours: float,
    scipy_max_evaluations: int,
) -> dict[str, Any]:
    total_samples = int((train_hours + holdout_hours) * 3600.0 / 300.0) + 1
    records = load_greenlight_raw_records(data_root, installation=installation, limit=total_samples)
    valid, _dropped = filter_greenlight_replay_records(records)
    split = int(train_hours * 3600.0 / 300.0) + 1
    train = valid[:split]
    holdout = valid[split:]
    if len(holdout) < 3:
        raise ValueError("holdout window has too few valid records; increase holdout_hours")

    arms = [
        _run_arm("node_off", installation=installation, project=_node_project(installation, enabled=False), train=train, holdout=holdout, scipy_max_evaluations=scipy_max_evaluations),
        _run_arm("node_on", installation=installation, project=_node_project(installation, enabled=True), train=train, holdout=holdout, scipy_max_evaluations=scipy_max_evaluations),
    ]
    return {
        "installation": installation,
        "train_samples": len(train),
        "holdout_samples": len(holdout),
        "arms": arms,
    }


def _write_report(payload: dict[str, Any], path: Path) -> None:
    lines = ["# Canopy Node Holdout Recalibration", ""]
    for block in payload["installations"]:
        lines.append(f"## {block['installation']} (train {block['train_samples']}, holdout {block['holdout_samples']})")
        lines.append("")
        lines.append("| arm | window | Temp RMSE | Temp bias | RH RMSE | VP RMSE | CO2 RMSE |")
        lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: |")
        for arm in block["arms"]:
            for window in ("train_metrics", "holdout_metrics"):
                m = arm[window]
                lines.append(
                    f"| {arm['label']} | {window.split('_')[0]} "
                    f"| {m['air_temperature_c']['rmse']:.3f} | {m['air_temperature_c']['bias']:+.3f} "
                    f"| {m['relative_humidity_percent']['rmse']:.2f} | {m['vapour_pressure_pa']['rmse']:.1f} "
                    f"| {m['co2_ppm']['rmse']:.1f} |"
                )
        lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Holdout recalibration with the canopy node")
    parser.add_argument("--installation", action="append", default=None, help="HPS and/or LED; repeatable")
    parser.add_argument("--data-root", type=Path, default=Path("data/raw/greenlight_led_hps"))
    parser.add_argument("--train-hours", type=float, default=18.0)
    parser.add_argument("--holdout-hours", type=float, default=6.0)
    parser.add_argument("--scipy-max-evaluations", type=int, default=120)
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/diagnostics/canopy_recalibration"))
    args = parser.parse_args()

    installations = args.installation or ["HPS", "LED"]
    args.output_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "train_hours": args.train_hours,
        "holdout_hours": args.holdout_hours,
        "installations": [
            _run_installation(
                installation,
                data_root=args.data_root,
                train_hours=args.train_hours,
                holdout_hours=args.holdout_hours,
                scipy_max_evaluations=args.scipy_max_evaluations,
            )
            for installation in installations
        ],
    }
    json_path = args.output_dir / "canopy_recalibration.json"
    report_path = args.output_dir / "canopy_recalibration.md"
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_report(payload, report_path)
    print(f"json={json_path}")
    print(f"report={report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
