"""Confirmation gate for the quasi-steady canopy energy node.

Runs three arms per installation on the calibrated GreenLight replay:

1. baseline: canopy node off, parameters chosen by the project grid;
2. node, same parameters: canopy node on with the baseline calibration held
   fixed (tests whether the physically-correct net coupling regresses the
   already-compensated fit);
3. node, recalibrated: the project climate/CO2/condensation grid re-run with the
   node on (tests whether re-fitting the heat budget around the canopy node
   matches or beats the baseline).

Only ``crop.canopy_node_enabled`` differs between arms 1 and 2/3, so the
comparison isolates the structural change. Nothing on disk is mutated.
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


def _project(installation: str, *, canopy_node_enabled: bool) -> GreenhouseProject:
    base = build_greenlight_project(installation)
    return replace(base, crop=replace(base.crop, canopy_node_enabled=canopy_node_enabled))


def _simulate(records, *, installation, project, pipe, u, vent, duty, condensation) -> Any:
    return simulate_greenlight_open_loop(
        records,
        installation=installation,
        project=project,
        pipe_heat_transfer_multiplier=pipe,
        effective_envelope_u_w_m2_k=u,
        ventilation_opening_scale=vent,
        co2_injection_duty_factor=duty,
        condensation_multiplier=condensation,
    )


def _climate_score(metrics) -> float:
    return (
        metrics["air_temperature_c"].rmse / 5.0
        + metrics["relative_humidity_percent"].rmse / 20.0
        + metrics["co2_ppm"].rmse / 350.0
    )


def _calibrate(cal_records, *, installation, project) -> dict[str, float]:
    _s, pipe, u, vent = min(
        (
            (_climate_score(_simulate(cal_records, installation=installation, project=project, pipe=pipe, u=u, vent=vent, duty=0.0, condensation=0.0).metrics), pipe, u, vent)
            for pipe in PIPE_CANDIDATES
            for u in U_CANDIDATES
            for vent in VENT_CANDIDATES
        )
    )
    duty = min(
        (_simulate(cal_records, installation=installation, project=project, pipe=pipe, u=u, vent=vent, duty=d, condensation=0.0).metrics["co2_ppm"].rmse, d)
        for d in DUTY_CANDIDATES
    )[1]
    cond = min(
        (_simulate(cal_records, installation=installation, project=project, pipe=pipe, u=u, vent=vent, duty=duty, condensation=c).metrics["relative_humidity_percent"].rmse, c)
        for c in CONDENSATION_CANDIDATES
    )[1]
    return {"pipe": pipe, "u": u, "vent": vent, "duty": duty, "condensation": cond}


def _metrics_row(metrics) -> dict[str, dict[str, float]]:
    return {name: {"rmse": metrics[name].rmse, "bias": metrics[name].bias} for name in VARIABLES if name in metrics}


def _arm(label, records, *, installation, project, params) -> dict[str, Any]:
    metrics = _simulate(
        records,
        installation=installation,
        project=project,
        pipe=params["pipe"],
        u=params["u"],
        vent=params["vent"],
        duty=params["duty"],
        condensation=params["condensation"],
    ).metrics
    return {"label": label, "parameters": params, "metrics": _metrics_row(metrics)}


def _run_installation(installation, *, data_root, hours, calibration_hours) -> dict[str, Any]:
    samples = int(hours * 3600.0 / 300.0) + 1
    records = load_greenlight_raw_records(data_root, installation=installation, limit=samples)
    cal = records[: max(2, int(calibration_hours * 3600.0 / 300.0) + 1)]

    off_project = _project(installation, canopy_node_enabled=False)
    on_project = _project(installation, canopy_node_enabled=True)
    base_params = _calibrate(cal, installation=installation, project=off_project)
    recal_params = _calibrate(cal, installation=installation, project=on_project)

    arms = [
        _arm("baseline_node_off", records, installation=installation, project=off_project, params=base_params),
        _arm("node_same_params", records, installation=installation, project=on_project, params=base_params),
        _arm("node_recalibrated", records, installation=installation, project=on_project, params=recal_params),
    ]
    return {"installation": installation, "arms": arms}


def _write_report(payload: dict[str, Any], path: Path) -> None:
    lines = ["# Canopy Energy Node Gate (calibrated replay)", ""]
    for block in payload["installations"]:
        lines.append(f"## {block['installation']}")
        lines.append("")
        lines.append("| arm | Temp RMSE | Temp bias | RH RMSE | VP RMSE | CO2 RMSE | pipe/U/vent |")
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: | --- |")
        for arm in block["arms"]:
            m = arm["metrics"]
            p = arm["parameters"]
            lines.append(
                f"| {arm['label']} | {m['air_temperature_c']['rmse']:.3f} | {m['air_temperature_c']['bias']:+.3f} "
                f"| {m['relative_humidity_percent']['rmse']:.2f} | {m['vapour_pressure_pa']['rmse']:.1f} "
                f"| {m['co2_ppm']['rmse']:.1f} | {p['pipe']:.1f}/{p['u']:.1f}/{p['vent']:.2f} |"
            )
        lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Canopy energy node gate on calibrated GreenLight replay")
    parser.add_argument("--installation", action="append", default=None, help="HPS and/or LED; repeatable")
    parser.add_argument("--data-root", type=Path, default=Path("data/raw/greenlight_led_hps"))
    parser.add_argument("--hours", type=float, default=24.0)
    parser.add_argument("--calibration-hours", type=float, default=6.0)
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/diagnostics/canopy_node"))
    args = parser.parse_args()

    installations = args.installation or ["HPS", "LED"]
    args.output_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "installations": [
            _run_installation(installation, data_root=args.data_root, hours=args.hours, calibration_hours=args.calibration_hours)
            for installation in installations
        ],
    }
    json_path = args.output_dir / "canopy_node_gate.json"
    report_path = args.output_dir / "canopy_node_gate.md"
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_report(payload, report_path)
    print(f"json={json_path}")
    print(f"report={report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
