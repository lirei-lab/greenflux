"""Run project simulations on measured high-humidity stress windows."""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from greenflux.analysis.clipping_stress import HumidityStressWindow, select_high_humidity_windows
from greenflux.io.calibration_data import load_greenlight_raw_records
from greenflux.projects.runs import run_project_greenhouse_unit_case
from greenflux.projects.schema import SimulationCaseDefinition
from greenflux.projects.store import load_project, save_project


def _quality(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _summary(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _metric(quality: dict[str, Any], name: str) -> dict[str, float | int] | None:
    payload = quality.get(name)
    if not isinstance(payload, dict):
        return None
    level = payload.get("level")
    increments = payload.get("increments")
    if not isinstance(level, dict) or not isinstance(increments, dict):
        return None
    return {
        "count": int(level.get("count", 0)),
        "rmse": float(level.get("rmse", 0.0)),
        "bias": float(level.get("bias", 0.0)),
        "increment_rmse": float(increments.get("rmse", 0.0)),
    }


def _run_window(
    project_path: Path,
    *,
    window: HumidityStressWindow,
    forcing_source: str,
    output_root: Path,
    data_root: Path,
    ivp_methods: tuple[str, ...],
    plots: bool,
) -> dict[str, Any]:
    project = load_project(project_path)
    case = SimulationCaseDefinition(
        name=window.label,
        start_s=window.start_s,
        stop_s=window.stop_s,
        dt_s=300.0,
        model="greenhouse_unit",
        forcing_source=forcing_source,
        notes="Automatically selected high-humidity clipping stress window.",
    )
    window_project = replace(project, simulations=(case,))
    window_root = output_root / project.project_id / window.label
    diagnostic_project_path = window_root / "project.json"
    save_project(window_project, diagnostic_project_path)

    runs: dict[str, Any] = {}
    fixed = run_project_greenhouse_unit_case(
        diagnostic_project_path,
        case_name=case.name,
        run_id="fixed",
        output_dir=window_root / "fixed",
        solver="fixed",
        data_root=data_root,
        initial_air_temperature_c=window.initial_indoor_temperature_c,
        initial_relative_humidity_percent=window.initial_indoor_relative_humidity_percent,
        initial_co2_ppm=window.initial_indoor_co2_ppm,
        plots=plots,
    )
    runs["fixed"] = _run_payload(fixed.paths.summary_json, fixed.paths.quality_json)

    for method in ivp_methods:
        run = run_project_greenhouse_unit_case(
            diagnostic_project_path,
            case_name=case.name,
            run_id=f"ivp_{method}",
            output_dir=window_root / f"ivp_{method.lower()}",
            solver="ivp",
            ivp_method=method,
            data_root=data_root,
            initial_air_temperature_c=window.initial_indoor_temperature_c,
            initial_relative_humidity_percent=window.initial_indoor_relative_humidity_percent,
            initial_co2_ppm=window.initial_indoor_co2_ppm,
            plots=plots,
        )
        runs[f"ivp_{method}"] = _run_payload(run.paths.summary_json, run.paths.quality_json)

    return {
        "window": window.as_dict(),
        "initial_state_source": "first_measured_record",
        "initial_state": {
            "air_temperature_c": window.initial_indoor_temperature_c,
            "relative_humidity_percent": window.initial_indoor_relative_humidity_percent,
            "co2_ppm": window.initial_indoor_co2_ppm,
        },
        "project_path": str(diagnostic_project_path),
        "output_dir": str(window_root),
        "runs": runs,
    }


def _run_payload(summary_path: Path, quality_path: Path | None) -> dict[str, Any]:
    summary = _summary(summary_path)
    quality = _quality(quality_path)
    return {
        "output_dir": str(summary_path.parent),
        "solver": summary.get("solver"),
        "numerical_diagnostics": summary.get("numerical_diagnostics", {}),
        "solver_diagnostics": summary.get("solver_diagnostics", {}),
        "metrics": {
            name: _metric(quality, name)
            for name in (
                "air_temperature_c",
                "relative_humidity_percent",
                "vapour_pressure_pa",
                "co2_ppm",
            )
        },
    }


def _write_report(payload: dict[str, Any], path: Path) -> None:
    lines = [
        "# Clipping Stress Diagnostics",
        "",
        f"- Project: `{payload['project']}`",
        f"- Forcing source: `{payload['forcing_source']}`",
        f"- Period length: {payload['period_days']:g} d",
        f"- Selected windows: {len(payload['windows'])}",
        "- Initial fast climate state: first measured indoor temperature, RH and CO2 of each window",
        "",
        "| Window | Run | Mean RH (%) | Max RH (%) | Vapour clips | CO2 clips | Temp RMSE | RH RMSE | VP RMSE | CO2 RMSE | nfev |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for window in payload["windows"]:
        window_info = window["window"]
        for run_name, run in window["runs"].items():
            numerical = run.get("numerical_diagnostics", {})
            solver = run.get("solver_diagnostics", {})
            metrics = run.get("metrics", {})
            lines.append(
                "| "
                + " | ".join(
                    (
                        str(window_info["label"]),
                        run_name,
                        _fmt(window_info["mean_indoor_relative_humidity_percent"]),
                        _fmt(window_info["max_indoor_relative_humidity_percent"]),
                        str(numerical.get("vapour_pressure_clipping_event_count", 0)),
                        str(numerical.get("co2_clipping_event_count", 0)),
                        _metric_fmt(metrics, "air_temperature_c"),
                        _metric_fmt(metrics, "relative_humidity_percent"),
                        _metric_fmt(metrics, "vapour_pressure_pa"),
                        _metric_fmt(metrics, "co2_ppm"),
                        str(solver.get("evaluation_count", "")),
                    )
                )
                + " |"
            )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _metric_fmt(metrics: dict[str, Any], name: str) -> str:
    metric = metrics.get(name)
    if not isinstance(metric, dict):
        return ""
    return _fmt(metric.get("rmse"))


def _fmt(value: object) -> str:
    if value is None or value == "":
        return ""
    return f"{float(value):.3g}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Diagnose numerical clipping on measured high-humidity windows")
    parser.add_argument("project", type=Path, help="path to a GreenFlux project.json")
    parser.add_argument("--installation", default=None, help="GreenLight installation, e.g. HPS or LED")
    parser.add_argument("--data-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/diagnostics/clipping_stress"))
    parser.add_argument("--period-days", type=float, default=1.0)
    parser.add_argument("--stride-days", type=float, default=1.0)
    parser.add_argument("--top-n", type=int, default=3)
    parser.add_argument("--ivp-method", action="append", default=None, help="IVP method; repeat for BDF/Radau")
    parser.add_argument("--plots", action="store_true")
    args = parser.parse_args()

    project = load_project(args.project)
    source = project.simulations[0].forcing_source if project.simulations else None
    installation = args.installation or _infer_greenlight_installation(source)
    forcing_source = f"greenlight:{installation}"
    records = load_greenlight_raw_records(args.data_root / "greenlight_led_hps", installation=installation)
    windows = select_high_humidity_windows(
        records,
        period_days=args.period_days,
        stride_days=args.stride_days,
        top_n=args.top_n,
    )
    if not windows:
        raise ValueError("no high-humidity windows were selected")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "project": str(args.project),
        "forcing_source": forcing_source,
        "period_days": args.period_days,
        "stride_days": args.stride_days,
        "windows": [
            _run_window(
                args.project,
                window=window,
                forcing_source=forcing_source,
                output_root=args.output_dir,
                data_root=args.data_root,
                ivp_methods=tuple(args.ivp_method or ("RK45",)),
                plots=args.plots,
            )
            for window in windows
        ],
    }
    json_path = args.output_dir / f"{project.project_id}_{installation.lower()}_clipping_stress.json"
    report_path = args.output_dir / f"{project.project_id}_{installation.lower()}_clipping_stress.md"
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_report(payload, report_path)
    print(f"json={json_path}")
    print(f"report={report_path}")
    return 0


def _infer_greenlight_installation(source: str | None) -> str:
    if source:
        parts = source.split(":", 1)
        if parts[0].strip().lower() == "greenlight" and len(parts) == 2 and parts[1].strip():
            return parts[1].strip().upper()
    return "HPS"


if __name__ == "__main__":
    raise SystemExit(main())
