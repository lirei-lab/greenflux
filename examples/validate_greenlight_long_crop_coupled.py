"""Run a longer GreenLight replay with crop states coupled to the climate model."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from greenflux.analysis.greenlight_validation import (
    GreenLightCalibrationParameters,
    simulate_greenlight_open_loop,
    write_greenlight_validation_outputs,
)
from greenflux.io.calibration_data import load_greenlight_raw_records
from greenflux.projects.store import load_project


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installation", choices=("HPS", "LED"), default="HPS")
    parser.add_argument("--days", type=float, default=7.0)
    parser.add_argument("--data-root", default="data/raw/greenlight_led_hps")
    parser.add_argument("--project", default=None)
    parser.add_argument("--output-dir", default=None)
    args = parser.parse_args()

    if args.days <= 0.0:
        raise ValueError("days must be positive")
    installation = args.installation.upper()
    project_path = Path(args.project or f"projects/greenlight_{installation.lower()}_bleiswijk/project.json")
    project = load_project(project_path)
    profile = project.calibration_profile("measured_replay")
    parameters = _parameters_from_profile(profile)

    samples = int(args.days * 86400.0 / 300.0) + 1
    records = load_greenlight_raw_records(args.data_root, installation=installation, limit=samples)
    result = simulate_greenlight_open_loop(
        records,
        installation=installation,
        pipe_heat_transfer_multiplier=parameters.pipe_heat_transfer_multiplier,
        effective_envelope_u_w_m2_k=parameters.effective_envelope_u_w_m2_k,
        ventilation_opening_scale=parameters.ventilation_opening_scale,
        vent_area_multiplier=parameters.vent_area_multiplier,
        vent_discharge_coefficient=parameters.vent_discharge_coefficient,
        vent_flow_resistance_coefficient=parameters.vent_flow_resistance_coefficient,
        co2_capacity_multiplier=parameters.co2_capacity_multiplier,
        co2_ventilation_loss_multiplier=parameters.co2_ventilation_loss_multiplier,
        co2_injection_timing_blend=parameters.co2_injection_timing_blend,
        co2_pulse_gain=parameters.co2_pulse_gain,
        co2_pulse_time_constant_s=parameters.co2_pulse_time_constant_s,
        co2_local_volume_fraction=parameters.co2_local_volume_fraction,
        co2_local_exchange_rate_s=parameters.co2_local_exchange_rate_s,
        co2_local_injection_capture_fraction=parameters.co2_local_injection_capture_fraction,
        co2_sensor_global_weight=parameters.co2_sensor_global_weight,
        dynamic_condensation_enabled=parameters.dynamic_condensation_enabled,
        cover_condensation_area_fraction=parameters.cover_condensation_area_fraction,
        cover_condensation_air_temperature_weight=parameters.cover_condensation_air_temperature_weight,
        cover_condensation_time_constant_s=parameters.cover_condensation_time_constant_s,
        cover_condensation_heat_exchange_base_w_m2_k=parameters.cover_condensation_heat_exchange_base_w_m2_k,
        cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s=(
            parameters.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s
        ),
        co2_injection_duty_factor=parameters.co2_injection_duty_factor,
        condensation_multiplier=parameters.condensation_multiplier,
    )

    run_name = f"greenlight_crop_coupled_{int(args.days)}d"
    output_dir = Path(args.output_dir or project_path.parent / "results" / "validation" / run_name / "baseline")
    csv_path, report_path = write_greenlight_validation_outputs(result, output_dir)
    summary_path = output_dir / "crop_coupled_summary.json"
    summary = _summary_payload(result)
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    print(f"installation={installation}")
    print(f"days={args.days:g}")
    print(f"records={len(records)}")
    print(f"samples={len(result.samples)}")
    print(f"assessment={result.assessment()}")
    for name, metrics in result.metrics.items():
        print(f"{name}: rmse={metrics.rmse:.3g}, mae={metrics.mae:.3g}, bias={metrics.bias:.3g}")
    print(f"final_lai={summary['final_crop']['lai']:.3g}")
    print(f"final_fruit_g_m2={summary['final_crop']['fruit_g_m2']:.3g}")
    print(f"final_harvested_g_m2={summary['final_crop']['harvested_g_m2']:.3g}")
    print(f"mean_crop_transpiration_kg_m2_h={summary['mean_fluxes']['crop_transpiration_kg_m2_h']:.3g}")
    print(f"mean_crop_co2_exchange_mg_m2_s={summary['mean_fluxes']['crop_co2_exchange_mg_m2_s']:.3g}")
    print(f"timeseries={csv_path}")
    print(f"report={report_path}")
    print(f"summary={summary_path}")


def _parameters_from_profile(profile) -> GreenLightCalibrationParameters:
    return GreenLightCalibrationParameters(
        pipe_heat_transfer_multiplier=profile.pipe_heat_transfer_multiplier,
        effective_envelope_u_w_m2_k=profile.effective_envelope_u_w_m2_k,
        ventilation_opening_scale=profile.ventilation_opening_scale,
        co2_injection_duty_factor=profile.co2_injection_duty_factor,
        condensation_multiplier=profile.condensation_multiplier,
        vent_area_multiplier=profile.vent_area_multiplier,
        vent_discharge_coefficient=profile.vent_discharge_coefficient,
        vent_flow_resistance_coefficient=profile.vent_flow_resistance_coefficient,
        co2_capacity_multiplier=profile.co2_capacity_multiplier,
        co2_ventilation_loss_multiplier=profile.co2_ventilation_loss_multiplier,
        co2_injection_timing_blend=profile.co2_injection_timing_blend,
        co2_pulse_gain=profile.co2_pulse_gain,
        co2_pulse_time_constant_s=profile.co2_pulse_time_constant_s,
        co2_local_volume_fraction=profile.co2_local_volume_fraction,
        co2_local_exchange_rate_s=profile.co2_local_exchange_rate_s,
        co2_local_injection_capture_fraction=profile.co2_local_injection_capture_fraction,
        co2_sensor_global_weight=profile.co2_sensor_global_weight,
        dynamic_condensation_enabled=profile.dynamic_condensation_enabled,
        cover_condensation_area_fraction=profile.cover_condensation_area_fraction,
        cover_condensation_air_temperature_weight=profile.cover_condensation_air_temperature_weight,
        cover_condensation_time_constant_s=profile.cover_condensation_time_constant_s,
        cover_condensation_heat_exchange_base_w_m2_k=profile.cover_condensation_heat_exchange_base_w_m2_k,
        cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s=(
            profile.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s
        ),
    )


def _summary_payload(result) -> dict[str, object]:
    final = result.samples[-1]
    mean_transpiration = sum(sample.crop_transpiration_kg_m2_s for sample in result.samples) / len(result.samples)
    mean_co2_exchange = sum(sample.crop_co2_exchange_mg_m2_s for sample in result.samples) / len(result.samples)
    dynamic_metrics = result.dynamic_metrics()
    return {
        "installation": result.installation,
        "assessment": result.assessment(),
        "sample_count": len(result.samples),
        "metrics": {
            name: {
                "rmse": metrics.rmse,
                "mae": metrics.mae,
                "bias": metrics.bias,
                "mean_observed": metrics.mean_observed,
                "mean_predicted": metrics.mean_predicted,
            }
            for name, metrics in result.metrics.items()
        },
        "dynamic_metrics": {
            name: {
                "level_rmse": metrics.level.rmse,
                "increment_rmse": metrics.increments.rmse,
                "increment_rate_rmse_per_h": metrics.increment_rates_per_s.rmse * 3600.0,
                "final_error": metrics.drift.final_error,
                "drift_per_day": metrics.drift.drift_per_hour * 24.0,
                "max_abs_error": metrics.drift.max_abs_error,
            }
            for name, metrics in dynamic_metrics.items()
        },
        "final_crop": {
            "lai": final.crop_lai,
            "buffer_g_m2": final.crop_buffer_g_m2,
            "leaf_g_m2": final.crop_leaf_g_m2,
            "stem_g_m2": final.crop_stem_g_m2,
            "fruit_g_m2": final.crop_fruit_g_m2,
            "harvested_g_m2": final.crop_harvested_g_m2,
        },
        "mean_fluxes": {
            "crop_transpiration_kg_m2_h": mean_transpiration * 3600.0,
            "crop_co2_exchange_mg_m2_s": mean_co2_exchange,
        },
    }


if __name__ == "__main__":
    main()
