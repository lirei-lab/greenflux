"""Build a hierarchical calibration assessment from existing validation artifacts."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from greenflux.analysis import (
    CropDriverSample,
    CropMacroThresholds,
    CropPhaseWindow,
    HierarchicalCalibrationAssessment,
    HierarchicalCalibrationCheck,
    HierarchicalCalibrationLayer,
    analyze_crop_driver_variation,
    assess_crop_macro_statistics,
    assess_resource_macro_statistics,
    crop_cycle_layer,
    crop_phase_holdout_layer,
    resource_macro_layer,
    summarize_crop_phases,
    summarize_agc_resources,
    write_crop_statistics_outputs,
    write_hierarchical_calibration_outputs,
    write_resource_statistics_outputs,
)
from greenflux.analysis.crop_calibration import CropCalibrationParameters
from greenflux.crop.model import StagedTomatoCropModel
from greenflux.io.calibration_data import (
    AGCCropObservationRecord,
    CalibrationClimateRecord,
    load_agc_climate_records,
    load_agc_crop_observation_records,
    load_agc_resource_records,
)


DEFAULT_HPS_RELIABILITY = Path(
    "outputs/calibration/greenlight_hps_multi_period_optuna_staged_12p120/reliability/reliability_summary.json"
)
DEFAULT_LED_RELIABILITY = Path(
    "outputs/calibration/greenlight_led_multi_period_optuna_staged_12p120/reliability/reliability_summary.json"
)
DEFAULT_CROP_PARAMETERS = Path("outputs/calibration/agc_reference_crop/crop_parameters.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-id", default="greenflux_current")
    parser.add_argument("--installation", choices=("HPS", "LED"), default="HPS")
    parser.add_argument("--climate-reliability-json", type=Path, default=None)
    parser.add_argument("--agc-data-root", default="data/raw/agc_2019")
    parser.add_argument("--team", default="Reference")
    parser.add_argument("--crop-parameters-json", type=Path, default=DEFAULT_CROP_PARAMETERS)
    parser.add_argument("--days", type=float, default=100.0)
    parser.add_argument("--crop-step-s", type=float, default=3600.0)
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()

    climate_json = args.climate_reliability_json or (
        DEFAULT_HPS_RELIABILITY if args.installation == "HPS" else DEFAULT_LED_RELIABILITY
    )
    output_dir = args.output_dir or Path(f"outputs/validation/hierarchical_{args.installation.lower()}_{args.team.lower()}")
    output_dir.mkdir(parents=True, exist_ok=True)

    climate_layer = _climate_layer_from_reliability_json(climate_json)
    crop_analysis = _crop_cycle_analysis(
        agc_data_root=args.agc_data_root,
        team=args.team,
        crop_parameters_json=args.crop_parameters_json,
        days=args.days,
        crop_step_s=args.crop_step_s,
    )
    crop_output_dir = output_dir / "crop"
    write_crop_statistics_outputs(crop_analysis, crop_output_dir)
    crop_assessment = assess_crop_macro_statistics(
        crop_analysis.baseline.statistics,
        thresholds=CropMacroThresholds(min_samples=24, min_duration_days=min(60.0, args.days * 0.8)),
    )
    crop_layer = crop_cycle_layer(crop_assessment, crop_analysis.baseline.statistics)
    phases = summarize_crop_phases(
        crop_analysis.baseline,
        _default_phases(args.days),
    )
    phase_layer = crop_phase_holdout_layer(phases, min_phase_duration_days=3.0)
    resource_statistics = summarize_agc_resources(
        _resource_records(args.agc_data_root, args.team, days=args.days),
        fresh_yield_kg_m2=crop_analysis.baseline.statistics.harvested_fresh_kg_m2,
    )
    resource_assessment = assess_resource_macro_statistics(resource_statistics)
    write_resource_statistics_outputs(resource_statistics, resource_assessment, output_dir / "resources")
    resource_layer = resource_macro_layer(resource_assessment, resource_statistics)

    assessment = HierarchicalCalibrationAssessment(
        model_id=f"{args.model_id}_{args.installation.lower()}_{args.team.lower()}",
        layers=(climate_layer, resource_layer, crop_layer, phase_layer),
    )
    json_path, report_path = write_hierarchical_calibration_outputs(assessment, output_dir)

    print(f"model_id={assessment.model_id}")
    print(f"decision={assessment.decision}")
    print(f"accepted={assessment.accepted}")
    print(f"score={assessment.score:.4g}")
    print(f"failed_layers={','.join(layer.name for layer in assessment.failed_layers) or 'none'}")
    print(f"crop_fresh_yield_kg_m2={crop_analysis.baseline.statistics.harvested_fresh_kg_m2:.4g}")
    print(f"crop_top_driver={crop_analysis.ranked_variations[0].driver}")
    print(f"resource_heat_kwh_m2={resource_statistics.heat_kwh_m2:.4g}")
    print(f"resource_co2_kg_m2={resource_statistics.co2_kg_m2:.4g}")
    print(f"resource_irrigation_l_m2={resource_statistics.irrigation_l_m2:.4g}")
    print(f"assessment_json={json_path}")
    print(f"report={report_path}")


def _climate_layer_from_reliability_json(path: Path) -> HierarchicalCalibrationLayer:
    payload = json.loads(path.read_text(encoding="utf-8"))
    checks = tuple(
        HierarchicalCalibrationCheck(
            name=str(item["name"]),
            value=float(item["value"]),
            limit=float(item["limit"]),
            unit=str(item.get("unit", "")),
            comparator=str(item.get("comparator", "<=")),
            passed=bool(item["passed"]),
        )
        for item in payload["checks"]
    )
    return HierarchicalCalibrationLayer(
        name="climate_short_replay",
        role="short-window climate and balance dynamics",
        horizon_days=float(payload["horizon_days"]),
        checks=checks,
        blocking=True,
        description=str(payload.get("scope", "GreenLight short-window reliability gate")),
    )


def _crop_cycle_analysis(
    *,
    agc_data_root: str,
    team: str,
    crop_parameters_json: Path,
    days: float,
    crop_step_s: float,
):
    climate = tuple(
        record
        for record in load_agc_climate_records(agc_data_root, team=team)
        if record.time_s <= days * 86400.0
    )
    if not climate:
        raise ValueError("AGC climate records are required")
    crop_observations = load_agc_crop_observation_records(
        agc_data_root,
        team=team,
        reference_time=climate[0].timestamp,
    )
    parameters = _load_crop_parameters(crop_parameters_json)
    model = StagedTomatoCropModel(parameters.to_tomato_parameters())
    return analyze_crop_driver_variation(
        _driver_samples(climate, crop_observations, crop_step_s=crop_step_s),
        target="harvested_fresh_kg_m2",
        model_factory=lambda: model,
        dry_matter_fraction=parameters.dry_matter_fraction,
    )


def _load_crop_parameters(path: Path) -> CropCalibrationParameters:
    payload = json.loads(path.read_text(encoding="utf-8"))["parameters"]
    return CropCalibrationParameters(
        lai_max=float(payload["lai_max"]),
        photosynthesis_multiplier=float(payload["photosynthesis_multiplier"]),
        fruit_growth_multiplier=float(payload["fruit_growth_multiplier"]),
        harvest_time_constant_days=float(payload["harvest_time_constant_days"]),
        dry_matter_fraction=float(payload["dry_matter_fraction"]),
    )


def _driver_samples(
    climate: tuple[CalibrationClimateRecord, ...],
    crop_observations: tuple[AGCCropObservationRecord, ...],
    *,
    crop_step_s: float,
) -> tuple[CropDriverSample, ...]:
    if crop_step_s <= 0.0:
        raise ValueError("crop_step_s must be positive")
    selected: list[CalibrationClimateRecord] = []
    next_time_s = climate[0].time_s
    for record in climate:
        if record.time_s + 1e-9 >= next_time_s and _can_drive_crop(record):
            selected.append(record)
            next_time_s = record.time_s + crop_step_s
    if selected[-1] is not climate[-1] and _can_drive_crop(climate[-1]):
        selected.append(climate[-1])
    return tuple(
        CropDriverSample(
            time_s=record.time_s,
            par_umol_m2_s=_crop_par(record),
            co2_umol_mol=max(0.0, record.indoor_co2_ppm or 400.0),
            temperature_c=record.indoor_temperature_c or 20.0,
            water_stress=1.0,
            plant_density_m2=_plant_density_at(crop_observations, record.time_s),
        )
        for record in selected
    )


def _can_drive_crop(record: CalibrationClimateRecord) -> bool:
    return record.time_s >= 0.0 and record.indoor_temperature_c is not None


def _crop_par(record: CalibrationClimateRecord) -> float:
    if record.indoor_par_umol_m2_s is not None:
        return max(0.0, record.indoor_par_umol_m2_s)
    if record.par_umol_m2_s is not None:
        return max(0.0, record.par_umol_m2_s)
    return max(0.0, (record.global_radiation_w_m2 or 0.0) * 2.3)


def _plant_density_at(records: tuple[AGCCropObservationRecord, ...], time_s: float) -> float | None:
    plant_density = None
    for record in records:
        if record.time_s > time_s:
            break
        if record.plant_density_m2 is not None and record.plant_density_m2 > 0.0:
            plant_density = record.plant_density_m2
    return plant_density


def _default_phases(days: float) -> tuple[CropPhaseWindow, ...]:
    first = min(20.0, days / 3.0)
    second = min(max(first + 1.0, 55.0), max(first + 1.0, days * 0.65))
    if second >= days:
        second = first + (days - first) / 2.0
    return (
        CropPhaseWindow("vegetative", 0.0, first),
        CropPhaseWindow("fruit_load", first, second),
        CropPhaseWindow("stable_harvest", second, days),
    )


def _resource_records(data_root: str, team: str, *, days: float):
    return tuple(record for record in load_agc_resource_records(data_root, team=team) if record.time_s < days * 86400.0)


if __name__ == "__main__":
    main()
