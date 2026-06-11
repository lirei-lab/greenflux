"""Export calibrated GreenLight HPS/LED projects from replay artifacts."""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from greenflux.analysis.greenlight_validation import build_greenlight_project
from greenflux.projects.schema import CO2MixingDefinition, GreenhouseCalibrationProfile, GreenhouseProject
from greenflux.projects.store import save_project


def calibrated_project_from_replay_parameters(parameters_path: str | Path) -> GreenhouseProject:
    path = Path(parameters_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    installation = str(payload["installation"]).upper()
    values = dict(payload["parameters"])
    base_project = build_greenlight_project(installation)

    floor_area_m2 = base_project.geometry.floor_area_m2
    base_ventilation = base_project.equipment.ventilation
    calibrated_roof_ratio = (
        base_ventilation.effective_roof_to_floor_area_ratio(floor_area_m2=floor_area_m2) * values["vent_area_multiplier"]
    )
    calibrated_ventilation = replace(
        base_ventilation,
        roof_to_floor_area_ratio=calibrated_roof_ratio,
        roof_vent_area_m2=None,
        discharge_coefficient=values["vent_discharge_coefficient"],
        flow_resistance_coefficient=values["vent_flow_resistance_coefficient"],
    )
    calibrated_co2 = replace(
        base_project.equipment.co2,
        capacity_multiplier=values["co2_capacity_multiplier"],
        ventilation_loss_multiplier=values["co2_ventilation_loss_multiplier"],
    )
    calibrated_co2_mixing = CO2MixingDefinition(
        local_volume_fraction=values.get("co2_local_volume_fraction", 1.0),
        exchange_rate_s=values.get("co2_local_exchange_rate_s", 0.0),
        injection_capture_fraction=values.get("co2_local_injection_capture_fraction", 0.0),
        sensor_global_weight=values.get("co2_sensor_global_weight", 1.0),
    )
    calibrated_equipment = replace(
        base_project.equipment,
        ventilation=calibrated_ventilation,
        co2=calibrated_co2,
        co2_mixing=calibrated_co2_mixing,
    )
    calibrated_envelope = replace(
        base_project.envelope,
        cover_u_w_m2_k=values["effective_envelope_u_w_m2_k"],
        cover_condensation_enabled=values.get("dynamic_condensation_enabled", False),
        cover_condensation_area_fraction=values.get("cover_condensation_area_fraction", 1.0),
        cover_condensation_air_temperature_weight=values.get("cover_condensation_air_temperature_weight", 0.35),
        cover_condensation_time_constant_s=values.get("cover_condensation_time_constant_s", 1800.0),
        cover_condensation_heat_exchange_base_w_m2_k=values.get(
            "cover_condensation_heat_exchange_base_w_m2_k",
            2.8,
        ),
        cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s=values.get(
            "cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s",
            1.2,
        ),
        boundaries=(),
    )
    profile = _profile_from_payload(payload, values=values, source=str(path))
    canopy_node_enabled = payload.get("canopy_node_enabled", values.get("canopy_node_enabled"))
    canopy_air_heat_exchange = payload.get(
        "canopy_air_heat_exchange_w_m2_k_per_lai",
        values.get("canopy_air_heat_exchange_w_m2_k_per_lai"),
    )
    tm_enabled = payload.get("thermal_mass_node_enabled", values.get("thermal_mass_node_enabled"))
    tm_capacity = payload.get("thermal_mass_heat_capacity_j_m2_k", values.get("thermal_mass_heat_capacity_j_m2_k"))
    tm_exchange = payload.get("thermal_mass_air_heat_exchange_w_m2_k", values.get("thermal_mass_air_heat_exchange_w_m2_k"))
    tm_solar = payload.get("thermal_mass_solar_absorption_fraction", values.get("thermal_mass_solar_absorption_fraction"))
    mb_enabled = payload.get("moisture_buffer_node_enabled", values.get("moisture_buffer_node_enabled"))
    mb_capacity = payload.get("moisture_buffer_capacity_kg_m2_pa", values.get("moisture_buffer_capacity_kg_m2_pa"))
    mb_exchange = payload.get("moisture_buffer_air_exchange_kg_m2_s_pa", values.get("moisture_buffer_air_exchange_kg_m2_s_pa"))
    base_crop = base_project.crop
    calibrated_crop = replace(
        base_crop,
        canopy_node_enabled=(
            bool(canopy_node_enabled) if canopy_node_enabled is not None else base_crop.canopy_node_enabled
        ),
        canopy_air_heat_exchange_w_m2_k_per_lai=(
            float(canopy_air_heat_exchange)
            if canopy_air_heat_exchange is not None
            else base_crop.canopy_air_heat_exchange_w_m2_k_per_lai
        ),
        thermal_mass_node_enabled=(
            bool(tm_enabled) if tm_enabled is not None else base_crop.thermal_mass_node_enabled
        ),
        thermal_mass_heat_capacity_j_m2_k=(
            float(tm_capacity) if tm_capacity is not None else base_crop.thermal_mass_heat_capacity_j_m2_k
        ),
        thermal_mass_air_heat_exchange_w_m2_k=(
            float(tm_exchange) if tm_exchange is not None else base_crop.thermal_mass_air_heat_exchange_w_m2_k
        ),
        thermal_mass_solar_absorption_fraction=(
            float(tm_solar) if tm_solar is not None else base_crop.thermal_mass_solar_absorption_fraction
        ),
        moisture_buffer_node_enabled=(
            bool(mb_enabled) if mb_enabled is not None else base_crop.moisture_buffer_node_enabled
        ),
        moisture_buffer_capacity_kg_m2_pa=(
            float(mb_capacity) if mb_capacity is not None else base_crop.moisture_buffer_capacity_kg_m2_pa
        ),
        moisture_buffer_air_exchange_kg_m2_s_pa=(
            float(mb_exchange) if mb_exchange is not None else base_crop.moisture_buffer_air_exchange_kg_m2_s_pa
        ),
    )
    project = replace(
        base_project,
        name=f"GreenLight {installation} Bleiswijk calibrated",
        envelope=calibrated_envelope,
        equipment=calibrated_equipment,
        crop=calibrated_crop,
        calibration_profiles=(profile,),
        metadata={
            **base_project.metadata,
            "calibration_status": "calibrated",
            "calibration_source": str(path),
            "calibration_runner": "examples/calibrate_greenlight_replay.py",
        },
    )
    project.validate()
    return project


def _profile_from_payload(payload: dict[str, Any], *, values: dict[str, Any], source: str) -> GreenhouseCalibrationProfile:
    return GreenhouseCalibrationProfile(
        name="measured_replay",
        source=source,
        score=payload.get("score"),
        valid_record_count=payload.get("valid_record_count"),
        dropped_record_count=payload.get("dropped_record_count"),
        pipe_heat_transfer_multiplier=values["pipe_heat_transfer_multiplier"],
        effective_envelope_u_w_m2_k=values["effective_envelope_u_w_m2_k"],
        ventilation_opening_scale=values["ventilation_opening_scale"],
        condensation_multiplier=values["condensation_multiplier"],
        vent_area_multiplier=values["vent_area_multiplier"],
        vent_discharge_coefficient=values["vent_discharge_coefficient"],
        vent_flow_resistance_coefficient=values["vent_flow_resistance_coefficient"],
        co2_capacity_multiplier=values["co2_capacity_multiplier"],
        co2_ventilation_loss_multiplier=values["co2_ventilation_loss_multiplier"],
        co2_injection_duty_factor=values["co2_injection_duty_factor"],
        co2_injection_timing_blend=values["co2_injection_timing_blend"],
        co2_pulse_gain=values["co2_pulse_gain"],
        co2_pulse_time_constant_s=values["co2_pulse_time_constant_s"],
        co2_local_volume_fraction=values.get("co2_local_volume_fraction", 1.0),
        co2_local_exchange_rate_s=values.get("co2_local_exchange_rate_s", 0.0),
        co2_local_injection_capture_fraction=values.get("co2_local_injection_capture_fraction", 0.0),
        co2_sensor_global_weight=values.get("co2_sensor_global_weight", 1.0),
        dynamic_condensation_enabled=values.get("dynamic_condensation_enabled", False),
        cover_condensation_area_fraction=values.get("cover_condensation_area_fraction", 1.0),
        cover_condensation_air_temperature_weight=values.get("cover_condensation_air_temperature_weight", 0.35),
        cover_condensation_time_constant_s=values.get("cover_condensation_time_constant_s", 1800.0),
        cover_condensation_heat_exchange_base_w_m2_k=values.get(
            "cover_condensation_heat_exchange_base_w_m2_k",
            2.8,
        ),
        cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s=values.get(
            "cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s",
            1.2,
        ),
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-root", type=Path, default=Path("projects"))
    parser.add_argument(
        "parameters",
        nargs="*",
        type=Path,
        default=(
            Path("outputs/calibration/greenlight_hps_replay/parameters.json"),
            Path("outputs/calibration/greenlight_led_replay/parameters.json"),
        ),
    )
    args = parser.parse_args()

    for parameters_path in args.parameters:
        project = calibrated_project_from_replay_parameters(parameters_path)
        output_path = args.output_root / project.project_id / "project.json"
        written = save_project(project, output_path)
        print(written)


if __name__ == "__main__":
    main()
