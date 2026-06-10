"""Attribute a greenhouse level bias to its dominant modelled balance terms.

This runs a project case over the measured high-humidity window(s) that stress
the simulator, decomposes every step into signed heat, vapour and CO2 terms, and
pairs the window-averaged modelled terms with the equivalent hidden correction
inferred by residual attribution. The result localizes a level bias: it shows
whether the inferred hidden forcing is small relative to a known modelled term
(a mis-scaled term) or larger than every modelled term (missing physics).
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from greenflux.analysis.balance_decomposition import (
    aggregate_balance_decompositions,
    decompose_greenhouse_unit_balance,
)
from greenflux.analysis.clipping_stress import HumidityStressWindow, select_high_humidity_windows
from greenflux.analysis.residual_attribution import attribute_greenhouse_unit_residual
from greenflux.constants import celsius_to_kelvin, co2_ppm_to_mg_m3
from greenflux.equations.psychrometrics import water_vapour_pressure
from greenflux.io.calibration_data import CalibrationClimateRecord, load_greenlight_raw_records
from greenflux.projects.builder import build_greenhouse_unit
from greenflux.projects.runs import run_project_greenhouse_unit_case
from greenflux.projects.schema import SimulationCaseDefinition
from greenflux.systems.greenhouse_unit import GreenhouseUnitState
from greenflux.projects.store import load_project, save_project


def _infer_installation(source: str | None) -> str:
    if source and ":" in source:
        return source.split(":", 1)[1].upper()
    return "HPS"


def _measured_state(
    record: CalibrationClimateRecord,
    *,
    crop: Any,
) -> GreenhouseUnitState | None:
    if (
        record.indoor_temperature_c is None
        or record.indoor_relative_humidity_percent is None
        or record.indoor_co2_ppm is None
    ):
        return None
    return GreenhouseUnitState(
        air_temperature_k=celsius_to_kelvin(record.indoor_temperature_c),
        vapour_pressure_pa=water_vapour_pressure(
            record.indoor_temperature_c,
            record.indoor_relative_humidity_percent,
        ),
        co2_mg_m3=co2_ppm_to_mg_m3(record.indoor_co2_ppm),
        crop=crop,
    )


def _teacher_forced_diagnostics(
    run_result: Any,
    *,
    unit: Any,
    records: tuple[CalibrationClimateRecord, ...],
) -> dict[str, Any] | None:
    """Decompose balances and attribute residuals from the measured state.

    Each step is re-evaluated (teacher-forced) from the measured indoor state
    rather than the free-running simulated state, so the modelled terms and the
    inferred hidden correction reflect the *local* balance imbalance instead of
    accumulated drift.
    """

    parameters = unit.parameters
    measured_by_time = {round(record.time_s, 3): record for record in records}
    sim_records = run_result.records
    decompositions: list[Any] = []
    heat: list[float] = []
    vapour: list[float] = []
    co2: list[float] = []
    for index in range(1, len(sim_records)):
        previous = sim_records[index - 1]
        current = sim_records[index]
        dt_s = current.time_s - previous.time_s
        if dt_s <= 0.0:
            continue
        previous_record = measured_by_time.get(round(previous.time_s, 3))
        observed_record = measured_by_time.get(round(current.time_s, 3))
        if previous_record is None or observed_record is None:
            continue
        previous_state = _measured_state(previous_record, crop=previous.state.crop)
        observed = _measured_state(observed_record, crop=previous.state.crop)
        if previous_state is None or observed is None:
            continue
        teacher_step = unit.step(previous_state, current.inputs, dt_s=dt_s, time_s=previous.time_s)
        decompositions.append(decompose_greenhouse_unit_balance(teacher_step.fluxes, parameters))
        attribution = attribute_greenhouse_unit_residual(
            previous_state,
            observed,
            teacher_step,
            parameters,
            dt_s=dt_s,
        )
        heat.append(attribution.inferred_heat_correction_w_m2)
        vapour.append(attribution.inferred_vapour_source_kg_m2_s)
        co2.append(attribution.inferred_co2_source_mg_m2_s)
    if not decompositions:
        return None
    aggregated = aggregate_balance_decompositions(decompositions)
    residual = {
        "sample_count": len(heat),
        "inferred_heat_correction_w_m2": sum(heat) / len(heat),
        "inferred_vapour_source_kg_m2_s": sum(vapour) / len(vapour),
        "inferred_co2_source_mg_m2_s": sum(co2) / len(co2),
    }
    return {"aggregated": aggregated, "residual": residual}


def _interpretation(dominant_value: float, hidden_correction: float) -> str:
    magnitude = abs(dominant_value)
    if magnitude == 0.0:
        return "no modelled term carries this balance; the gap is unmodelled physics"
    ratio = hidden_correction / magnitude
    if abs(ratio) > 1.0:
        return (
            f"inferred hidden forcing ({hidden_correction:+.3g}) exceeds the dominant modelled term "
            f"({dominant_value:+.3g}); likely a missing term"
        )
    return (
        f"inferred hidden forcing equals {ratio * 100:+.0f}% of the dominant modelled term "
        f"({dominant_value:+.3g}); consistent with a mis-scaled known term"
    )


def _run_window(
    project_path: Path,
    *,
    window: HumidityStressWindow,
    forcing_source: str,
    records: tuple[CalibrationClimateRecord, ...],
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
        notes="Automatically selected high-humidity balance-decomposition window.",
    )
    window_project = replace(project, simulations=(case,))
    window_root = output_root / project.project_id / window.label
    diagnostic_project_path = window_root / "project.json"
    save_project(window_project, diagnostic_project_path)

    run = run_project_greenhouse_unit_case(
        diagnostic_project_path,
        case_name=case.name,
        run_id="fixed",
        output_dir=window_root / "fixed",
        solver="fixed",
        data_root=data_root,
        initial_air_temperature_c=window.initial_indoor_temperature_c,
        initial_relative_humidity_percent=window.initial_indoor_relative_humidity_percent,
        initial_co2_ppm=window.initial_indoor_co2_ppm,
    )

    unit = build_greenhouse_unit(run.project)
    diagnostics = _teacher_forced_diagnostics(run.result, unit=unit, records=records)
    if diagnostics is None:
        return {"window": window.as_dict(), "output_dir": str(window_root), "residual": None}
    aggregated = diagnostics["aggregated"]
    residual = diagnostics["residual"]

    candidate = aggregated.mean_candidate_heat_terms_w_m2
    net_candidate = sum(candidate.values())
    hidden_heat = residual["inferred_heat_correction_w_m2"]
    payload: dict[str, Any] = {
        "window": window.as_dict(),
        "output_dir": str(window_root),
        "balance": aggregated.as_dict(),
        "ranked_heat_terms_w_m2": aggregated.ranked_heat_terms(),
        "ranked_vapour_terms_kg_m2_s": aggregated.ranked_vapour_terms(),
        "ranked_co2_terms_mg_m2_s": aggregated.ranked_co2_terms(),
        "candidate_heat_terms_w_m2": candidate,
        "net_candidate_heat_w_m2": net_candidate,
        "residual": residual,
    }
    heat_name, heat_value = aggregated.dominant_heat_term()
    payload["heat_interpretation"] = (
        f"dominant heat term: {heat_name} ({heat_value:+.3g} W/m2); "
        + _interpretation(heat_value, hidden_heat)
    )
    # How well do the un-routed canopy fluxes explain the hidden heat correction?
    if abs(hidden_heat) > 1e-9:
        explained = net_candidate / hidden_heat * 100.0
        payload["candidate_explains_hidden_percent"] = explained
        payload["candidate_interpretation"] = (
            f"un-routed canopy fluxes (transpiration latent + canopy radiation) net to "
            f"{net_candidate:+.3g} W/m2, explaining {explained:.0f}% of the inferred hidden "
            f"heat correction ({hidden_heat:+.3g} W/m2)"
        )
    return payload


def _write_report(payload: dict[str, Any], path: Path) -> None:
    lines = [
        "# Balance Decomposition Diagnostics",
        "",
        f"- Project: `{payload['project']}`",
        f"- Forcing source: `{payload['forcing_source']}`",
        f"- Windows: {len(payload['windows'])}",
        "",
    ]
    for window in payload["windows"]:
        info = window["window"]
        lines.append(f"## {info['label']}")
        lines.append("")
        lines.append(
            f"- Mean indoor RH: {info['mean_indoor_relative_humidity_percent']:.1f}% "
            f"(max {info['max_indoor_relative_humidity_percent']:.1f}%)"
        )
        if window.get("heat_interpretation"):
            lines.append(f"- {window['heat_interpretation']}")
        if window.get("candidate_interpretation"):
            lines.append(f"- {window['candidate_interpretation']}")
        residual = window.get("residual")
        if residual:
            lines.append(
                f"- Inferred hidden heat correction: {residual['inferred_heat_correction_w_m2']:+.3g} W/m2; "
                f"vapour source: {residual['inferred_vapour_source_kg_m2_s']:+.3g} kg/m2/s; "
                f"CO2 source: {residual['inferred_co2_source_mg_m2_s']:+.3g} mg/m2/s"
            )
        lines.append("")
        lines.append("| Balance | Term | Mean contribution |")
        lines.append("| --- | --- | ---: |")
        for name, value in window["ranked_heat_terms_w_m2"]:
            lines.append(f"| heat (W/m2) | {name} | {value:+.3g} |")
        for name, value in window["ranked_vapour_terms_kg_m2_s"]:
            lines.append(f"| vapour (kg/m2/s) | {name} | {value:+.3g} |")
        for name, value in window["ranked_co2_terms_mg_m2_s"]:
            lines.append(f"| CO2 (mg/m2/s) | {name} | {value:+.3g} |")
        for name, value in window.get("candidate_heat_terms_w_m2", {}).items():
            lines.append(f"| candidate heat (W/m2) | {name} | {value:+.3g} |")
        lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Decompose greenhouse balances on measured high-humidity windows")
    parser.add_argument("project", type=Path, help="path to a GreenFlux project.json")
    parser.add_argument("--installation", default=None, help="GreenLight installation, e.g. HPS or LED")
    parser.add_argument("--data-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/diagnostics/balance_decomposition"))
    parser.add_argument("--period-days", type=float, default=1.0)
    parser.add_argument("--stride-days", type=float, default=1.0)
    parser.add_argument("--top-n", type=int, default=3)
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
                records=records,
                output_root=args.output_dir,
                data_root=args.data_root,
            )
            for window in windows
        ],
    }
    json_path = args.output_dir / f"{project.project_id}_{installation.lower()}_balance_decomposition.json"
    report_path = args.output_dir / f"{project.project_id}_{installation.lower()}_balance_decomposition.md"
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_report(payload, report_path)
    print(f"json={json_path}")
    print(f"report={report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
