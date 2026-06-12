"""Audit how a GreenLight calibration generalizes beyond its training window.

The exported projects are calibrated on a single 24 h window (``--limit 289``)
but the measured dataset spans ~112 days. This script replays a project's baked
calibration (and, optionally, an alternative parameters.json) across periods that
sample the whole dataset, and reports in-sample versus out-of-sample error. A
large in-sample/out-of-sample gap means the headline metrics are overfit.
"""

from __future__ import annotations

import argparse
import json
import statistics as st
from dataclasses import replace
from pathlib import Path
from typing import Any

from greenflux.analysis.greenlight_validation import (
    GreenLightCalibrationParameters,
    _greenlight_parameters_from_dict,
    simulate_greenlight_open_loop,
)
from greenflux.analysis.greenlight_periods import split_greenlight_records_into_periods
from greenflux.io.calibration_data import load_greenlight_raw_records
from greenflux.projects.schema import GreenhouseProject
from greenflux.projects.store import load_project

VARIABLES = ("air_temperature_c", "relative_humidity_percent", "vapour_pressure_pa", "co2_ppm")


def _profile_parameters(project: GreenhouseProject) -> GreenLightCalibrationParameters:
    profile = project.calibration_profile("measured_replay")
    return GreenLightCalibrationParameters(
        **{name: getattr(profile, name) for name in GreenLightCalibrationParameters.__dataclass_fields__}
    )


def _evaluate_period(period, *, installation, project, parameters, co2_setpoint_gain=0.0) -> dict[str, float] | None:
    try:
        result = simulate_greenlight_open_loop(
            period,
            installation=installation,
            project=project,
            pipe_heat_transfer_multiplier=parameters.pipe_heat_transfer_multiplier,
            effective_envelope_u_w_m2_k=parameters.effective_envelope_u_w_m2_k,
            ventilation_opening_scale=parameters.ventilation_opening_scale,
            vent_area_multiplier=parameters.vent_area_multiplier,
            vent_discharge_coefficient=parameters.vent_discharge_coefficient,
            vent_flow_resistance_coefficient=parameters.vent_flow_resistance_coefficient,
            co2_capacity_multiplier=parameters.co2_capacity_multiplier,
            co2_ventilation_loss_multiplier=parameters.co2_ventilation_loss_multiplier,
            co2_injection_duty_factor=parameters.co2_injection_duty_factor,
            condensation_multiplier=parameters.condensation_multiplier,
            co2_setpoint_gain_mg_m2_s_per_ppm=co2_setpoint_gain,
        )
    except Exception:
        return None
    return {name: result.metrics[name].rmse for name in VARIABLES if name in result.metrics}


def _summarize(rows: list[dict[str, float] | None]) -> dict[str, Any]:
    valid = [row for row in rows if row is not None]
    if not valid:
        return {}
    summary: dict[str, Any] = {"period_count": len(valid)}
    for name in VARIABLES:
        series = [row[name] for row in valid if name in row]
        if not series:
            continue
        out_of_sample = series[1:] or series
        summary[name] = {
            "in_sample": series[0],
            "oos_mean": st.mean(out_of_sample),
            "oos_median": st.median(out_of_sample),
            "oos_max": max(out_of_sample),
        }
    return summary


def _audit_arm(
    label: str,
    periods,
    *,
    installation: str,
    project: GreenhouseProject,
    parameters: GreenLightCalibrationParameters,
    co2_setpoint_gain: float = 0.0,
) -> dict[str, Any]:
    rows = [
        _evaluate_period(
            period, installation=installation, project=project, parameters=parameters, co2_setpoint_gain=co2_setpoint_gain
        )
        for period in periods
    ]
    return {"label": label, "summary": _summarize(rows)}


def _run_installation(
    installation: str,
    *,
    data_root: Path,
    project_path: Path,
    alt_parameters: Path | None,
    period_days: float,
    stride_days: float,
    max_periods: int,
    canopy_node: bool,
    co2_setpoint_gain: float = 0.0,
) -> dict[str, Any]:
    records = load_greenlight_raw_records(data_root, installation=installation, limit=None)
    periods = split_greenlight_records_into_periods(
        records, period_days=period_days, stride_days=stride_days, max_periods=max_periods
    )
    project = load_project(project_path)
    arms = [
        _audit_arm(
            "project_replay_cal",
            periods,
            installation=installation,
            project=project,
            parameters=_profile_parameters(project),
            co2_setpoint_gain=co2_setpoint_gain,
        )
    ]
    if alt_parameters is not None:
        alt_project = replace(project, crop=replace(project.crop, canopy_node_enabled=canopy_node))
        alt_params = _greenlight_parameters_from_dict(json.loads(alt_parameters.read_text(encoding="utf-8"))["parameters"])
        arms.append(
            _audit_arm(
                f"alt_parameters{'_node' if canopy_node else ''}",
                periods,
                installation=installation,
                project=alt_project,
                parameters=alt_params,
                co2_setpoint_gain=co2_setpoint_gain,
            )
        )
    return {"installation": installation, "period_days": period_days, "stride_days": stride_days, "arms": arms}


def _write_report(payload: dict[str, Any], path: Path) -> None:
    lines = ["# Calibration Out-of-Sample Audit", ""]
    for block in payload["installations"]:
        lines.append(f"## {block['installation']} (period {block['period_days']:g} d, stride {block['stride_days']:g} d)")
        lines.append("")
        lines.append("| arm | variable | in-sample | OOS mean | OOS median | OOS max |")
        lines.append("| --- | --- | ---: | ---: | ---: | ---: |")
        for arm in block["arms"]:
            for name in VARIABLES:
                stats = arm["summary"].get(name)
                if not stats:
                    continue
                lines.append(
                    f"| {arm['label']} | {name} | {stats['in_sample']:.2f} | {stats['oos_mean']:.2f} "
                    f"| {stats['oos_median']:.2f} | {stats['oos_max']:.2f} |"
                )
        lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit GreenLight calibration generalization")
    parser.add_argument("--installation", action="append", default=None, help="HPS and/or LED; repeatable")
    parser.add_argument("--data-root", type=Path, default=Path("data/raw/greenlight_led_hps"))
    parser.add_argument("--project", type=Path, default=None, help="project.json; defaults per installation")
    parser.add_argument("--alt-parameters", type=Path, default=None, help="alternative parameters.json to compare")
    parser.add_argument("--canopy-node", action="store_true", help="enable the canopy node for the alt arm")
    parser.add_argument("--period-days", type=float, default=1.0)
    parser.add_argument("--stride-days", type=float, default=8.0)
    parser.add_argument("--max-periods", type=int, default=14)
    parser.add_argument(
        "--co2-setpoint-gain",
        type=float,
        default=0.03,
        help="proportional CO2 dosing gain (mg/m2/s per ppm) tracking measured CO2; 0 = raw binary dosing signal "
        "(structurally inverted). The dataset lacks the dosing flux, so CO2 is a controlled-tracking state.",
    )
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/diagnostics/oos_audit"))
    args = parser.parse_args()

    installations = args.installation or ["HPS", "LED"]
    args.output_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "installations": [
            _run_installation(
                installation,
                data_root=args.data_root,
                project_path=args.project or Path(f"projects/greenlight_{installation.lower()}_bleiswijk/project.json"),
                alt_parameters=args.alt_parameters,
                period_days=args.period_days,
                stride_days=args.stride_days,
                max_periods=args.max_periods,
                canopy_node=args.canopy_node,
                co2_setpoint_gain=args.co2_setpoint_gain,
            )
            for installation in installations
        ],
    }
    json_path = args.output_dir / "oos_audit.json"
    report_path = args.output_dir / "oos_audit.md"
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_report(payload, report_path)
    print(f"json={json_path}")
    print(f"report={report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
