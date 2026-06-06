"""Diagnose GreenLight replay bias by period and operating regime."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from greenflux.analysis.greenlight_bias import diagnose_greenlight_period_bias, write_greenlight_bias_diagnostics
from greenflux.analysis.greenlight_periods import DEFAULT_REQUIRED_REGIME_SAMPLES, validate_greenlight_periods
from greenflux.analysis.greenlight_validation import GreenLightCalibrationParameters
from greenflux.io.calibration_data import load_greenlight_raw_records
from greenflux.projects.store import load_project


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installation", choices=("HPS", "LED"), default="HPS")
    parser.add_argument("--data-root", default="data/raw/greenlight_led_hps")
    parser.add_argument("--parameters", type=Path, default=None, help="Replay parameters JSON")
    parser.add_argument("--project", type=Path, default=None, help="Project JSON with measured_replay calibration profile")
    parser.add_argument("--period-days", type=float, default=1.0)
    parser.add_argument("--stride-days", type=float, default=14.0)
    parser.add_argument("--max-periods", type=int, default=8)
    parser.add_argument("--min-regime-samples", type=int, default=8)
    parser.add_argument("--include-insufficient", action="store_true")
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
        required_regime_samples=dict(DEFAULT_REQUIRED_REGIME_SAMPLES),
    )
    diagnostics = diagnose_greenlight_period_bias(
        period_summary,
        min_regime_samples=args.min_regime_samples,
        sufficient_only=not args.include_insufficient,
    )
    output_dir = args.output_dir or Path(f"outputs/validation/greenlight_{installation.lower()}_bias_diagnostics")
    json_path, report_path = write_greenlight_bias_diagnostics(diagnostics, output_dir)

    print(f"installation={diagnostics.installation}")
    print(f"period_count={diagnostics.period_count}")
    print(f"sufficient_period_count={diagnostics.sufficient_period_count}")
    print(f"aggregate_regime_count={len(diagnostics.aggregate_regimes)}")
    print(f"json={json_path}")
    print(f"report={report_path}")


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
        parameters_payload = payload.get("parameters", payload)
        return GreenLightCalibrationParameters(**parameters_payload)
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


if __name__ == "__main__":
    main()
