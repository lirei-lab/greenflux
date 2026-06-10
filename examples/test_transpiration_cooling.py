"""Free-running A/B test of crop-transpiration latent cooling of the air.

The per-term balance diagnostic showed that the dominant un-modelled heat sink in
measured high-humidity windows is crop transpiration latent power, which the air
sensible balance does not subtract. This script runs a controlled A/B: it reuses
the exact measured forcing of a baseline project run, then re-simulates the same
window free-running with ``transpiration_sensible_fraction`` swept from 0 (current
behaviour) upward, and reports how indoor-temperature RMSE and bias against
measured data respond. It mutates nothing on disk beyond a scratch run folder.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from math import sqrt
from pathlib import Path
from typing import Any

from greenflux.analysis.clipping_stress import HumidityStressWindow, select_high_humidity_windows
from greenflux.constants import kelvin_to_celsius
from greenflux.io.calibration_data import CalibrationClimateRecord, load_greenlight_raw_records
from greenflux.projects.builder import build_greenhouse_unit
from greenflux.projects.runs import run_project_greenhouse_unit_case
from greenflux.projects.schema import SimulationCaseDefinition
from greenflux.projects.store import load_project, save_project
from greenflux.systems.greenhouse_unit import GreenhouseUnit


def _infer_installation(source: str | None) -> str:
    if source and ":" in source:
        return source.split(":", 1)[1].upper()
    return "HPS"


def _free_run_temperature_metrics(
    unit: GreenhouseUnit,
    *,
    baseline_records: tuple[Any, ...],
    measured_by_time: dict[float, float],
) -> dict[str, float] | None:
    """Re-simulate free-running with fixed forcing and score air temperature."""

    state = baseline_records[0].state
    errors: list[float] = []
    for index in range(1, len(baseline_records)):
        record = baseline_records[index]
        if record.step is None:
            continue
        dt_s = record.time_s - baseline_records[index - 1].time_s
        if dt_s <= 0.0:
            continue
        step = unit.step(state, record.inputs, dt_s=dt_s, time_s=baseline_records[index - 1].time_s)
        state = step.state
        measured_c = measured_by_time.get(round(record.time_s, 3))
        if measured_c is None:
            continue
        errors.append(kelvin_to_celsius(state.air_temperature_k) - measured_c)
    if not errors:
        return None
    count = len(errors)
    bias = sum(errors) / count
    rmse = sqrt(sum(error * error for error in errors) / count)
    return {"sample_count": count, "bias_c": bias, "rmse_c": rmse}


def _run_window(
    project_path: Path,
    *,
    window: HumidityStressWindow,
    forcing_source: str,
    records: tuple[CalibrationClimateRecord, ...],
    fractions: tuple[float, ...],
    output_root: Path,
    data_root: Path,
) -> dict[str, Any]:
    project = load_project(project_path)
    case = SimulationCaseDefinition(
        name=window.label,
        start_s=window.start_s,
        stop_s=window.stop_s,
        dt_s=300.0,
        model="greenhouse_unit",
        forcing_source=forcing_source,
        notes="Transpiration cooling A/B window.",
    )
    window_project = replace(project, simulations=(case,))
    window_root = output_root / project.project_id / window.label
    diagnostic_project_path = window_root / "project.json"
    save_project(window_project, diagnostic_project_path)

    baseline = run_project_greenhouse_unit_case(
        diagnostic_project_path,
        case_name=case.name,
        run_id="baseline",
        output_dir=window_root / "baseline",
        solver="fixed",
        data_root=data_root,
        initial_air_temperature_c=window.initial_indoor_temperature_c,
        initial_relative_humidity_percent=window.initial_indoor_relative_humidity_percent,
        initial_co2_ppm=window.initial_indoor_co2_ppm,
    )
    base_unit = build_greenhouse_unit(baseline.project)
    measured_by_time = {
        round(record.time_s, 3): record.indoor_temperature_c
        for record in records
        if record.indoor_temperature_c is not None
    }

    sweep: list[dict[str, Any]] = []
    for fraction in fractions:
        unit = GreenhouseUnit(
            replace(base_unit.parameters, transpiration_sensible_fraction=fraction),
            crop_model=base_unit.crop_model,
            solar_model=base_unit.solar_model,
        )
        metrics = _free_run_temperature_metrics(
            unit,
            baseline_records=baseline.result.records,
            measured_by_time=measured_by_time,
        )
        if metrics is not None:
            sweep.append({"transpiration_sensible_fraction": fraction, **metrics})

    best = min(sweep, key=lambda item: item["rmse_c"]) if sweep else None
    return {
        "window": window.as_dict(),
        "output_dir": str(window_root),
        "sweep": sweep,
        "best_fraction": best["transpiration_sensible_fraction"] if best else None,
    }


def _write_report(payload: dict[str, Any], path: Path) -> None:
    lines = [
        "# Transpiration Cooling A/B",
        "",
        f"- Project: `{payload['project']}`",
        f"- Forcing source: `{payload['forcing_source']}`",
        "",
    ]
    for window in payload["windows"]:
        info = window["window"]
        lines.append(f"## {info['label']}")
        lines.append("")
        lines.append(
            f"- Mean indoor RH: {info['mean_indoor_relative_humidity_percent']:.1f}%; "
            f"best fraction: {window['best_fraction']}"
        )
        lines.append("")
        lines.append("| transpiration_sensible_fraction | Temp RMSE (C) | Temp bias (C) | n |")
        lines.append("| ---: | ---: | ---: | ---: |")
        for row in window["sweep"]:
            lines.append(
                f"| {row['transpiration_sensible_fraction']:.2f} | {row['rmse_c']:.3f} | "
                f"{row['bias_c']:+.3f} | {row['sample_count']} |"
            )
        lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Free-running A/B test of transpiration latent cooling")
    parser.add_argument("project", type=Path, help="path to a GreenFlux project.json")
    parser.add_argument("--installation", default=None, help="GreenLight installation, e.g. HPS or LED")
    parser.add_argument("--data-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/diagnostics/transpiration_cooling"))
    parser.add_argument("--period-days", type=float, default=1.0)
    parser.add_argument("--stride-days", type=float, default=1.0)
    parser.add_argument("--top-n", type=int, default=1)
    parser.add_argument("--fractions", default="0.0,0.25,0.5,0.75,1.0", help="comma-separated fractions to sweep")
    args = parser.parse_args()

    project = load_project(args.project)
    source = project.simulations[0].forcing_source if project.simulations else None
    installation = args.installation or _infer_installation(source)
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
    fractions = tuple(float(value) for value in args.fractions.split(","))

    args.output_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "project": str(args.project),
        "forcing_source": forcing_source,
        "windows": [
            _run_window(
                args.project,
                window=window,
                forcing_source=forcing_source,
                records=records,
                fractions=fractions,
                output_root=args.output_dir,
                data_root=args.data_root,
            )
            for window in windows
        ],
    }
    json_path = args.output_dir / f"{project.project_id}_{installation.lower()}_transpiration_cooling.json"
    report_path = args.output_dir / f"{project.project_id}_{installation.lower()}_transpiration_cooling.md"
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_report(payload, report_path)
    print(f"json={json_path}")
    print(f"report={report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
