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
from greenflux.equations.psychrometrics import saturated_vapour_pressure
from greenflux.io.calibration_data import load_greenlight_raw_records
from greenflux.projects.schema import GreenhouseProject
from greenflux.projects.store import load_project

VARIABLES = ("air_temperature_c", "relative_humidity_percent", "vapour_pressure_pa", "co2_ppm")

# CAL-03 IVP audit arm (Plan 05-04). The coarse-explicit baseline is the documented
# "original single-step" behaviour (integration_substeps=1); the IVP arm uses the
# RESEARCH-recommended adaptive tolerances. Both run the SAME physics over the SAME
# windows so the only difference is the integrator.
_IVP_METHOD = "RK45"
_IVP_RELATIVE_TOLERANCE = 1e-6
_IVP_ABSOLUTE_TOLERANCE = 1e-9


def _default_ivp_options():
    """RESEARCH-recommended adaptive IVP tolerances (RK45, rtol 1e-6, atol 1e-9).

    Imported lazily so the audit module imports on a numpy-only core (scipy is the
    ``simulation`` extra); callers that request the IVP delta arm must have scipy.
    """

    from greenflux.simulators.scipy import ScipyIVPOptions

    return ScipyIVPOptions(
        method=_IVP_METHOD,
        relative_tolerance=_IVP_RELATIVE_TOLERANCE,
        absolute_tolerance=_IVP_ABSOLUTE_TOLERANCE,
    )


def _supersaturation_ringing_pa(result) -> float:
    """Condensation-ringing diagnostic: total supersaturation the path produced (Pa).

    This is symmetric across the two integrators, reading *only* existing reported
    diagnostics (no new clamp — anti-pattern guard / T-05-04-02):

    - Explicit fixed-step path: it HARD-CLIPS supersaturation each step, so the sampled
      state never sits above saturation; the ringing it experienced is the magnitude it
      had to remove, surfaced as
      ``explicit_vapour_pressure_supersaturation_clipping_total_pa``.
    - IVP path: it absorbs supersaturation through the smooth saturation-relaxation sink
      (DERIV-03) and never hard-clips, so the supersaturation it produced shows up as the
      residual excess above saturation in the sampled state — summed here from the
      samples.

    Summing both gives "how much supersaturation the path produced", so a larger value
    means more condensation ringing. This is a RELATIVE comparison of a diagnostic, NOT a
    sink/clip integral-equivalence claim (Pitfall 3).
    """

    clip_total = getattr(result, "explicit_vapour_pressure_supersaturation_clipping_total_pa", 0.0)
    residual_excess = 0.0
    for sample in result.samples:
        saturation_pa = saturated_vapour_pressure(sample.simulated_air_temperature_c)
        excess = sample.simulated_vapour_pressure_pa - saturation_pa
        if excess > 0.0:
            residual_excess += excess
    return clip_total + residual_excess


def _profile_parameters(project: GreenhouseProject) -> GreenLightCalibrationParameters:
    profile = project.calibration_profile("measured_replay")
    return GreenLightCalibrationParameters(
        **{name: getattr(profile, name) for name in GreenLightCalibrationParameters.__dataclass_fields__}
    )


def _evaluate_period(
    period,
    *,
    installation,
    project,
    parameters,
    co2_setpoint_gain=0.0,
    ivp_options=None,
    integration_substeps: int = 4,
) -> dict[str, float] | None:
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
            integration_substeps=integration_substeps,
            ivp_options=ivp_options,
        )
    # Narrowed from bare ``Exception`` (WR-03): a dropped window must only ever be a
    # genuine replay/solver failure (validation ``ValueError`` or a numeric solver
    # failure surfacing as ``ArithmeticError``/``RuntimeError``), never a masked
    # programming error such as a renamed-metric ``KeyError``.
    except (ValueError, ArithmeticError, RuntimeError):
        return None
    return {name: result.metrics[name].rmse for name in VARIABLES if name in result.metrics}


def _evaluate_period_dynamics(
    period,
    *,
    installation,
    project,
    parameters,
    co2_setpoint_gain=0.0,
    ivp_options=None,
    integration_substeps: int = 4,
) -> dict[str, float] | None:
    """Per-window venting-needle (increment RMSE) + condensation-ringing diagnostics.

    Venting-needle = ``dynamic_metrics()[var].increments.rmse`` (the increment-RMSE the
    docs tie to roof-vent "needles", Assumption A5). Condensation-ringing =
    ``_supersaturation_excess_pa`` (summed vapour-pressure excess above saturation).
    Returns a flat row keyed ``needle:<var>`` and ``ringing`` so the delta arm can pair
    the coarse-explicit and IVP passes window-by-window. Returns ``None`` if the replay
    raised (e.g. solver failure on a window), so a bad window drops out of both arms.
    """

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
            integration_substeps=integration_substeps,
            ivp_options=ivp_options,
        )
        dynamic = result.dynamic_metrics()
    # Narrowed from bare ``Exception`` (WR-03) — see ``_evaluate_period``.
    except (ValueError, ArithmeticError, RuntimeError):
        return None
    row: dict[str, float] = {}
    for name in VARIABLES:
        if name in dynamic:
            row[f"needle:{name}"] = dynamic[name].increments.rmse
    row["ringing"] = _supersaturation_ringing_pa(result)
    return row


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
    # WR-03: surface the drop count so a systematic solver failure shrinking the audit
    # sample is visible in the artifact rather than silently biasing the summary. The
    # set of *reported* (non-None) windows is unchanged.
    dropped = sum(1 for row in rows if row is None)
    return {
        "label": label,
        "summary": _summarize(rows),
        "window_count": len(rows),
        "dropped_window_count": dropped,
    }


def _relative_reduction(coarse: float, ivp: float) -> float:
    """Relative reduction of a non-negative diagnostic, coarse-explicit vs IVP.

    ``(coarse - ivp) / coarse``: positive when the IVP arm *reduces* the diagnostic
    (the documented adaptive gain), negative when IVP is worse on that signal — reported
    truthfully (Pitfall 3: this is a RELATIVE reduction, NOT a sink/clip equivalence
    claim). Returns 0.0 when the coarse baseline is ~0 (nothing to reduce).
    """

    if abs(coarse) < 1e-12:
        return 0.0
    return (coarse - ivp) / coarse


def _audit_delta_arm(
    periods,
    *,
    installation: str,
    project: GreenhouseProject,
    parameters: GreenLightCalibrationParameters,
    co2_setpoint_gain: float,
    ivp_options,
) -> dict[str, Any]:
    """Coarse-explicit (300 s, integration_substeps=1) vs IVP needle/ringing deltas.

    Runs two passes per window — a coarse-explicit baseline (the documented original
    single-step behaviour) and an IVP arm — and reports the venting-needle reduction
    per variable (increment-RMSE) plus the condensation-ringing reduction
    (supersaturation excess), each as both an absolute mean and a relative reduction
    (coarse minus IVP). Only windows where BOTH arms succeeded are paired.
    """

    coarse_rows = [
        _evaluate_period_dynamics(
            period,
            installation=installation,
            project=project,
            parameters=parameters,
            co2_setpoint_gain=co2_setpoint_gain,
            ivp_options=None,
            integration_substeps=1,  # _COARSE_EXPLICIT_SUBSTEPS: documented original single-step baseline
        )
        for period in periods
    ]
    ivp_rows = [
        _evaluate_period_dynamics(
            period,
            installation=installation,
            project=project,
            parameters=parameters,
            co2_setpoint_gain=co2_setpoint_gain,
            ivp_options=ivp_options,
        )
        for period in periods
    ]
    paired = [(c, i) for c, i in zip(coarse_rows, ivp_rows) if c is not None and i is not None]
    # WR-03: a window only contributes to the delta arm if BOTH passes succeeded;
    # count the drops per arm and the unpaired total so a high failure rate is visible.
    coarse_dropped = sum(1 for row in coarse_rows if row is None)
    ivp_dropped = sum(1 for row in ivp_rows if row is None)

    needle_reduction: dict[str, Any] = {}
    for name in VARIABLES:
        key = f"needle:{name}"
        deltas = [
            {
                "coarse_increment_rmse": c[key],
                "ivp_increment_rmse": i[key],
                "absolute_reduction": c[key] - i[key],
                "relative_reduction": _relative_reduction(c[key], i[key]),
            }
            for c, i in paired
            if key in c and key in i
        ]
        if not deltas:
            continue
        needle_reduction[name] = {
            "window_count": len(deltas),
            "coarse_increment_rmse_mean": st.mean(d["coarse_increment_rmse"] for d in deltas),
            "ivp_increment_rmse_mean": st.mean(d["ivp_increment_rmse"] for d in deltas),
            "absolute_reduction_mean": st.mean(d["absolute_reduction"] for d in deltas),
            "relative_reduction_mean": st.mean(d["relative_reduction"] for d in deltas),
        }

    ringing_pairs = [(c["ringing"], i["ringing"]) for c, i in paired if "ringing" in c and "ringing" in i]
    ringing_reduction: dict[str, Any] = {}
    if ringing_pairs:
        ringing_reduction = {
            "window_count": len(ringing_pairs),
            "coarse_supersaturation_excess_pa_mean": st.mean(c for c, _ in ringing_pairs),
            "ivp_supersaturation_excess_pa_mean": st.mean(i for _, i in ringing_pairs),
            "absolute_reduction_mean": st.mean(c - i for c, i in ringing_pairs),
            "relative_reduction_mean": st.mean(_relative_reduction(c, i) for c, i in ringing_pairs),
        }

    return {
        "needle_reduction": needle_reduction,
        "ringing_reduction": ringing_reduction,
        "window_count": len(periods),
        "paired_window_count": len(paired),
        "coarse_dropped_window_count": coarse_dropped,
        "ivp_dropped_window_count": ivp_dropped,
    }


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
    run_ivp_delta: bool = True,
    ivp_options=None,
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
    block: dict[str, Any] = {
        "installation": installation,
        "period_days": period_days,
        "stride_days": stride_days,
        "arms": arms,
    }
    if run_ivp_delta:
        # CAL-03: coarse 300 s explicit vs IVP venting-needle + condensation-ringing
        # deltas over the same windows. Threading these onto the installation block (not
        # an arm) is what the Plan-05-04 audit-delta-key test asserts and what the JSON
        # payload exposes for both HPS and LED.
        options = ivp_options if ivp_options is not None else _default_ivp_options()
        delta = _audit_delta_arm(
            periods,
            installation=installation,
            project=project,
            parameters=_profile_parameters(project),
            co2_setpoint_gain=co2_setpoint_gain,
            ivp_options=options,
        )
        block["needle_reduction"] = delta["needle_reduction"]
        block["ringing_reduction"] = delta["ringing_reduction"]
    return block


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


def _write_ivp_audit_report(blocks: dict[str, dict[str, Any]], path: Path, *, max_periods: int, stride_days: float) -> None:
    """Human-readable IVP-vs-coarse-300s adaptive-accuracy delta table (CAL-03).

    Positive reductions mean the IVP arm reduces the venting-needle (increment RMSE) or
    the condensation-ringing (supersaturation excess) versus the coarse 300 s explicit
    baseline. Reductions are RELATIVE (coarse minus IVP, normalized) — they are NOT a
    sink/clip integral-equivalence claim (Pitfall 3). Negative values are reported
    honestly (IVP worse on that signal/window).
    """

    lines = [
        "# IVP Adaptive-Accuracy Audit (CAL-03)",
        "",
        f"14-window strided OOS audit: coarse 300 s explicit (`integration_substeps=1`) vs IVP "
        f"(`RK45`, rtol 1e-6, atol 1e-9), `--max-periods {max_periods} --stride-days {stride_days:g}`.",
        "",
        "Reductions are IVP-vs-coarse-explicit RELATIVE reductions (positive = IVP reduces the "
        "needle/ringing). Not a sink/clip equivalence claim (Pitfall 3).",
        "",
    ]
    for installation in sorted(blocks):
        block = blocks[installation]
        lines.append(f"## {installation}")
        lines.append("")
        lines.append("### Venting-needle reduction (increment RMSE)")
        lines.append("")
        lines.append("| variable | windows | coarse incr-RMSE | IVP incr-RMSE | abs. reduction | rel. reduction |")
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: |")
        needle = block.get("needle_reduction", {})
        for name in VARIABLES:
            stats = needle.get(name)
            if not stats:
                continue
            lines.append(
                f"| {name} | {stats['window_count']} | {stats['coarse_increment_rmse_mean']:.4g} "
                f"| {stats['ivp_increment_rmse_mean']:.4g} | {stats['absolute_reduction_mean']:.4g} "
                f"| {stats['relative_reduction_mean']:.2%} |"
            )
        lines.append("")
        lines.append("### Condensation-ringing reduction (supersaturation produced)")
        lines.append("")
        lines.append(
            "Coarse = explicit hard-clip magnitude removed; IVP = residual supersaturation above "
            "saturation (smooth relaxation sink, no hard clip). Both = total supersaturation the path produced."
        )
        lines.append("")
        lines.append("| windows | coarse supersat (Pa) | IVP supersat (Pa) | abs. reduction (Pa) | rel. reduction |")
        lines.append("| ---: | ---: | ---: | ---: | ---: |")
        ringing = block.get("ringing_reduction", {})
        if ringing:
            lines.append(
                f"| {ringing['window_count']} | {ringing['coarse_supersaturation_excess_pa_mean']:.4g} "
                f"| {ringing['ivp_supersaturation_excess_pa_mean']:.4g} "
                f"| {ringing['absolute_reduction_mean']:.4g} | {ringing['relative_reduction_mean']:.2%} |"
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
    parser.add_argument(
        "--ivp",
        action="store_true",
        help="run the coarse-300s-explicit vs IVP venting-needle + condensation-ringing delta audit "
        "(CAL-03) and write outputs/calibration/ivp_audit_14window.{json,md}",
    )
    args = parser.parse_args()

    installations = args.installation or ["HPS", "LED"]

    if args.ivp:
        # CAL-03 deliverable: the 14-window IVP-vs-coarse-explicit adaptive-accuracy
        # audit. Top-level {installation: block} map carrying per-variable
        # needle_reduction + ringing_reduction for both HPS and LED.
        blocks = {
            installation: _run_installation(
                installation,
                data_root=args.data_root,
                project_path=args.project or Path(f"projects/greenlight_{installation.lower()}_bleiswijk/project.json"),
                alt_parameters=args.alt_parameters,
                period_days=args.period_days,
                stride_days=args.stride_days,
                max_periods=args.max_periods,
                canopy_node=args.canopy_node,
                co2_setpoint_gain=args.co2_setpoint_gain,
                run_ivp_delta=True,
            )
            for installation in installations
        }
        out_dir = Path("outputs/calibration")
        out_dir.mkdir(parents=True, exist_ok=True)
        json_path = out_dir / "ivp_audit_14window.json"
        report_path = out_dir / "ivp_audit_14window.md"
        json_path.write_text(json.dumps(blocks, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        _write_ivp_audit_report(blocks, report_path, max_periods=args.max_periods, stride_days=args.stride_days)
        print(f"json={json_path}")
        print(f"report={report_path}")
        return 0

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
                run_ivp_delta=False,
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
