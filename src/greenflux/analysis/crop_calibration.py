"""Crop calibration against measured production datasets."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, replace
from pathlib import Path

from greenflux.analysis.metrics import RegressionMetrics
from greenflux.crop.model import StagedTomatoCropModel
from greenflux.crop.parameters import TomatoCropParameters
from greenflux.crop.state import TomatoStagedCropState
from greenflux.io.calibration_data import AGCCropObservationRecord, AGCProductionRecord, AGCTomQualityRecord, CalibrationClimateRecord


@dataclass(frozen=True)
class CropCalibrationParameters:
    lai_max: float
    photosynthesis_multiplier: float
    fruit_growth_multiplier: float
    harvest_time_constant_days: float
    dry_matter_fraction: float = 0.06

    def to_tomato_parameters(self, base: TomatoCropParameters | None = None) -> TomatoCropParameters:
        source = base or TomatoCropParameters()
        return replace(
            source,
            lai_max=self.lai_max,
            photosynthesis_multiplier=self.photosynthesis_multiplier,
            rg_fruit_mg_m2_s=source.rg_fruit_mg_m2_s * self.fruit_growth_multiplier,
            harvest_time_constant_s=self.harvest_time_constant_days * 86400.0,
        )


@dataclass(frozen=True)
class CropCalibrationSample:
    time_s: float
    measured_cumulative_fresh_yield_kg_m2: float
    simulated_cumulative_fresh_yield_kg_m2: float
    simulated_cumulative_dry_yield_kg_m2: float
    lai: float
    leaf_mg_m2: float
    stem_mg_m2: float
    fruit_mg_m2: float


@dataclass(frozen=True)
class CropCalibrationResult:
    parameters: CropCalibrationParameters
    samples: tuple[CropCalibrationSample, ...]
    metrics: dict[str, RegressionMetrics]
    valid_climate_record_count: int
    production_record_count: int
    crop_observation_record_count: int = 0
    quality_record_count: int = 0
    climate_step_s: float | None = None

    @property
    def score(self) -> float:
        return self.metrics["fresh_yield_kg_m2"].rmse


def calibrate_agc_tomato_crop(
    climate_records: tuple[CalibrationClimateRecord, ...],
    production_records: tuple[AGCProductionRecord, ...],
    *,
    crop_observation_records: tuple[AGCCropObservationRecord, ...] = (),
    quality_records: tuple[AGCTomQualityRecord, ...] = (),
    base_parameters: TomatoCropParameters | None = None,
    dry_matter_fraction: float | None = None,
    climate_step_s: float | None = None,
    candidate_lai_max: tuple[float, ...] = (2.4, 2.7, 3.0, 3.3),
    candidate_photosynthesis_multipliers: tuple[float, ...] = (0.5, 0.75, 1.0),
    candidate_fruit_growth_multipliers: tuple[float, ...] = (0.4, 0.6, 0.75, 1.0),
    candidate_harvest_time_constant_days: tuple[float, ...] = (21.0, 28.0, 35.0),
) -> CropCalibrationResult:
    if not candidate_lai_max:
        raise ValueError("candidate_lai_max must not be empty")
    if not candidate_fruit_growth_multipliers:
        raise ValueError("candidate_fruit_growth_multipliers must not be empty")
    if not candidate_photosynthesis_multipliers:
        raise ValueError("candidate_photosynthesis_multipliers must not be empty")
    if not candidate_harvest_time_constant_days:
        raise ValueError("candidate_harvest_time_constant_days must not be empty")
    scored: list[tuple[float, CropCalibrationResult]] = []
    for lai_max in candidate_lai_max:
        for photosynthesis_multiplier in candidate_photosynthesis_multipliers:
            for fruit_multiplier in candidate_fruit_growth_multipliers:
                for harvest_days in candidate_harvest_time_constant_days:
                    parameters = CropCalibrationParameters(
                        lai_max=lai_max,
                        photosynthesis_multiplier=photosynthesis_multiplier,
                        fruit_growth_multiplier=fruit_multiplier,
                        harvest_time_constant_days=harvest_days,
                        dry_matter_fraction=_dry_matter_fraction(dry_matter_fraction, quality_records),
                    )
                    result = simulate_agc_tomato_crop(
                        climate_records,
                        production_records,
                        parameters=parameters,
                    crop_observation_records=crop_observation_records,
                    quality_records=quality_records,
                    base_parameters=base_parameters,
                    climate_step_s=climate_step_s,
                )
                    scored.append((result.score, result))
    return min(scored, key=lambda item: item[0])[1]


def simulate_agc_tomato_crop(
    climate_records: tuple[CalibrationClimateRecord, ...],
    production_records: tuple[AGCProductionRecord, ...],
    *,
    parameters: CropCalibrationParameters,
    crop_observation_records: tuple[AGCCropObservationRecord, ...] = (),
    quality_records: tuple[AGCTomQualityRecord, ...] = (),
    base_parameters: TomatoCropParameters | None = None,
    initial_state: TomatoStagedCropState | None = None,
    climate_step_s: float | None = None,
) -> CropCalibrationResult:
    valid_climate = tuple(record for record in climate_records if _can_drive_crop(record))
    if climate_step_s is not None:
        valid_climate = _resample_climate_records(valid_climate, step_s=climate_step_s)
    if len(valid_climate) < 2:
        raise ValueError("at least two valid climate records are required")
    production = tuple(
        record
        for record in production_records
        if record.fresh_yield_kg_m2 >= 0.0
        and valid_climate[0].time_s <= record.time_s <= valid_climate[-1].time_s
    )
    if not production:
        raise ValueError("at least one production record is required")

    model = StagedTomatoCropModel(parameters.to_tomato_parameters(base_parameters))
    state = initial_state or model.initial_state()
    production_index = 0
    measured_cumulative = 0.0
    samples: list[CropCalibrationSample] = []
    for index, record in enumerate(valid_climate[:-1]):
        next_record = valid_climate[index + 1]
        while production_index < len(production) and production[production_index].time_s <= record.time_s:
            measured_cumulative += production[production_index].fresh_yield_kg_m2
            production_index += 1
            samples.append(_crop_sample(production[production_index - 1].time_s, measured_cumulative, state, model, parameters))
        dt_s = next_record.time_s - record.time_s
        if dt_s <= 0.0:
            continue
        state, _crop_rates, _fruit_rates = model.step(
            state,
            dt_s=dt_s,
            par_umol_m2_s=_crop_par(record),
            co2_umol_mol=max(0.0, (record.indoor_co2_ppm or 400.0)),
            temperature_c=record.indoor_temperature_c or 20.0,
            time_s=record.time_s,
            plant_density_m2=_plant_density_at(crop_observation_records, record.time_s),
        )
    while production_index < len(production):
        measured_cumulative += production[production_index].fresh_yield_kg_m2
        samples.append(_crop_sample(production[production_index].time_s, measured_cumulative, state, model, parameters))
        production_index += 1
    metrics = {
        "fresh_yield_kg_m2": RegressionMetrics.from_series(
            (sample.measured_cumulative_fresh_yield_kg_m2 for sample in samples),
            (sample.simulated_cumulative_fresh_yield_kg_m2 for sample in samples),
        )
    }
    return CropCalibrationResult(
        parameters=parameters,
        samples=tuple(samples),
        metrics=metrics,
        valid_climate_record_count=len(valid_climate),
        production_record_count=len(production),
        crop_observation_record_count=len(crop_observation_records),
        quality_record_count=len(quality_records),
        climate_step_s=climate_step_s,
    )


def write_crop_calibration_outputs(result: CropCalibrationResult, output_dir: str | Path) -> tuple[Path, Path, Path]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    parameters_path = output_path / "crop_parameters.json"
    csv_path = output_path / "crop_calibration_timeseries.csv"
    report_path = output_path / "crop_calibration_report.md"
    payload = {
        "score_rmse_fresh_yield_kg_m2": result.score,
        "valid_climate_record_count": result.valid_climate_record_count,
        "production_record_count": result.production_record_count,
        "crop_observation_record_count": result.crop_observation_record_count,
        "quality_record_count": result.quality_record_count,
        "climate_step_s": result.climate_step_s,
        "parameters": {
            "lai_max": result.parameters.lai_max,
            "photosynthesis_multiplier": result.parameters.photosynthesis_multiplier,
            "fruit_growth_multiplier": result.parameters.fruit_growth_multiplier,
            "harvest_time_constant_days": result.parameters.harvest_time_constant_days,
            "dry_matter_fraction": result.parameters.dry_matter_fraction,
        },
    }
    parameters_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_crop_samples_csv(result.samples, csv_path)
    _write_crop_report(result, report_path, csv_path=csv_path)
    return parameters_path, report_path, csv_path


def _can_drive_crop(record: CalibrationClimateRecord) -> bool:
    return record.time_s >= 0.0 and record.indoor_temperature_c is not None


def _crop_par(record: CalibrationClimateRecord) -> float:
    if record.indoor_par_umol_m2_s is not None:
        return max(0.0, record.indoor_par_umol_m2_s)
    if record.par_umol_m2_s is not None:
        return max(0.0, record.par_umol_m2_s)
    return max(0.0, (record.global_radiation_w_m2 or 0.0) * 2.3)


def _resample_climate_records(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    step_s: float,
) -> tuple[CalibrationClimateRecord, ...]:
    if step_s <= 0.0:
        raise ValueError("climate_step_s must be positive")
    if not records:
        return ()
    selected = [records[0]]
    next_time_s = records[0].time_s + step_s
    for record in records[1:]:
        if record.time_s + 1e-9 >= next_time_s:
            selected.append(record)
            next_time_s = record.time_s + step_s
    if selected[-1] is not records[-1]:
        selected.append(records[-1])
    return tuple(selected)


def _dry_matter_fraction(value: float | None, quality_records: tuple[AGCTomQualityRecord, ...]) -> float:
    if value is not None:
        return value
    measured = tuple(
        record.dry_matter_content_percent / 100.0
        for record in quality_records
        if record.dry_matter_content_percent is not None and record.dry_matter_content_percent > 0.0
    )
    if not measured:
        return 0.06
    return sum(measured) / len(measured)


def _plant_density_at(records: tuple[AGCCropObservationRecord, ...], time_s: float) -> float | None:
    plant_density = None
    for record in records:
        if record.time_s > time_s:
            break
        if record.plant_density_m2 is not None and record.plant_density_m2 > 0.0:
            plant_density = record.plant_density_m2
    return plant_density


def _crop_sample(
    time_s: float,
    measured_cumulative_fresh_yield_kg_m2: float,
    state: TomatoStagedCropState,
    model: StagedTomatoCropModel,
    parameters: CropCalibrationParameters,
) -> CropCalibrationSample:
    dry_kg_m2 = state.harvested_mg_m2 / 1.0e6
    fresh_kg_m2 = dry_kg_m2 / parameters.dry_matter_fraction if parameters.dry_matter_fraction > 0.0 else 0.0
    return CropCalibrationSample(
        time_s=time_s,
        measured_cumulative_fresh_yield_kg_m2=measured_cumulative_fresh_yield_kg_m2,
        simulated_cumulative_fresh_yield_kg_m2=fresh_kg_m2,
        simulated_cumulative_dry_yield_kg_m2=dry_kg_m2,
        lai=model.lai(state),
        leaf_mg_m2=state.leaf_mg_m2,
        stem_mg_m2=state.stem_mg_m2,
        fruit_mg_m2=float(state.fruit.fruit_biomass_mg_m2.sum()),
    )


def _write_crop_samples_csv(samples: tuple[CropCalibrationSample, ...], path: Path) -> None:
    fieldnames = tuple(CropCalibrationSample.__dataclass_fields__)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for sample in samples:
            writer.writerow({name: getattr(sample, name) for name in fieldnames})


def _write_crop_report(result: CropCalibrationResult, path: Path, *, csv_path: Path) -> None:
    metrics = result.metrics["fresh_yield_kg_m2"]
    lines = [
        "# AGC Tomato Crop Calibration",
        "",
        f"- Score RMSE fresh yield: {result.score:.4g} kg m-2",
        f"- Valid climate records: {result.valid_climate_record_count}",
        f"- Production records: {result.production_record_count}",
        f"- Crop observation records: {result.crop_observation_record_count}",
        f"- Quality records: {result.quality_record_count}",
        f"- Climate step: {result.climate_step_s if result.climate_step_s is not None else 'native'} s",
        f"- Time series: `{csv_path}`",
        "",
        "## Parameters",
        "",
        f"- LAI max: {result.parameters.lai_max:.3g}",
        f"- Photosynthesis multiplier: {result.parameters.photosynthesis_multiplier:.3g}",
        f"- Fruit growth multiplier: {result.parameters.fruit_growth_multiplier:.3g}",
        f"- Harvest time constant: {result.parameters.harvest_time_constant_days:.3g} d",
        f"- Dry matter fraction: {result.parameters.dry_matter_fraction:.3g}",
        "",
        "## Metrics",
        "",
        "| Variable | RMSE | MAE | Bias | Mean observed | Mean simulated |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
        (
            f"| `fresh_yield_kg_m2` | {metrics.rmse:.3g} | {metrics.mae:.3g} | {metrics.bias:.3g} | "
            f"{metrics.mean_observed:.3g} | {metrics.mean_predicted:.3g} |"
        ),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


__all__ = [
    "CropCalibrationParameters",
    "CropCalibrationResult",
    "CropCalibrationSample",
    "calibrate_agc_tomato_crop",
    "simulate_agc_tomato_crop",
    "write_crop_calibration_outputs",
]
