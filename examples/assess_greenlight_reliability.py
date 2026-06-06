"""Run the GreenLight measured-replay reliability gate."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from greenflux.analysis.greenlight_periods import DEFAULT_REQUIRED_REGIME_SAMPLES, validate_greenlight_periods
from greenflux.analysis.greenlight_validation import GreenLightCalibrationParameters
from greenflux.analysis.reliability import (
    GreenLightReliabilityThresholds,
    assess_greenlight_reliability,
    write_greenlight_reliability_outputs,
)
from greenflux.io.calibration_data import load_greenlight_raw_records
from greenflux.projects.store import load_project


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installation", choices=("HPS", "LED"), default="HPS")
    parser.add_argument("--data-root", default="data/raw/greenlight_led_hps")
    parser.add_argument("--parameters", type=Path, default=None, help="Replay parameters JSON from a calibration run")
    parser.add_argument("--project", type=Path, default=None, help="Project JSON with measured_replay calibration profile")
    parser.add_argument("--period-days", type=float, default=1.0)
    parser.add_argument("--stride-days", type=float, default=1.0)
    parser.add_argument("--max-periods", type=int, default=None)
    parser.add_argument("--min-samples", type=int, default=None)
    parser.add_argument("--min-duration-days", type=float, default=None)
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()

    installation = args.installation.upper()
    parameters = _load_parameters(args.parameters, args.project, installation=installation)
    records = load_greenlight_raw_records(args.data_root, installation=installation, limit=None)
    period_summary = validate_greenlight_periods(
        records,
        parameters,
        installation=installation,
        period_days=args.period_days,
        stride_days=args.stride_days,
        max_periods=args.max_periods,
        min_samples=args.min_samples,
        min_duration_days=args.min_duration_days,
        required_regime_samples=dict(DEFAULT_REQUIRED_REGIME_SAMPLES),
    )
    thresholds = GreenLightReliabilityThresholds(max_horizon_days=max(1.0, args.period_days))
    assessment = assess_greenlight_reliability(period_summary, thresholds=thresholds)

    output_dir = args.output_dir or Path(f"outputs/validation/greenlight_{installation.lower()}_reliability")
    period_json, period_report = _write_period_outputs(period_summary, output_dir)
    reliability_json, reliability_report = write_greenlight_reliability_outputs(assessment, output_dir)

    print(f"installation={assessment.installation}")
    print(f"scope={assessment.scope}")
    print(f"accepted={assessment.accepted}")
    print(f"decision={assessment.decision}")
    print(f"failed_checks={len(assessment.failed_checks)}")
    print(f"period_summary_json={period_json}")
    print(f"period_report={period_report}")
    print(f"reliability_summary_json={reliability_json}")
    print(f"reliability_report={reliability_report}")


def _load_parameters(
    parameters_path: Path | None,
    project_path: Path | None,
    *,
    installation: str,
) -> GreenLightCalibrationParameters:
    if parameters_path is not None and project_path is not None:
        raise ValueError("use either --parameters or --project, not both")
    if parameters_path is not None:
        payload = json.loads(parameters_path.read_text(encoding="utf-8"))
        return GreenLightCalibrationParameters(**payload["parameters"])
    selected_project_path = project_path or Path(f"projects/greenlight_{installation.lower()}_bleiswijk/project.json")
    project = load_project(selected_project_path)
    profile = project.calibration_profile("measured_replay")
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


def _write_period_outputs(period_summary, output_dir: Path) -> tuple[Path, Path]:
    from greenflux.analysis.greenlight_periods import write_greenlight_period_validation_outputs

    return write_greenlight_period_validation_outputs(period_summary, output_dir)


if __name__ == "__main__":
    main()
