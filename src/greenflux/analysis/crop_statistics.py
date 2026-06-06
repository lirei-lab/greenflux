"""Macro statistics and variation attribution for greenhouse crop simulations."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path
from statistics import mean, pstdev
from typing import Callable, Iterable

from greenflux.constants import SECONDS_PER_DAY
from greenflux.crop.model import StagedTomatoCropModel
from greenflux.crop.state import TomatoCropRates, TomatoStagedCropState


MG_PER_KG = 1.0e6


@dataclass(frozen=True)
class CropDriverSample:
    """Time-aligned crop forcing sample used by macro-statistics analyses."""

    time_s: float
    par_umol_m2_s: float
    co2_umol_mol: float
    temperature_c: float
    water_stress: float = 1.0
    plant_density_m2: float | None = None

    def validate(self) -> None:
        if self.time_s < 0.0:
            raise ValueError("time_s must be non-negative")
        if self.par_umol_m2_s < 0.0:
            raise ValueError("par_umol_m2_s must be non-negative")
        if self.co2_umol_mol < 0.0:
            raise ValueError("co2_umol_mol must be non-negative")
        if not 0.0 <= self.water_stress <= 1.0:
            raise ValueError("water_stress must be in [0, 1]")
        if self.plant_density_m2 is not None and self.plant_density_m2 <= 0.0:
            raise ValueError("plant_density_m2 must be positive when provided")


@dataclass(frozen=True)
class CropIntervalRecord:
    """One crop integration interval with start-state diagnostics and rates."""

    time_s: float
    dt_s: float
    par_umol_m2_s: float
    co2_umol_mol: float
    temperature_c: float
    water_stress: float
    lai: float
    buffer_mg_m2: float
    leaf_mg_m2: float
    stem_mg_m2: float
    fruit_mg_m2: float
    harvested_mg_m2: float
    rates: TomatoCropRates


@dataclass(frozen=True)
class CropMacroStatistics:
    """Time-integrated crop statistics for data-generation acceptance."""

    sample_count: int
    interval_count: int
    duration_s: float
    duration_days: float
    final_lai: float
    mean_lai: float
    max_lai: float
    final_buffer_kg_m2: float
    final_leaf_kg_m2: float
    final_stem_kg_m2: float
    final_fruit_kg_m2: float
    harvested_dry_kg_m2: float
    harvested_fresh_kg_m2: float
    net_photosynthesis_kg_m2: float
    respiration_kg_m2: float
    fruit_growth_kg_m2: float
    leaf_growth_kg_m2: float
    stem_growth_kg_m2: float
    crop_co2_exchange_kg_m2: float
    mean_par_umol_m2_s: float
    mean_co2_umol_mol: float
    mean_temperature_c: float
    mean_water_stress: float
    par_cv: float
    co2_cv: float
    temperature_std_c: float
    water_stress_std: float
    buffer_saturation_fraction: float

    def target_value(self, name: str) -> float:
        if name == "harvested_dry_kg_m2":
            return self.harvested_dry_kg_m2
        if name == "harvested_fresh_kg_m2":
            return self.harvested_fresh_kg_m2
        if name == "net_photosynthesis_kg_m2":
            return self.net_photosynthesis_kg_m2
        if name == "crop_co2_exchange_kg_m2":
            return self.crop_co2_exchange_kg_m2
        if name == "final_fruit_kg_m2":
            return self.final_fruit_kg_m2
        raise ValueError(f"unknown crop macro target: {name}")


@dataclass(frozen=True)
class CropPhaseWindow:
    """Named crop-cycle window for phase diagnostics."""

    name: str
    start_day: float
    end_day: float

    def validate(self) -> None:
        if not self.name:
            raise ValueError("phase.name must not be empty")
        if self.start_day < 0.0:
            raise ValueError("phase.start_day must be non-negative")
        if self.end_day <= self.start_day:
            raise ValueError("phase.end_day must be greater than start_day")


@dataclass(frozen=True)
class CropPhaseStatistics:
    """Macro statistics for a named phase within one continuous crop run."""

    name: str
    start_day: float
    end_day: float
    interval_count: int
    duration_days: float
    mean_lai: float
    harvested_dry_kg_m2: float
    net_photosynthesis_kg_m2: float
    respiration_kg_m2: float
    fruit_growth_kg_m2: float
    crop_co2_exchange_kg_m2: float
    mean_par_umol_m2_s: float
    mean_co2_umol_mol: float
    mean_temperature_c: float
    mean_water_stress: float


@dataclass(frozen=True)
class CropSimulationSummary:
    records: tuple[CropIntervalRecord, ...]
    initial_state: TomatoStagedCropState
    final_state: TomatoStagedCropState
    statistics: CropMacroStatistics


@dataclass(frozen=True)
class CropDriverVariation:
    driver: str
    baseline_target: float
    constant_driver_target: float
    contribution_delta: float
    absolute_contribution: float
    contribution_share: float
    reference_value: float
    mean_value: float
    std_value: float
    min_value: float
    max_value: float


@dataclass(frozen=True)
class CropDriverVariationAnalysis:
    target: str
    baseline: CropSimulationSummary
    variations: tuple[CropDriverVariation, ...]

    @property
    def ranked_variations(self) -> tuple[CropDriverVariation, ...]:
        return tuple(sorted(self.variations, key=lambda item: item.absolute_contribution, reverse=True))


@dataclass(frozen=True)
class CropMacroThresholds:
    min_samples: int = 24
    min_duration_days: float = 1.0
    min_net_photosynthesis_kg_m2: float = 0.0
    max_buffer_saturation_fraction: float = 2.0
    min_mean_water_stress: float = 0.5


@dataclass(frozen=True)
class CropMacroCheck:
    name: str
    passed: bool
    value: float
    threshold: float
    unit: str


@dataclass(frozen=True)
class CropMacroAssessment:
    accepted: bool
    checks: tuple[CropMacroCheck, ...]


def simulate_crop_drivers(
    samples: Iterable[CropDriverSample],
    *,
    model: StagedTomatoCropModel | None = None,
    initial_state: TomatoStagedCropState | None = None,
    dry_matter_fraction: float = 0.06,
) -> CropSimulationSummary:
    """Run the staged tomato crop model from explicit crop-driver samples."""

    sample_tuple = tuple(samples)
    _validate_driver_samples(sample_tuple)
    if dry_matter_fraction <= 0.0:
        raise ValueError("dry_matter_fraction must be positive")
    crop_model = model or StagedTomatoCropModel()
    state = initial_state or crop_model.initial_state()
    initial = state
    records: list[CropIntervalRecord] = []
    for current, following in zip(sample_tuple, sample_tuple[1:]):
        dt_s = following.time_s - current.time_s
        rates, _fruit_rates = crop_model.rates(
            state,
            par_umol_m2_s=current.par_umol_m2_s,
            co2_umol_mol=current.co2_umol_mol,
            temperature_c=current.temperature_c,
            time_s=current.time_s,
            plant_density_m2=current.plant_density_m2,
            water_stress=current.water_stress,
        )
        records.append(
            CropIntervalRecord(
                time_s=current.time_s,
                dt_s=dt_s,
                par_umol_m2_s=current.par_umol_m2_s,
                co2_umol_mol=current.co2_umol_mol,
                temperature_c=current.temperature_c,
                water_stress=current.water_stress,
                lai=crop_model.lai(state),
                buffer_mg_m2=state.buffer_mg_m2,
                leaf_mg_m2=state.leaf_mg_m2,
                stem_mg_m2=state.stem_mg_m2,
                fruit_mg_m2=float(state.fruit.fruit_biomass_mg_m2.sum()),
                harvested_mg_m2=state.harvested_mg_m2,
                rates=rates,
            )
        )
        state, _rates, _fruit_rates = crop_model.step(
            state,
            dt_s=dt_s,
            par_umol_m2_s=current.par_umol_m2_s,
            co2_umol_mol=current.co2_umol_mol,
            temperature_c=current.temperature_c,
            time_s=current.time_s,
            plant_density_m2=current.plant_density_m2,
            water_stress=current.water_stress,
        )
    statistics = summarize_crop_records(
        records,
        initial_state=initial,
        final_state=state,
        final_lai=crop_model.lai(state),
        sample_count=len(sample_tuple),
        dry_matter_fraction=dry_matter_fraction,
        buffer_max_mg_m2=crop_model.parameters.buffer_max_mg_m2,
    )
    return CropSimulationSummary(
        records=tuple(records),
        initial_state=initial,
        final_state=state,
        statistics=statistics,
    )


def summarize_crop_phases(
    summary: CropSimulationSummary,
    phases: Iterable[CropPhaseWindow],
) -> tuple[CropPhaseStatistics, ...]:
    """Summarize named phases from one continuous crop simulation."""

    phase_tuple = tuple(phases)
    if not phase_tuple:
        raise ValueError("at least one crop phase is required")
    records = summary.records
    outputs: list[CropPhaseStatistics] = []
    for phase in phase_tuple:
        phase.validate()
        start_s = phase.start_day * SECONDS_PER_DAY
        end_s = phase.end_day * SECONDS_PER_DAY
        selected = tuple(
            record
            for record in records
            if record.time_s < end_s and record.time_s + record.dt_s > start_s
        )
        if not selected:
            raise ValueError(f"phase {phase.name!r} does not overlap crop records")
        outputs.append(_phase_statistics(phase, selected, start_s=start_s, end_s=end_s))
    return tuple(outputs)


def summarize_crop_records(
    records: Iterable[CropIntervalRecord],
    *,
    initial_state: TomatoStagedCropState,
    final_state: TomatoStagedCropState,
    final_lai: float,
    sample_count: int,
    dry_matter_fraction: float = 0.06,
    buffer_max_mg_m2: float = 20e3,
) -> CropMacroStatistics:
    record_tuple = tuple(records)
    if not record_tuple:
        raise ValueError("at least one crop interval record is required")
    if dry_matter_fraction <= 0.0:
        raise ValueError("dry_matter_fraction must be positive")
    if buffer_max_mg_m2 <= 0.0:
        raise ValueError("buffer_max_mg_m2 must be positive")
    duration_s = sum(record.dt_s for record in record_tuple)
    if duration_s <= 0.0:
        raise ValueError("crop records must cover a positive duration")

    def integrated(rate: Callable[[TomatoCropRates], float]) -> float:
        return sum(rate(record.rates) * record.dt_s for record in record_tuple) / MG_PER_KG

    def weighted(value: Callable[[CropIntervalRecord], float]) -> float:
        return sum(value(record) * record.dt_s for record in record_tuple) / duration_s

    harvested_dry = (final_state.harvested_mg_m2 - initial_state.harvested_mg_m2) / MG_PER_KG
    par_values = tuple(record.par_umol_m2_s for record in record_tuple)
    co2_values = tuple(record.co2_umol_mol for record in record_tuple)
    temperature_values = tuple(record.temperature_c for record in record_tuple)
    stress_values = tuple(record.water_stress for record in record_tuple)
    mean_par = weighted(lambda record: record.par_umol_m2_s)
    mean_co2 = weighted(lambda record: record.co2_umol_mol)
    mean_temperature = weighted(lambda record: record.temperature_c)
    mean_stress = weighted(lambda record: record.water_stress)
    buffer_values = tuple(record.buffer_mg_m2 for record in record_tuple)
    max_buffer = max(buffer_values) if buffer_values else 0.0

    return CropMacroStatistics(
        sample_count=sample_count,
        interval_count=len(record_tuple),
        duration_s=duration_s,
        duration_days=duration_s / SECONDS_PER_DAY,
        final_lai=final_lai,
        mean_lai=weighted(lambda record: record.lai),
        max_lai=max(record.lai for record in record_tuple),
        final_buffer_kg_m2=final_state.buffer_mg_m2 / MG_PER_KG,
        final_leaf_kg_m2=final_state.leaf_mg_m2 / MG_PER_KG,
        final_stem_kg_m2=final_state.stem_mg_m2 / MG_PER_KG,
        final_fruit_kg_m2=float(final_state.fruit.fruit_biomass_mg_m2.sum()) / MG_PER_KG,
        harvested_dry_kg_m2=harvested_dry,
        harvested_fresh_kg_m2=harvested_dry / dry_matter_fraction,
        net_photosynthesis_kg_m2=integrated(lambda rates: rates.net_photosynthesis_mg_m2_s),
        respiration_kg_m2=integrated(lambda rates: rates.respiration_mg_m2_s),
        fruit_growth_kg_m2=integrated(lambda rates: rates.fruit_growth_mg_m2_s),
        leaf_growth_kg_m2=integrated(lambda rates: rates.leaf_growth_mg_m2_s),
        stem_growth_kg_m2=integrated(lambda rates: rates.stem_growth_mg_m2_s),
        crop_co2_exchange_kg_m2=integrated(lambda rates: rates.co2_exchange_mg_m2_s),
        mean_par_umol_m2_s=mean_par,
        mean_co2_umol_mol=mean_co2,
        mean_temperature_c=mean_temperature,
        mean_water_stress=mean_stress,
        par_cv=_cv(par_values),
        co2_cv=_cv(co2_values),
        temperature_std_c=pstdev(temperature_values) if len(temperature_values) > 1 else 0.0,
        water_stress_std=pstdev(stress_values) if len(stress_values) > 1 else 0.0,
        buffer_saturation_fraction=max_buffer / buffer_max_mg_m2,
    )


def _phase_statistics(
    phase: CropPhaseWindow,
    records: tuple[CropIntervalRecord, ...],
    *,
    start_s: float,
    end_s: float,
) -> CropPhaseStatistics:
    clipped: list[tuple[CropIntervalRecord, float]] = []
    for record in records:
        interval_start = max(start_s, record.time_s)
        interval_end = min(end_s, record.time_s + record.dt_s)
        dt_s = interval_end - interval_start
        if dt_s > 0.0:
            clipped.append((record, dt_s))
    duration_s = sum(dt_s for _record, dt_s in clipped)
    if duration_s <= 0.0:
        raise ValueError(f"phase {phase.name!r} has no positive duration")

    def integrated(rate: Callable[[TomatoCropRates], float]) -> float:
        return sum(rate(record.rates) * dt_s for record, dt_s in clipped) / MG_PER_KG

    def weighted(value: Callable[[CropIntervalRecord], float]) -> float:
        return sum(value(record) * dt_s for record, dt_s in clipped) / duration_s

    return CropPhaseStatistics(
        name=phase.name,
        start_day=phase.start_day,
        end_day=phase.end_day,
        interval_count=len(clipped),
        duration_days=duration_s / SECONDS_PER_DAY,
        mean_lai=weighted(lambda record: record.lai),
        harvested_dry_kg_m2=integrated(lambda rates: rates.harvest_mg_m2_s),
        net_photosynthesis_kg_m2=integrated(lambda rates: rates.net_photosynthesis_mg_m2_s),
        respiration_kg_m2=integrated(lambda rates: rates.respiration_mg_m2_s),
        fruit_growth_kg_m2=integrated(lambda rates: rates.fruit_growth_mg_m2_s),
        crop_co2_exchange_kg_m2=integrated(lambda rates: rates.co2_exchange_mg_m2_s),
        mean_par_umol_m2_s=weighted(lambda record: record.par_umol_m2_s),
        mean_co2_umol_mol=weighted(lambda record: record.co2_umol_mol),
        mean_temperature_c=weighted(lambda record: record.temperature_c),
        mean_water_stress=weighted(lambda record: record.water_stress),
    )


def analyze_crop_driver_variation(
    samples: Iterable[CropDriverSample],
    *,
    target: str = "net_photosynthesis_kg_m2",
    drivers: tuple[str, ...] = ("par", "co2", "temperature", "water_stress"),
    model_factory: Callable[[], StagedTomatoCropModel] = StagedTomatoCropModel,
    dry_matter_fraction: float = 0.06,
) -> CropDriverVariationAnalysis:
    """Estimate macro target contributions from each driver's temporal variation.

    The method runs a baseline simulation, then repeats the simulation with one
    driver at a time held at its time-weighted mean. The delta against the
    baseline is interpreted as that driver's contribution to the selected macro
    target over the analysed horizon.
    """

    sample_tuple = tuple(samples)
    _validate_driver_samples(sample_tuple)
    baseline = simulate_crop_drivers(
        sample_tuple,
        model=model_factory(),
        dry_matter_fraction=dry_matter_fraction,
    )
    baseline_target = baseline.statistics.target_value(target)
    variations: list[CropDriverVariation] = []
    for driver in drivers:
        reference = _driver_time_weighted_mean(sample_tuple, driver)
        modified = tuple(_replace_driver(sample, driver, reference) for sample in sample_tuple)
        summary = simulate_crop_drivers(
            modified,
            model=model_factory(),
            dry_matter_fraction=dry_matter_fraction,
        )
        constant_target = summary.statistics.target_value(target)
        values = tuple(_driver_value(sample, driver) for sample in sample_tuple[:-1])
        variations.append(
            CropDriverVariation(
                driver=driver,
                baseline_target=baseline_target,
                constant_driver_target=constant_target,
                contribution_delta=baseline_target - constant_target,
                absolute_contribution=abs(baseline_target - constant_target),
                contribution_share=0.0,
                reference_value=reference,
                mean_value=mean(values),
                std_value=pstdev(values) if len(values) > 1 else 0.0,
                min_value=min(values),
                max_value=max(values),
            )
        )
    total = sum(item.absolute_contribution for item in variations)
    if total > 0.0:
        variations = [
            CropDriverVariation(
                driver=item.driver,
                baseline_target=item.baseline_target,
                constant_driver_target=item.constant_driver_target,
                contribution_delta=item.contribution_delta,
                absolute_contribution=item.absolute_contribution,
                contribution_share=item.absolute_contribution / total,
                reference_value=item.reference_value,
                mean_value=item.mean_value,
                std_value=item.std_value,
                min_value=item.min_value,
                max_value=item.max_value,
            )
            for item in variations
        ]
    return CropDriverVariationAnalysis(
        target=target,
        baseline=baseline,
        variations=tuple(variations),
    )


def assess_crop_macro_statistics(
    statistics: CropMacroStatistics,
    *,
    thresholds: CropMacroThresholds = CropMacroThresholds(),
) -> CropMacroAssessment:
    checks = (
        CropMacroCheck("sample_count", statistics.sample_count >= thresholds.min_samples, statistics.sample_count, thresholds.min_samples, "samples"),
        CropMacroCheck("duration_days", statistics.duration_days >= thresholds.min_duration_days, statistics.duration_days, thresholds.min_duration_days, "d"),
        CropMacroCheck(
            "net_photosynthesis_kg_m2",
            statistics.net_photosynthesis_kg_m2 > thresholds.min_net_photosynthesis_kg_m2,
            statistics.net_photosynthesis_kg_m2,
            thresholds.min_net_photosynthesis_kg_m2,
            "kg m-2",
        ),
        CropMacroCheck(
            "buffer_saturation_fraction",
            statistics.buffer_saturation_fraction <= thresholds.max_buffer_saturation_fraction,
            statistics.buffer_saturation_fraction,
            thresholds.max_buffer_saturation_fraction,
            "fraction",
        ),
        CropMacroCheck(
            "mean_water_stress",
            statistics.mean_water_stress >= thresholds.min_mean_water_stress,
            statistics.mean_water_stress,
            thresholds.min_mean_water_stress,
            "fraction",
        ),
    )
    return CropMacroAssessment(
        accepted=all(check.passed for check in checks),
        checks=checks,
    )


def write_crop_statistics_outputs(
    analysis: CropDriverVariationAnalysis,
    output_dir: str | Path,
) -> tuple[Path, Path, Path]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    json_path = output_path / "crop_macro_statistics.json"
    csv_path = output_path / "crop_driver_contributions.csv"
    report_path = output_path / "crop_macro_statistics_report.md"
    json_path.write_text(json.dumps(_analysis_payload(analysis), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_variation_csv(analysis, csv_path)
    report_path.write_text(_analysis_report(analysis, csv_path=csv_path), encoding="utf-8")
    return json_path, report_path, csv_path


def _validate_driver_samples(samples: tuple[CropDriverSample, ...]) -> None:
    if len(samples) < 2:
        raise ValueError("at least two crop driver samples are required")
    previous_time = None
    for sample in samples:
        sample.validate()
        if previous_time is not None and sample.time_s <= previous_time:
            raise ValueError("crop driver samples must be strictly increasing in time")
        previous_time = sample.time_s


def _cv(values: tuple[float, ...]) -> float:
    if len(values) < 2:
        return 0.0
    value_mean = mean(values)
    return pstdev(values) / abs(value_mean) if value_mean else 0.0


def _driver_time_weighted_mean(samples: tuple[CropDriverSample, ...], driver: str) -> float:
    intervals = tuple((sample, following.time_s - sample.time_s) for sample, following in zip(samples, samples[1:]))
    duration = sum(dt_s for _sample, dt_s in intervals)
    return sum(_driver_value(sample, driver) * dt_s for sample, dt_s in intervals) / duration


def _driver_value(sample: CropDriverSample, driver: str) -> float:
    if driver == "par":
        return sample.par_umol_m2_s
    if driver == "co2":
        return sample.co2_umol_mol
    if driver == "temperature":
        return sample.temperature_c
    if driver == "water_stress":
        return sample.water_stress
    raise ValueError(f"unknown crop driver: {driver}")


def _replace_driver(sample: CropDriverSample, driver: str, value: float) -> CropDriverSample:
    if driver == "par":
        return CropDriverSample(
            time_s=sample.time_s,
            par_umol_m2_s=value,
            co2_umol_mol=sample.co2_umol_mol,
            temperature_c=sample.temperature_c,
            water_stress=sample.water_stress,
            plant_density_m2=sample.plant_density_m2,
        )
    if driver == "co2":
        return CropDriverSample(
            time_s=sample.time_s,
            par_umol_m2_s=sample.par_umol_m2_s,
            co2_umol_mol=value,
            temperature_c=sample.temperature_c,
            water_stress=sample.water_stress,
            plant_density_m2=sample.plant_density_m2,
        )
    if driver == "temperature":
        return CropDriverSample(
            time_s=sample.time_s,
            par_umol_m2_s=sample.par_umol_m2_s,
            co2_umol_mol=sample.co2_umol_mol,
            temperature_c=value,
            water_stress=sample.water_stress,
            plant_density_m2=sample.plant_density_m2,
        )
    if driver == "water_stress":
        return CropDriverSample(
            time_s=sample.time_s,
            par_umol_m2_s=sample.par_umol_m2_s,
            co2_umol_mol=sample.co2_umol_mol,
            temperature_c=sample.temperature_c,
            water_stress=value,
            plant_density_m2=sample.plant_density_m2,
        )
    raise ValueError(f"unknown crop driver: {driver}")


def _analysis_payload(analysis: CropDriverVariationAnalysis) -> dict[str, object]:
    stats = analysis.baseline.statistics
    return {
        "target": analysis.target,
        "statistics": stats.__dict__,
        "driver_contributions": [variation.__dict__ for variation in analysis.ranked_variations],
    }


def _write_variation_csv(analysis: CropDriverVariationAnalysis, path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            (
                "driver",
                "baseline_target",
                "constant_driver_target",
                "contribution_delta",
                "absolute_contribution",
                "contribution_share",
                "reference_value",
                "mean_value",
                "std_value",
                "min_value",
                "max_value",
            )
        )
        for variation in analysis.ranked_variations:
            writer.writerow(
                (
                    variation.driver,
                    variation.baseline_target,
                    variation.constant_driver_target,
                    variation.contribution_delta,
                    variation.absolute_contribution,
                    variation.contribution_share,
                    variation.reference_value,
                    variation.mean_value,
                    variation.std_value,
                    variation.min_value,
                    variation.max_value,
                )
            )


def _analysis_report(analysis: CropDriverVariationAnalysis, *, csv_path: Path) -> str:
    stats = analysis.baseline.statistics
    lines = [
        "# Crop Macro Statistics",
        "",
        f"- Target: `{analysis.target}`",
        f"- Duration: {stats.duration_days:.3g} d",
        f"- Final LAI: {stats.final_lai:.3g}",
        f"- Harvested dry yield: {stats.harvested_dry_kg_m2:.3g} kg m-2",
        f"- Harvested fresh yield: {stats.harvested_fresh_kg_m2:.3g} kg m-2",
        f"- Net photosynthesis: {stats.net_photosynthesis_kg_m2:.3g} kg m-2",
        f"- Mean PAR: {stats.mean_par_umol_m2_s:.3g} umol m-2 s-1",
        f"- Mean CO2: {stats.mean_co2_umol_mol:.3g} umol mol-1",
        f"- Mean temperature: {stats.mean_temperature_c:.3g} C",
        f"- Mean water stress: {stats.mean_water_stress:.3g}",
        "",
        "## Driver Variation Contributions",
        "",
        "| Driver | Share | Delta | Reference | Std |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for variation in analysis.ranked_variations:
        lines.append(
            f"| `{variation.driver}` | {variation.contribution_share:.3g} | "
            f"{variation.contribution_delta:.3g} | {variation.reference_value:.3g} | {variation.std_value:.3g} |"
        )
    lines.extend(
        [
            "",
            f"CSV: `{csv_path.name}`",
            "",
        ]
    )
    return "\n".join(lines)


__all__ = [
    "CropDriverSample",
    "CropDriverVariation",
    "CropDriverVariationAnalysis",
    "CropIntervalRecord",
    "CropMacroAssessment",
    "CropMacroCheck",
    "CropMacroStatistics",
    "CropMacroThresholds",
    "CropPhaseStatistics",
    "CropPhaseWindow",
    "CropSimulationSummary",
    "analyze_crop_driver_variation",
    "assess_crop_macro_statistics",
    "simulate_crop_drivers",
    "summarize_crop_phases",
    "summarize_crop_records",
    "write_crop_statistics_outputs",
]
