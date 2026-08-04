"""Validate the greenhouse unit model against the GreenLight LED/HPS dataset."""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path
from statistics import mean

from greenflux.analysis.metrics import DynamicRegressionMetrics, RegressionMetrics

from greenflux.analysis.greenlight_metrics import (
    _metrics,
    _metrics_objective_score,
    _regime_objective_score,
    _regime_samples,
    _residual_objective_score,
    greenlight_dynamic_metrics,
    greenlight_regime_metrics,
    greenlight_regime_sample_counts,
)

from greenflux.analysis.greenlight_types import (
    GreenLightCalibrationObjective,
    GreenLightCalibrationParameters,
    GreenLightCalibrationSplitResult,
    GreenLightFidelityTargets,
    GreenLightHumidityControlCommand,
    GreenLightHumidityControlInferenceSample,
    GreenLightIVPDriftCheck,
    GreenLightReplayCalibrationResult,
    GreenLightResidualAttributionSample,
    GreenLightResidualStats,
    GreenLightResidualSummary,
    GreenLightSimulationSample,
    GreenLightValidationResult,
    _defined,
    _fraction,
    _humidity_controls_by_time,
    _required,
    greenlight_residual_attribution,
    greenlight_residual_summary,
    infer_greenlight_humidity_control_schedule,
    load_greenlight_humidity_control_schedule,
)

from greenflux.analysis.greenlight_replay import (
    GREENLIGHT_CO2_CAPACITY_MG_M2_S,
    GREENLIGHT_CO2_TANK_CAPACITY_MG_S,
    GREENLIGHT_FLOOR_AREA_M2,
    IVP_DRIFT_RMSE_REL_TOL,
    _co2_replay_signal,
    _co2_setpoint_dose_mg_m2_s,
    _cover_condensation_kg_m2_s,
    _greenlight_oos_mean_rmse,
    _greenlight_open_loop_param_kwargs,
    _greenlight_pipe_heating_w_m2,
    _inputs_from_record,
    _project_with_greenlight_calibration,
    _record_has_replay_fields,
    _sample_from_state,
    build_greenlight_project,
    greenlight_ivp_drift_check,
    simulate_greenlight_open_loop,
)

from greenflux.analysis.greenlight_calibration import (
    _co2_mixing_candidate_fields,
    _cover_condensation_candidate_fields,
    _cover_condensation_envelope_candidate_fields,
    _greenlight_parameters_from_dict,
    _greenlight_parameters_payload,
    _refine_environment_parameters_with_scipy,
    _require_candidates,
    _require_co2_mixing_candidates,
    _require_cover_condensation_candidates,
    calibrate_and_validate_greenlight,
    calibrate_greenlight_environment,
    calibrate_greenlight_parameters,
    calibrate_greenlight_replay,
    choose_climate_parameters,
    choose_co2_injection_duty_factor,
    choose_condensation_multiplier,
    choose_effective_envelope_u,
    choose_pipe_heat_transfer_multiplier,
    filter_greenlight_replay_records,
    split_calibration_records,
    validate_greenlight_with_parameters,
)


def write_greenlight_replay_calibration_outputs(
    result: GreenLightReplayCalibrationResult,
    output_dir: str | Path,
) -> tuple[Path, Path, Path]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    parameters_path = output_path / "parameters.json"
    report_path = output_path / "calibration_report.md"
    csv_path, _validation_report = write_greenlight_validation_outputs(result.validation, output_path / "validation")
    parameters_payload = {
        "installation": result.installation,
        "score": result.score,
        "valid_record_count": result.valid_record_count,
        "dropped_record_count": result.dropped_record_count,
        "optimizer": {
            "backend": result.optimizer_backend,
            "message": result.optimizer_message,
            "evaluations": result.optimizer_evaluations,
        },
        "objective": {
            "temperature_weight": result.objective.temperature_weight,
            "humidity_weight": result.objective.humidity_weight,
            "vapour_pressure_weight": result.objective.vapour_pressure_weight,
            "co2_weight": result.objective.co2_weight,
            "heat_residual_weight": result.objective.heat_residual_weight,
            "vapour_residual_weight": result.objective.vapour_residual_weight,
            "co2_residual_weight": result.objective.co2_residual_weight,
            "temperature_scale_c": result.objective.temperature_scale_c,
            "humidity_scale_percent": result.objective.humidity_scale_percent,
            "vapour_pressure_scale_pa": result.objective.vapour_pressure_scale_pa,
            "co2_scale_ppm": result.objective.co2_scale_ppm,
            "heat_residual_scale_w_m2": result.objective.heat_residual_scale_w_m2,
            "vapour_residual_scale_kg_m2_s": result.objective.vapour_residual_scale_kg_m2_s,
            "co2_residual_scale_mg_m2_s": result.objective.co2_residual_scale_mg_m2_s,
            "regime_weight": result.objective.regime_weight,
        },
        "parameters": _greenlight_parameters_payload(result.parameters),
        "score_history": [
            {
                "step": step,
                "score": score,
                "parameters": _greenlight_parameters_payload(parameters),
            }
            for step, score, parameters in result.score_history
        ],
        "regime_metrics": _metrics_payload(result.validation.regime_metrics()),
        "residual_attribution": result.validation.residual_summary().as_dict(),
    }
    parameters_path.write_text(json.dumps(parameters_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_replay_calibration_report(result, report_path, validation_csv=csv_path)
    return parameters_path, report_path, csv_path


def write_greenlight_validation_outputs(result: GreenLightValidationResult, output_dir: str | Path) -> tuple[Path, Path]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    csv_path = output_path / "timeseries.csv"
    residuals_path = output_path / "residuals.csv"
    humidity_controls_path = output_path / "humidity_control_inference.csv"
    report_path = output_path / "report.md"
    plot_path = output_path / "comparison.png"
    _write_samples_csv(result.samples, csv_path)
    _write_residuals_csv(result.residual_attribution(), residuals_path)
    _write_humidity_control_inference_csv(result.humidity_control_inference(), humidity_controls_path)
    plot_written = _write_comparison_plot(result.samples, plot_path)
    _write_report(result, report_path, plot_written=plot_written)
    return csv_path, report_path


def _write_samples_csv(samples: tuple[GreenLightSimulationSample, ...], path: Path) -> None:
    fieldnames = tuple(GreenLightSimulationSample.__dataclass_fields__)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for sample in samples:
            writer.writerow({name: getattr(sample, name) for name in fieldnames})


def _write_residuals_csv(samples: tuple[GreenLightResidualAttributionSample, ...], path: Path) -> None:
    fieldnames = tuple(GreenLightResidualAttributionSample.__dataclass_fields__)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for sample in samples:
            writer.writerow({name: getattr(sample, name) for name in fieldnames})


def _write_humidity_control_inference_csv(samples: tuple[GreenLightHumidityControlInferenceSample, ...], path: Path) -> None:
    fieldnames = tuple(GreenLightHumidityControlInferenceSample.__dataclass_fields__)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for sample in samples:
            writer.writerow({name: getattr(sample, name) for name in fieldnames})


def _write_report(result: GreenLightValidationResult, path: Path, *, plot_written: bool = False) -> None:
    lines = [
        "# GreenLight Real-Data Validation",
        "",
        f"- Installation: `{result.installation}`",
        f"- Project: `{result.project.project_id}`",
        f"- Samples: {len(result.samples)}",
        f"- Pipe heat transfer multiplier: {result.pipe_heat_transfer_multiplier:.3g}",
        f"- Effective envelope U: {result.effective_envelope_u_w_m2_k:.3g} W m-2 K-1",
        f"- Ventilation opening scale: {result.ventilation_opening_scale:.3g}",
        f"- Vent area multiplier: {result.vent_area_multiplier:.3g}",
        f"- Vent discharge coefficient: {result.vent_discharge_coefficient:.3g}",
        f"- Vent flow resistance coefficient: {result.vent_flow_resistance_coefficient:.3g}",
        f"- CO2 capacity multiplier: {result.co2_capacity_multiplier:.3g}",
        f"- CO2 ventilation loss multiplier: {result.co2_ventilation_loss_multiplier:.3g}",
        f"- CO2 injection timing blend: {result.co2_injection_timing_blend:.3g}",
        f"- CO2 pulse gain: {result.co2_pulse_gain:.3g}",
        f"- CO2 pulse time constant: {result.co2_pulse_time_constant_s:.3g} s",
        f"- CO2 local volume fraction: {result.co2_local_volume_fraction:.3g}",
        f"- CO2 local exchange rate: {result.co2_local_exchange_rate_s:.3g} s-1",
        f"- CO2 local injection capture fraction: {result.co2_local_injection_capture_fraction:.3g}",
        f"- CO2 sensor global weight: {result.co2_sensor_global_weight:.3g}",
        f"- Dynamic cover condensation enabled: {result.dynamic_condensation_enabled}",
        f"- Cover condensation area fraction: {result.cover_condensation_area_fraction:.3g}",
        f"- Cover condensation air temperature weight: {result.cover_condensation_air_temperature_weight:.3g}",
        f"- Cover condensation time constant: {result.cover_condensation_time_constant_s:.3g} s",
        f"- Cover condensation base heat exchange: {result.cover_condensation_heat_exchange_base_w_m2_k:.3g} W m-2 K-1",
        f"- Cover condensation wind heat exchange gain: {result.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s:.3g} W m-2 K-1 per m s-1",
        f"- CO2 injection duty factor: {result.co2_injection_duty_factor:.3g}",
        f"- Condensation multiplier: {result.condensation_multiplier:.3g}",
        f"- Assessment: **{result.assessment()}**",
        "",
        "| Variable | RMSE | MAE | Bias | Mean observed | Mean simulated |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for variable, metrics in result.metrics.items():
        lines.append(
            f"| `{variable}` | {metrics.rmse:.3g} | {metrics.mae:.3g} | {metrics.bias:.3g} | "
            f"{metrics.mean_observed:.3g} | {metrics.mean_predicted:.3g} |"
        )
    _append_dynamic_metrics_table(lines, result.dynamic_metrics())
    _append_residual_attribution_table(lines, result.residual_summary())
    _append_humidity_control_inference_table(lines, result.humidity_control_inference())
    _append_regime_metrics_table(lines, result.regime_metrics())
    if plot_written:
        lines.extend(["", "## Plot", "", "![Measured versus simulated comparison](comparison.png)"])
    lines.extend(
        [
            "",
            "## Interpretation",
            "",
            "This is an open-loop comparison driven by measured weather and measured actuator states.",
            "The heating input uses GreenLight pipe lengths and diameters with a calibrated heat-transfer multiplier.",
            "The envelope U is an effective compartment value that accounts for roof exposure and neighbouring indoor boundaries.",
            "Ventilation uses measured vent positions with a bounded effective-opening scale.",
            "CO2 injection uses the documented 720 mg/s per compartment capacity and a fitted duty factor for momentary on/off samples.",
            "Condensation is represented as a physically signed vapour sink to an estimated cover temperature.",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_greenlight_calibration_split_report(result: GreenLightCalibrationSplitResult, output_dir: str | Path) -> Path:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    report_path = output_path / "calibration_report.md"
    lines = [
        "# GreenLight Train/Validation Calibration",
        "",
        f"- Installation: `{result.installation}`",
        f"- Pipe heat transfer multiplier: {result.parameters.pipe_heat_transfer_multiplier:.3g}",
        f"- Effective envelope U: {result.parameters.effective_envelope_u_w_m2_k:.3g} W m-2 K-1",
        f"- Ventilation opening scale: {result.parameters.ventilation_opening_scale:.3g}",
        f"- Vent area multiplier: {result.parameters.vent_area_multiplier:.3g}",
        f"- Vent discharge coefficient: {result.parameters.vent_discharge_coefficient:.3g}",
        f"- Vent flow resistance coefficient: {result.parameters.vent_flow_resistance_coefficient:.3g}",
        f"- CO2 capacity multiplier: {result.parameters.co2_capacity_multiplier:.3g}",
        f"- CO2 ventilation loss multiplier: {result.parameters.co2_ventilation_loss_multiplier:.3g}",
        f"- CO2 injection timing blend: {result.parameters.co2_injection_timing_blend:.3g}",
        f"- CO2 pulse gain: {result.parameters.co2_pulse_gain:.3g}",
        f"- CO2 pulse time constant: {result.parameters.co2_pulse_time_constant_s:.3g} s",
        f"- CO2 local volume fraction: {result.parameters.co2_local_volume_fraction:.3g}",
        f"- CO2 local exchange rate: {result.parameters.co2_local_exchange_rate_s:.3g} s-1",
        f"- CO2 local injection capture fraction: {result.parameters.co2_local_injection_capture_fraction:.3g}",
        f"- CO2 sensor global weight: {result.parameters.co2_sensor_global_weight:.3g}",
        f"- Dynamic cover condensation enabled: {result.parameters.dynamic_condensation_enabled}",
        f"- Cover condensation area fraction: {result.parameters.cover_condensation_area_fraction:.3g}",
        f"- Cover condensation air temperature weight: {result.parameters.cover_condensation_air_temperature_weight:.3g}",
        f"- Cover condensation time constant: {result.parameters.cover_condensation_time_constant_s:.3g} s",
        f"- Cover condensation base heat exchange: {result.parameters.cover_condensation_heat_exchange_base_w_m2_k:.3g} W m-2 K-1",
        f"- Cover condensation wind heat exchange gain: {result.parameters.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s:.3g} W m-2 K-1 per m s-1",
        f"- CO2 injection duty factor: {result.parameters.co2_injection_duty_factor:.3g}",
        f"- Condensation multiplier: {result.parameters.condensation_multiplier:.3g}",
        "",
        "| Split | Variable | RMSE | MAE | Bias | Mean observed | Mean simulated | Assessment |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for split_name, split_result in (("train", result.train), ("validation", result.validation)):
        for variable, metrics in split_result.metrics.items():
            lines.append(
                f"| {split_name} | `{variable}` | {metrics.rmse:.3g} | {metrics.mae:.3g} | {metrics.bias:.3g} | "
                f"{metrics.mean_observed:.3g} | {metrics.mean_predicted:.3g} | {split_result.assessment()} |"
            )
    _append_regime_metrics_table(lines, result.validation.regime_metrics())
    lines.extend(
        [
            "",
            "## Notes",
            "",
            "Parameters are fitted only on the train split and reused unchanged on the validation split.",
            "This report is intended to expose overfitting and parameter identifiability issues before deeper model changes.",
        ]
    )
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_path


def _write_comparison_plot(samples: tuple[GreenLightSimulationSample, ...], path: Path) -> bool:
    try:
        os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib-cache")
        import matplotlib

        matplotlib.use("Agg")
        from matplotlib import pyplot as plt
    except ModuleNotFoundError:
        return False

    hours = tuple(sample.time_s / 3600.0 for sample in samples)
    fig, axes = plt.subplots(4, 1, figsize=(10, 10), sharex=True)
    series = (
        (
            "Air temperature (C)",
            tuple(sample.measured_air_temperature_c for sample in samples),
            tuple(sample.simulated_air_temperature_c for sample in samples),
        ),
        (
            "Relative humidity (%)",
            tuple(sample.measured_relative_humidity_percent for sample in samples),
            tuple(sample.simulated_relative_humidity_percent for sample in samples),
        ),
        (
            "Vapour pressure (Pa)",
            tuple(sample.measured_vapour_pressure_pa for sample in samples),
            tuple(sample.simulated_vapour_pressure_pa for sample in samples),
        ),
        (
            "CO2 (ppm)",
            tuple(sample.measured_co2_ppm for sample in samples),
            tuple(sample.simulated_co2_ppm for sample in samples),
        ),
    )
    for axis, (label, measured, simulated) in zip(axes, series, strict=True):
        axis.plot(hours, measured, label="measured", color="#1f77b4", linewidth=1.4)
        axis.plot(hours, simulated, label="simulated", color="#d62728", linewidth=1.4)
        axis.set_ylabel(label)
        axis.grid(True, alpha=0.25)
    axes[-1].set_xlabel("Time (h)")
    axes[0].legend(loc="best")
    fig.tight_layout()
    fig.savefig(path, dpi=140)
    plt.close(fig)
    return True


def _write_replay_calibration_report(
    result: GreenLightReplayCalibrationResult,
    path: Path,
    *,
    validation_csv: Path,
) -> None:
    lines = [
        "# GreenLight Measured-Replay Calibration",
        "",
        f"- Installation: `{result.installation}`",
        f"- Objective score: {result.score:.4g}",
        f"- Valid records: {result.valid_record_count}",
        f"- Dropped records: {result.dropped_record_count}",
        f"- Validation CSV: `{validation_csv}`",
    ]
    if result.optimizer_backend:
        lines.append(f"- Optimizer: `{result.optimizer_backend}`")
        lines.append(f"- Optimizer evaluations: {result.optimizer_evaluations}")
        if result.optimizer_message:
            lines.append(f"- Optimizer message: {result.optimizer_message}")
    lines.extend(
        [
            "",
            "## Objective",
            "",
            f"- Temperature weight: {result.objective.temperature_weight:.3g}",
            f"- Humidity weight: {result.objective.humidity_weight:.3g}",
            f"- Vapour pressure weight: {result.objective.vapour_pressure_weight:.3g}",
            f"- CO2 weight: {result.objective.co2_weight:.3g}",
            f"- Heat residual weight: {result.objective.heat_residual_weight:.3g}",
            f"- Vapour residual weight: {result.objective.vapour_residual_weight:.3g}",
            f"- CO2 residual weight: {result.objective.co2_residual_weight:.3g}",
            "",
            "## Parameters",
            "",
            f"- Pipe heat transfer multiplier: {result.parameters.pipe_heat_transfer_multiplier:.3g}",
            f"- Effective envelope U: {result.parameters.effective_envelope_u_w_m2_k:.3g} W m-2 K-1",
            f"- Ventilation opening scale: {result.parameters.ventilation_opening_scale:.3g}",
            f"- Vent area multiplier: {result.parameters.vent_area_multiplier:.3g}",
            f"- Vent discharge coefficient: {result.parameters.vent_discharge_coefficient:.3g}",
            f"- Vent flow resistance coefficient: {result.parameters.vent_flow_resistance_coefficient:.3g}",
            f"- CO2 capacity multiplier: {result.parameters.co2_capacity_multiplier:.3g}",
            f"- CO2 ventilation loss multiplier: {result.parameters.co2_ventilation_loss_multiplier:.3g}",
            f"- CO2 injection timing blend: {result.parameters.co2_injection_timing_blend:.3g}",
            f"- CO2 pulse gain: {result.parameters.co2_pulse_gain:.3g}",
            f"- CO2 pulse time constant: {result.parameters.co2_pulse_time_constant_s:.3g} s",
            f"- CO2 local volume fraction: {result.parameters.co2_local_volume_fraction:.3g}",
            f"- CO2 local exchange rate: {result.parameters.co2_local_exchange_rate_s:.3g} s-1",
            f"- CO2 local injection capture fraction: {result.parameters.co2_local_injection_capture_fraction:.3g}",
            f"- CO2 sensor global weight: {result.parameters.co2_sensor_global_weight:.3g}",
            f"- Dynamic cover condensation enabled: {result.parameters.dynamic_condensation_enabled}",
            f"- Cover condensation area fraction: {result.parameters.cover_condensation_area_fraction:.3g}",
            f"- Cover condensation air temperature weight: {result.parameters.cover_condensation_air_temperature_weight:.3g}",
            f"- Cover condensation time constant: {result.parameters.cover_condensation_time_constant_s:.3g} s",
            f"- Cover condensation base heat exchange: {result.parameters.cover_condensation_heat_exchange_base_w_m2_k:.3g} W m-2 K-1",
            f"- Cover condensation wind heat exchange gain: {result.parameters.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s:.3g} W m-2 K-1 per m s-1",
            f"- CO2 injection duty factor: {result.parameters.co2_injection_duty_factor:.3g}",
            f"- Condensation multiplier: {result.parameters.condensation_multiplier:.3g}",
            "",
            "## Metrics",
            "",
            "| Variable | RMSE | MAE | Bias | Mean observed | Mean simulated |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for variable, metrics in result.validation.metrics.items():
        lines.append(
            f"| `{variable}` | {metrics.rmse:.3g} | {metrics.mae:.3g} | {metrics.bias:.3g} | "
            f"{metrics.mean_observed:.3g} | {metrics.mean_predicted:.3g} |"
        )
    _append_regime_metrics_table(lines, result.validation.regime_metrics())
    if result.score_history:
        lines.extend(
            [
                "",
                "## Score History",
                "",
                "| Step | Score | Pipe multiplier | Effective U | Opening gain | Area multiplier | Cd | Flow resistance | CO2 capacity | CO2 vent loss | CO2 timing | CO2 pulse gain | CO2 pulse tau | CO2 local volume | CO2 local exchange | CO2 local capture | CO2 sensor global | Dynamic condensation | Cover area | Cover air weight | Cover tau | Cover h base | Cover h wind | CO2 duty | Condensation |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for step, score, parameters in result.score_history:
            lines.append(
                f"| `{step}` | {score:.4g} | {parameters.pipe_heat_transfer_multiplier:.3g} | "
                f"{parameters.effective_envelope_u_w_m2_k:.3g} | {parameters.ventilation_opening_scale:.3g} | "
                f"{parameters.vent_area_multiplier:.3g} | {parameters.vent_discharge_coefficient:.3g} | "
                f"{parameters.vent_flow_resistance_coefficient:.3g} | "
                f"{parameters.co2_capacity_multiplier:.3g} | {parameters.co2_ventilation_loss_multiplier:.3g} | "
                f"{parameters.co2_injection_timing_blend:.3g} | "
                f"{parameters.co2_pulse_gain:.3g} | {parameters.co2_pulse_time_constant_s:.3g} | "
                f"{parameters.co2_local_volume_fraction:.3g} | {parameters.co2_local_exchange_rate_s:.3g} | "
                f"{parameters.co2_local_injection_capture_fraction:.3g} | {parameters.co2_sensor_global_weight:.3g} | "
                f"{parameters.dynamic_condensation_enabled} | {parameters.cover_condensation_area_fraction:.3g} | "
                f"{parameters.cover_condensation_air_temperature_weight:.3g} | "
                f"{parameters.cover_condensation_time_constant_s:.3g} | "
                f"{parameters.cover_condensation_heat_exchange_base_w_m2_k:.3g} | "
                f"{parameters.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s:.3g} | "
                f"{parameters.co2_injection_duty_factor:.3g} | {parameters.condensation_multiplier:.3g} |"
            )
    lines.extend(
        [
            "",
            "## Replay Inputs",
            "",
            "The replay uses measured outdoor weather and measured actuator states from the GreenLight raw dataset:",
            "vent openings, screen positions, lighting fraction, pipe temperatures and CO2 injection state.",
            "Records missing required outdoor or indoor target variables are removed before calibration.",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _append_regime_metrics_table(lines: list[str], regime_metrics: dict[str, dict[str, RegressionMetrics]]) -> None:
    if not regime_metrics:
        return
    lines.extend(
        [
            "",
            "## Operating Regime Diagnostics",
            "",
            "| Regime | Variable | Samples | RMSE | MAE | Bias | Mean observed | Mean simulated |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for regime_name, metrics_by_variable in regime_metrics.items():
        for variable, metrics in metrics_by_variable.items():
            lines.append(
                f"| `{regime_name}` | `{variable}` | {metrics.count} | {metrics.rmse:.3g} | "
                f"{metrics.mae:.3g} | {metrics.bias:.3g} | {metrics.mean_observed:.3g} | "
                f"{metrics.mean_predicted:.3g} |"
            )


def _append_dynamic_metrics_table(lines: list[str], dynamic_metrics: dict[str, DynamicRegressionMetrics]) -> None:
    if not dynamic_metrics:
        return
    lines.extend(
        [
            "",
            "## Dynamic Diagnostics",
            "",
            "| Variable | Level RMSE | Increment RMSE | Increment-rate RMSE h-1 | Final error | Drift day-1 | Max abs error |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for variable, metrics in dynamic_metrics.items():
        lines.append(
            f"| `{variable}` | {metrics.level.rmse:.3g} | {metrics.increments.rmse:.3g} | "
            f"{metrics.increment_rates_per_s.rmse * 3600.0:.3g} | {metrics.drift.final_error:.3g} | "
            f"{metrics.drift.drift_per_hour * 24.0:.3g} | {metrics.drift.max_abs_error:.3g} |"
        )

    window_rows = [
        (variable, window)
        for variable, metrics in dynamic_metrics.items()
        for window in metrics.windows
    ]
    if not window_rows:
        return
    lines.extend(
        [
            "",
            "### Horizon Windows",
            "",
            "| Variable | Window | Samples | RMSE | MAE | Bias |",
            "| --- | --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for variable, window in window_rows:
        metrics = window.metrics
        lines.append(
            f"| `{variable}` | `{window.label}` | {metrics.count} | {metrics.rmse:.3g} | "
            f"{metrics.mae:.3g} | {metrics.bias:.3g} |"
        )


def _append_residual_attribution_table(lines: list[str], summary: GreenLightResidualSummary) -> None:
    if summary.sample_count == 0:
        return
    rows = (
        ("Heat correction", "W m-2", summary.heat_correction_w_m2),
        ("Vapour source", "kg m-2 s-1", summary.vapour_source_kg_m2_s),
        ("CO2 source", "mg m-2 s-1", summary.co2_source_mg_m2_s),
    )
    lines.extend(
        [
            "",
            "## Residual Attribution",
            "",
            "Equivalent hidden source terms inferred from measured minus simulated increments.",
            "Positive means the model is missing a source or underestimating a gain; negative means the model is missing a sink or overestimating a gain.",
            "",
            "| Term | Unit | Samples | Mean | Mean abs | RMS | Min | Max |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for label, unit, stats in rows:
        lines.append(
            f"| {label} | `{unit}` | {stats.count} | {stats.mean:.3g} | {stats.mean_abs:.3g} | "
            f"{stats.rms:.3g} | {stats.minimum:.3g} | {stats.maximum:.3g} |"
        )


def _append_humidity_control_inference_table(
    lines: list[str],
    schedule: tuple[GreenLightHumidityControlInferenceSample, ...],
) -> None:
    if not schedule:
        return
    dehumidification = tuple(sample.inferred_dehumidification_kg_m2_s for sample in schedule)
    fogging = tuple(sample.inferred_fogging_kg_m2_s for sample in schedule)
    unexplained_sink = tuple(sample.unexplained_vapour_sink_kg_m2_s for sample in schedule)
    unexplained_source = tuple(sample.unexplained_vapour_source_kg_m2_s for sample in schedule)
    dehumidifier_steps = sum(1 for value in dehumidification if value > 0.0)
    fogging_steps = sum(1 for value in fogging if value > 0.0)
    lines.extend(
        [
            "",
            "## Hidden Humidity-Control Inference",
            "",
            "Equivalent controls inferred from vapour residuals using bounded nominal equipment capacity.",
            "This is a diagnostic schedule, not an input used by the open-loop replay.",
            "",
            "| Signal | Active steps | Mean kg m-2 s-1 | Max kg m-2 s-1 | Unexplained mean kg m-2 s-1 |",
            "| --- | ---: | ---: | ---: | ---: |",
            (
                f"| Dehumidification | {dehumidifier_steps} | {mean(dehumidification):.3g} | "
                f"{max(dehumidification):.3g} | {mean(unexplained_sink):.3g} |"
            ),
            (
                f"| Fogging/misting | {fogging_steps} | {mean(fogging):.3g} | "
                f"{max(fogging):.3g} | {mean(unexplained_source):.3g} |"
            ),
        ]
    )


def _metrics_payload(regime_metrics: dict[str, dict[str, RegressionMetrics]]) -> dict[str, dict[str, dict[str, float]]]:
    return {
        regime: {
            variable: {
                "count": metrics.count,
                "rmse": metrics.rmse,
                "mae": metrics.mae,
                "bias": metrics.bias,
                "mean_observed": metrics.mean_observed,
                "mean_predicted": metrics.mean_predicted,
                "nrmse_mean_percent": metrics.nrmse_mean_percent,
            }
            for variable, metrics in metrics_by_variable.items()
        }
        for regime, metrics_by_variable in regime_metrics.items()
    }


__all__ = [
    "GREENLIGHT_CO2_CAPACITY_MG_M2_S",
    "GREENLIGHT_FLOOR_AREA_M2",
    "IVP_DRIFT_RMSE_REL_TOL",
    "GreenLightCalibrationParameters",
    "GreenLightCalibrationSplitResult",
    "GreenLightCalibrationObjective",
    "GreenLightIVPDriftCheck",
    "GreenLightReplayCalibrationResult",
    "GreenLightHumidityControlCommand",
    "GreenLightHumidityControlInferenceSample",
    "GreenLightResidualAttributionSample",
    "GreenLightResidualStats",
    "GreenLightResidualSummary",
    "GreenLightSimulationSample",
    "GreenLightValidationResult",
    "GreenLightFidelityTargets",
    "build_greenlight_project",
    "greenlight_ivp_drift_check",
    "calibrate_and_validate_greenlight",
    "calibrate_greenlight_environment",
    "calibrate_greenlight_parameters",
    "calibrate_greenlight_replay",
    "choose_climate_parameters",
    "choose_co2_injection_duty_factor",
    "choose_condensation_multiplier",
    "choose_effective_envelope_u",
    "choose_pipe_heat_transfer_multiplier",
    "filter_greenlight_replay_records",
    "greenlight_dynamic_metrics",
    "greenlight_regime_metrics",
    "greenlight_regime_sample_counts",
    "infer_greenlight_humidity_control_schedule",
    "load_greenlight_humidity_control_schedule",
    "greenlight_residual_attribution",
    "greenlight_residual_summary",
    "simulate_greenlight_open_loop",
    "split_calibration_records",
    "validate_greenlight_with_parameters",
    "write_greenlight_calibration_split_report",
    "write_greenlight_replay_calibration_outputs",
    "write_greenlight_validation_outputs",
]
