"""Calibrate GreenLight replay parameters across multiple independent periods."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from greenflux.analysis.greenlight_periods import write_greenlight_period_validation_outputs
from greenflux.analysis.multiperiod_calibration import (
    calibrate_greenlight_multi_period,
    write_greenlight_multi_period_calibration_outputs,
)
from greenflux.analysis.optimization import OptunaOptimizationOptions
from greenflux.analysis.reliability import write_greenlight_reliability_outputs
from greenflux.analysis.greenlight_validation import GreenLightCalibrationParameters, build_greenlight_project
from greenflux.io.calibration_data import load_greenlight_raw_records
from greenflux.projects.store import load_project
from dataclasses import replace as _dc_replace


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installation", choices=("HPS", "LED"), default="HPS")
    parser.add_argument("--data-root", default="data/raw/greenlight_led_hps")
    parser.add_argument("--parameters", type=Path, default=None, help="Initial parameters JSON from a calibration run")
    parser.add_argument("--project", type=Path, default=None, help="Project JSON with measured_replay calibration profile")
    parser.add_argument("--period-days", type=float, default=1.0)
    parser.add_argument("--stride-days", type=float, default=7.0)
    parser.add_argument("--max-periods", type=int, default=8)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--backend", choices=("coordinate", "optuna", "optuna-staged"), default="coordinate")
    parser.add_argument("--optuna-trials", type=int, default=80)
    parser.add_argument("--optuna-seed", type=int, default=7)
    parser.add_argument("--canopy-node", action="store_true", help="enable the quasi-steady canopy energy node")
    parser.add_argument(
        "--canopy-air-heat-exchange",
        type=float,
        default=5.0,
        help="canopy-air heat exchange coefficient per LAI (W/m2/K)",
    )
    parser.add_argument("--thermal-mass", action="store_true", help="enable the floor/soil thermal-mass node")
    parser.add_argument("--thermal-mass-capacity", type=float, default=4.0e5, help="thermal mass heat capacity (J/m2/K)")
    parser.add_argument("--thermal-mass-exchange", type=float, default=12.0, help="thermal mass-air heat exchange (W/m2/K)")
    parser.add_argument("--thermal-mass-solar", type=float, default=0.5, help="floor-solar absorption fraction")
    parser.add_argument("--moisture-buffer", action="store_true", help="enable the moisture-buffer node")
    parser.add_argument("--moisture-buffer-capacity", type=float, default=2.0e-4, help="moisture buffer capacity (kg/m2/Pa)")
    parser.add_argument("--moisture-buffer-exchange", type=float, default=1.0e-8, help="moisture buffer-air exchange (kg/m2/s/Pa)")
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()

    installation = args.installation.upper()
    initial = _load_parameters(args.parameters, args.project, installation=installation)
    records = load_greenlight_raw_records(args.data_root, installation=installation, limit=None)
    calibration_project = None
    if args.canopy_node or args.thermal_mass or args.moisture_buffer:
        base = build_greenlight_project(installation)
        calibration_project = _dc_replace(
            base,
            crop=_dc_replace(
                base.crop,
                canopy_node_enabled=args.canopy_node,
                canopy_air_heat_exchange_w_m2_k_per_lai=args.canopy_air_heat_exchange,
                thermal_mass_node_enabled=args.thermal_mass,
                thermal_mass_heat_capacity_j_m2_k=args.thermal_mass_capacity,
                thermal_mass_air_heat_exchange_w_m2_k=args.thermal_mass_exchange,
                thermal_mass_solar_absorption_fraction=args.thermal_mass_solar,
                moisture_buffer_node_enabled=args.moisture_buffer,
                moisture_buffer_capacity_kg_m2_pa=args.moisture_buffer_capacity,
                moisture_buffer_air_exchange_kg_m2_s_pa=args.moisture_buffer_exchange,
            ),
        )
    result = calibrate_greenlight_multi_period(
        records,
        initial,
        installation=installation,
        period_days=args.period_days,
        stride_days=args.stride_days,
        max_periods=args.max_periods,
        rounds=args.rounds,
        backend=args.backend,
        optuna_options=OptunaOptimizationOptions(trials=args.optuna_trials, sampler_seed=args.optuna_seed),
        project=calibration_project,
    )

    output_dir = args.output_dir or Path(f"outputs/calibration/greenlight_{installation.lower()}_multi_period")
    parameters_path, report_path = write_greenlight_multi_period_calibration_outputs(result, output_dir)
    if args.canopy_node or args.thermal_mass or args.moisture_buffer:
        payload = json.loads(parameters_path.read_text(encoding="utf-8"))
        if args.canopy_node:
            payload["canopy_node_enabled"] = True
            payload["canopy_air_heat_exchange_w_m2_k_per_lai"] = args.canopy_air_heat_exchange
        if args.thermal_mass:
            payload["thermal_mass_node_enabled"] = True
            payload["thermal_mass_heat_capacity_j_m2_k"] = args.thermal_mass_capacity
            payload["thermal_mass_air_heat_exchange_w_m2_k"] = args.thermal_mass_exchange
            payload["thermal_mass_solar_absorption_fraction"] = args.thermal_mass_solar
        if args.moisture_buffer:
            payload["moisture_buffer_node_enabled"] = True
            payload["moisture_buffer_capacity_kg_m2_pa"] = args.moisture_buffer_capacity
            payload["moisture_buffer_air_exchange_kg_m2_s_pa"] = args.moisture_buffer_exchange
        parameters_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    period_json, period_report = write_greenlight_period_validation_outputs(result.period_summary, output_dir / "periods")
    reliability_json, reliability_report = write_greenlight_reliability_outputs(
        result.reliability_assessment,
        output_dir / "reliability",
    )

    print(f"installation={result.installation}")
    print(f"score={result.score:.5g}")
    print(f"reliability_accepted={result.reliability_assessment.accepted}")
    print(f"reliability_decision={result.reliability_assessment.decision}")
    print(f"optimizer_backend={result.optimizer_backend}")
    print(f"optimizer_evaluations={result.optimizer_evaluations}")
    print(f"sufficient_period_count={len(result.period_summary.sufficient_periods)}")
    print(f"sufficient_fraction={result.period_summary.sufficient_fraction:.3g}")
    print(f"parameters={parameters_path}")
    print(f"report={report_path}")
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


if __name__ == "__main__":
    main()
