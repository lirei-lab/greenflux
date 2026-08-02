"""Generate validation figures for a calibrated GreenLight project.

Replays a project's baked measured-replay calibration over a contiguous window
(and a strided sweep across the whole dataset) and renders the figures that
actually verify simulator quality:

1. ``timeseries_overlay.png`` - simulated vs measured air temperature, relative
   humidity, vapour pressure and CO2 over a multi-day window, with a day/night
   shade and an actuator sub-panel. The basic tracking check.
2. ``parity.png`` - 1:1 simulated-vs-measured scatter per variable with RMSE,
   MAE and bias annotated. Separates bias (cloud offset) from spread.
3. ``error_trajectory.png`` - residual (simulated minus measured) over time per
   variable. Exposes drift and the night-time error shape.
4. ``period_rmse.png`` - RMSE per strided period across the ~112-day dataset,
   with the in-sample (training) window highlighted. The honesty/generalization
   figure: a large in-sample/out-of-sample gap means the headline is overfit.
5. ``regime_error.png`` - mean absolute error split by operating regime
   (day/night via solar radiation, humid/dry via measured RH). Shows where the
   residual error concentrates.

This drives the canonical GreenLight replay path; for the lighter ``greenflux
project-run`` forcing use the per-run ``climate.png`` from ``--plots`` instead.
Requires the external GreenLight dataset under ``data/raw/greenlight_led_hps``
and the ``plots`` extra (``uv run --extra plots python ...``).
"""

from __future__ import annotations

import argparse
import os
import statistics as st
from pathlib import Path

from greenflux.analysis.greenlight_periods import split_greenlight_records_into_periods
from greenflux.analysis.greenlight_validation import (
    GreenLightCalibrationParameters,
    simulate_greenlight_open_loop,
)
from greenflux.io.calibration_data import load_greenlight_raw_records
from greenflux.projects.schema import GreenhouseProject
from greenflux.projects.store import load_project

RECORDS_PER_DAY = 288  # 5-minute cadence

# (sample-prefix, metrics-key, label, unit)
VARIABLES = (
    ("air_temperature_c", "air_temperature_c", "air temperature", "C"),
    ("relative_humidity_percent", "relative_humidity_percent", "relative humidity", "%"),
    ("vapour_pressure_pa", "vapour_pressure_pa", "vapour pressure", "Pa"),
    ("co2_ppm", "co2_ppm", "CO2", "ppm"),
)


def _profile_parameters(project: GreenhouseProject, name: str = "measured_replay") -> GreenLightCalibrationParameters:
    profile = project.calibration_profile(name)
    return GreenLightCalibrationParameters(
        **{field: getattr(profile, field) for field in GreenLightCalibrationParameters.__dataclass_fields__}
    )


def _simulate(period, *, installation, project, parameters, co2_setpoint_gain=0.0):
    """Replay one window with EVERY calibrated field, not a hand-listed subset.

    This used to enumerate ten parameters by hand and silently dropped the other fifteen --
    including `wind_pressure_coefficient`, `dynamic_condensation_enabled` and all five
    cover-condensation fields -- so anyone measuring the effect of one of those got "no
    difference" when the truth was "not passed". Building the kwargs from the dataclass makes a
    new calibration field reach this harness automatically, which is what
    `tests/test_replay_byte_stability.py` already did correctly.
    """

    kwargs = {
        name: getattr(parameters, name)
        for name in GreenLightCalibrationParameters.__dataclass_fields__
    }
    if co2_setpoint_gain:
        # Setpoint-tracking dosing and the calibrated pulse memory are ALTERNATIVE fixes for the
        # same defect -- the replay CO2 signal is a binary on/off status, not a flux -- and both
        # at once double-counts. Measured over 14 strided out-of-sample periods (2026-08-02):
        #
        #     mechanism                LED CO2 RMSE   HPS CO2 RMSE
        #     setpoint gain only            100.5 ppm      64.8 ppm
        #     calibrated memory only        243.9          364.1
        #     both                          288.4           95.4
        #     neither                       621.6          618.2
        #
        # The gain wins on both installations, so it takes precedence and the memory is
        # neutralised rather than silently compounded. Pass co2_setpoint_gain=0.0 to evaluate the
        # calibrated memory on its own.
        kwargs.update(
            co2_pulse_gain=0.0,
            co2_pulse_time_constant_s=300.0,
            co2_injection_timing_blend=0.0,
            co2_sensor_global_weight=1.0,
            co2_local_volume_fraction=1.0,
            co2_local_exchange_rate_s=0.0,
            co2_local_injection_capture_fraction=0.0,
        )
    return simulate_greenlight_open_loop(
        period,
        installation=installation,
        project=project,
        co2_setpoint_gain_mg_m2_s_per_ppm=co2_setpoint_gain,
        **kwargs,
    )


def _measured(sample, prefix):
    return getattr(sample, f"measured_{prefix}")


def _simulated(sample, prefix):
    return getattr(sample, f"simulated_{prefix}")


def _shade_night(ax, days, is_day):
    """Shade contiguous night spans (radiation at/near zero)."""
    start = None
    for index, day_flag in enumerate(is_day):
        if not day_flag and start is None:
            start = days[index]
        elif day_flag and start is not None:
            ax.axvspan(start, days[index], color="0.85", zorder=0, linewidth=0)
            start = None
    if start is not None:
        ax.axvspan(start, days[-1], color="0.85", zorder=0, linewidth=0)


def _plot_overlay(plt, samples, is_day, days, path, *, installation):
    fig, axes = plt.subplots(5, 1, figsize=(11, 12), sharex=True)
    for ax, (prefix, _key, label, unit) in zip(axes, VARIABLES):
        _shade_night(ax, days, is_day)
        ax.plot(days, [_measured(s, prefix) for s in samples], color="0.2", linewidth=1.3, label="measured")
        ax.plot(days, [_simulated(s, prefix) for s in samples], color="tab:red", linewidth=1.1, label="simulated")
        ax.set_ylabel(f"{label}\n[{unit}]")
        ax.legend(loc="upper right", fontsize=8, ncol=2)
    actuator = axes[4]
    actuator.plot(days, [s.lighting_power_w_m2 for s in samples], color="tab:orange", linewidth=1.0, label="lighting W/m2")
    actuator.plot(days, [s.heating_power_w_m2 for s in samples], color="tab:purple", linewidth=1.0, label="heating W/m2")
    actuator.set_ylabel("actuators\n[W/m2]")
    twin = actuator.twinx()
    twin.plot(days, [s.roof_opening for s in samples], color="tab:green", linewidth=1.0, linestyle="--", label="roof opening")
    twin.set_ylabel("roof opening [-]")
    twin.set_ylim(-0.05, 1.05)
    handles, labels = actuator.get_legend_handles_labels()
    th, tl = twin.get_legend_handles_labels()
    actuator.legend(handles + th, labels + tl, loc="upper right", fontsize=8, ncol=3)
    actuator.set_xlabel("time [days from window start]")
    fig.suptitle(f"{installation}: simulated vs measured climate (night shaded)")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def _plot_parity(plt, samples, metrics, path, *, installation):
    fig, axes = plt.subplots(2, 2, figsize=(10, 9))
    for ax, (prefix, key, label, unit) in zip(axes.flat, VARIABLES):
        measured = [_measured(s, prefix) for s in samples]
        simulated = [_simulated(s, prefix) for s in samples]
        ax.scatter(measured, simulated, s=6, alpha=0.35, color="tab:blue", edgecolors="none")
        lo = min(min(measured), min(simulated))
        hi = max(max(measured), max(simulated))
        ax.plot([lo, hi], [lo, hi], color="0.3", linewidth=1.0, linestyle="--")
        ax.set_xlabel(f"measured {label} [{unit}]")
        ax.set_ylabel(f"simulated {label} [{unit}]")
        m = metrics.get(key)
        if m is not None:
            ax.set_title(f"{label}: RMSE={m.rmse:.2f} MAE={m.mae:.2f} bias={m.bias:+.2f} {unit}", fontsize=9)
        ax.set_aspect("equal", adjustable="datalim")
    fig.suptitle(f"{installation}: simulated vs measured parity")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def _plot_error_trajectory(plt, samples, is_day, days, path, *, installation):
    fig, axes = plt.subplots(4, 1, figsize=(11, 10), sharex=True)
    for ax, (prefix, _key, label, unit) in zip(axes, VARIABLES):
        _shade_night(ax, days, is_day)
        residual = [_simulated(s, prefix) - _measured(s, prefix) for s in samples]
        ax.axhline(0.0, color="0.3", linewidth=0.8)
        ax.plot(days, residual, color="tab:red", linewidth=1.0)
        ax.set_ylabel(f"{label} error\n[{unit}]")
    axes[-1].set_xlabel("time [days from window start]")
    fig.suptitle(f"{installation}: residual (simulated - measured) over time")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def _plot_period_rmse(plt, periods, metrics_per_period, stride_days, path, *, installation):
    fig, axes = plt.subplots(2, 2, figsize=(11, 8))
    indices = list(range(len(metrics_per_period)))
    start_days = [index * stride_days for index in indices]
    for ax, (_prefix, key, label, unit) in zip(axes.flat, VARIABLES):
        values = [(m[key].rmse if m and key in m else None) for m in metrics_per_period]
        colors = ["tab:orange" if i == 0 else "tab:blue" for i in indices]
        plotted = [(d, v, c) for d, v, c in zip(start_days, values, colors) if v is not None]
        if plotted:
            xs, ys, cs = zip(*plotted)
            ax.bar(xs, ys, width=stride_days * 0.7, color=cs)
            oos = [v for i, v in enumerate(values) if i > 0 and v is not None]
            if oos:
                ax.axhline(st.mean(oos), color="tab:red", linewidth=1.0, linestyle="--",
                           label=f"OOS mean {st.mean(oos):.2f}")
                ax.legend(loc="upper right", fontsize=8)
        ax.set_title(f"{label} RMSE [{unit}]", fontsize=10)
        ax.set_xlabel("period start [days]")
        ax.set_ylabel(f"RMSE [{unit}]")
    fig.suptitle(f"{installation}: per-period RMSE across the dataset (orange = in-sample window)")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def _plot_regime_error(plt, samples, is_day, path, *, installation, humid_threshold):
    regimes = {
        "day": [s for s, d in zip(samples, is_day) if d],
        "night": [s for s, d in zip(samples, is_day) if not d],
        f"RH>={humid_threshold:g}": [s for s in samples if s.measured_relative_humidity_percent >= humid_threshold],
        f"RH<{humid_threshold:g}": [s for s in samples if s.measured_relative_humidity_percent < humid_threshold],
    }
    names = list(regimes)
    fig, axes = plt.subplots(2, 2, figsize=(11, 8))
    for ax, (prefix, _key, label, unit) in zip(axes.flat, VARIABLES):
        heights = []
        for name in names:
            bucket = regimes[name]
            if bucket:
                heights.append(st.mean(abs(_simulated(s, prefix) - _measured(s, prefix)) for s in bucket))
            else:
                heights.append(0.0)
        colors = ["tab:olive", "tab:blue", "tab:cyan", "tab:gray"]
        ax.bar(names, heights, color=colors)
        ax.set_title(f"{label} MAE by regime [{unit}]", fontsize=10)
        ax.set_ylabel(f"MAE [{unit}]")
        ax.tick_params(axis="x", labelrotation=15)
    fig.suptitle(f"{installation}: mean absolute error by operating regime")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def _is_day_flags(samples, records, *, radiation_threshold):
    radiation_by_time = {
        r.time_s: (r.global_radiation_w_m2 or 0.0) for r in records
    }
    return [radiation_by_time.get(s.time_s, 0.0) > radiation_threshold for s in samples]


def run(args) -> int:
    os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib-greenflux")
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib is required; install the 'plots' extra (uv run --extra plots ...)")
        return 1

    installation = args.installation
    project_path = args.project or Path(f"projects/greenlight_{installation.lower()}_bleiswijk/project.json")
    project = load_project(project_path)
    parameters = _profile_parameters(project, args.calibration_profile)

    records = load_greenlight_raw_records(args.data_root, installation=installation, limit=None)

    start = args.window_start_day * RECORDS_PER_DAY
    stop = start + args.analysis_days * RECORDS_PER_DAY + 1
    window = records[start:stop]
    if len(window) < 2:
        print(f"window is empty: dataset has {len(records)} records, requested start day {args.window_start_day}")
        return 1

    result = _simulate(
        window, installation=installation, project=project, parameters=parameters, co2_setpoint_gain=args.co2_setpoint_gain
    )
    samples = result.samples
    is_day = _is_day_flags(samples, window, radiation_threshold=args.radiation_threshold)
    t0 = samples[0].time_s
    days = [(s.time_s - t0) / 86400.0 for s in samples]

    overlay_stop = args.overlay_days * 86400.0
    overlay_idx = [i for i, d in enumerate(days) if d <= overlay_stop] or list(range(len(samples)))
    overlay_samples = [samples[i] for i in overlay_idx]
    overlay_is_day = [is_day[i] for i in overlay_idx]
    overlay_days = [days[i] for i in overlay_idx]

    periods = split_greenlight_records_into_periods(
        records, period_days=1.0, stride_days=args.stride_days, max_periods=args.max_periods
    )
    metrics_per_period = []
    for period in periods:
        try:
            period_result = _simulate(
                period, installation=installation, project=project, parameters=parameters, co2_setpoint_gain=args.co2_setpoint_gain
            )
            metrics_per_period.append(period_result.metrics)
        except Exception:
            metrics_per_period.append(None)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    overlay_path = args.output_dir / "timeseries_overlay.png"
    parity_path = args.output_dir / "parity.png"
    error_path = args.output_dir / "error_trajectory.png"
    period_path = args.output_dir / "period_rmse.png"
    regime_path = args.output_dir / "regime_error.png"

    _plot_overlay(plt, overlay_samples, overlay_is_day, overlay_days, overlay_path, installation=installation)
    _plot_parity(plt, samples, result.metrics, parity_path, installation=installation)
    _plot_error_trajectory(plt, samples, is_day, days, error_path, installation=installation)
    _plot_period_rmse(plt, periods, metrics_per_period, args.stride_days, period_path, installation=installation)
    _plot_regime_error(plt, samples, is_day, regime_path, installation=installation, humid_threshold=args.humid_threshold)

    for path in (overlay_path, parity_path, error_path, period_path, regime_path):
        print(f"figure={path}")
    for _prefix, key, label, unit in VARIABLES:
        m = result.metrics.get(key)
        if m is not None:
            print(f"{label}_rmse={m.rmse:.3g}{unit} bias={m.bias:+.3g}{unit}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate GreenLight validation figures")
    parser.add_argument("--installation", choices=("HPS", "LED"), default="HPS")
    parser.add_argument("--data-root", type=Path, default=Path("data/raw/greenlight_led_hps"))
    parser.add_argument("--project", type=Path, default=None, help="project.json; defaults per installation")
    parser.add_argument("--calibration-profile", type=str, default="measured_replay", help="calibration profile name to plot")
    parser.add_argument("--window-start-day", type=int, default=0, help="day offset for the contiguous analysis window")
    parser.add_argument("--analysis-days", type=int, default=7, help="length of the contiguous parity/error window")
    parser.add_argument(
        "--co2-setpoint-gain",
        type=float,
        default=0.03,
        help="CO2 dosing gain (mg/m2/s per ppm) tracking measured CO2; 0 = raw binary signal (inverted CO2)",
    )
    parser.add_argument("--overlay-days", type=float, default=3.0, help="zoom length for the time-series overlay")
    parser.add_argument("--stride-days", type=float, default=8.0, help="spacing between per-period RMSE windows")
    parser.add_argument("--max-periods", type=int, default=14, help="number of periods in the RMSE sweep")
    parser.add_argument("--radiation-threshold", type=float, default=5.0, help="W/m2 above which a sample counts as day")
    parser.add_argument("--humid-threshold", type=float, default=85.0, help="measured RH %% splitting humid/dry regimes")
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/diagnostics/validation_figures"))
    args = parser.parse_args()
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
