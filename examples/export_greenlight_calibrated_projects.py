"""Export calibrated GreenLight HPS/LED projects from replay artifacts."""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from greenflux.analysis.greenlight_validation import build_greenlight_project
from greenflux.projects.schema import GreenhouseCalibrationProfile, GreenhouseProject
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
    calibrated_equipment = replace(
        base_project.equipment,
        ventilation=calibrated_ventilation,
        co2=calibrated_co2,
    )
    calibrated_envelope = replace(
        base_project.envelope,
        cover_u_w_m2_k=values["effective_envelope_u_w_m2_k"],
        boundaries=(),
    )
    profile = _profile_from_payload(payload, values=values, source=str(path))
    project = replace(
        base_project,
        name=f"GreenLight {installation} Bleiswijk calibrated",
        envelope=calibrated_envelope,
        equipment=calibrated_equipment,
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
