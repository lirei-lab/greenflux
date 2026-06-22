"""Period-based GreenLight replay validation with sufficiency checks."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from statistics import mean

from greenflux.analysis.greenlight_validation import (
    GreenLightCalibrationParameters,
    GreenLightHumidityControlInferenceSample,
    GreenLightValidationResult,
    filter_greenlight_replay_records,
    greenlight_regime_sample_counts,
    simulate_greenlight_open_loop,
)
from greenflux.io.calibration_data import CalibrationClimateRecord
from greenflux.projects.schema import GreenhouseProject
from greenflux.simulators.scipy import ScipyIVPOptions


DEFAULT_REQUIRED_REGIME_SAMPLES: dict[str, int] = {
    "co2_injection_on": 5,
    "co2_injection_off": 200,
}


@dataclass(frozen=True)
class GreenLightPeriodSufficiency:
    sample_count: int
    duration_days: float
    min_samples: int
    min_duration_days: float
    required_regime_samples: dict[str, int]
    regime_sample_counts: dict[str, int]
    sufficient: bool
    reasons: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "sample_count": self.sample_count,
            "duration_days": self.duration_days,
            "min_samples": self.min_samples,
            "min_duration_days": self.min_duration_days,
            "required_regime_samples": dict(self.required_regime_samples),
            "regime_sample_counts": dict(self.regime_sample_counts),
            "sufficient": self.sufficient,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class GreenLightPeriodValidation:
    label: str
    start_time_s: float
    end_time_s: float
    result: GreenLightValidationResult
    sufficiency: GreenLightPeriodSufficiency

    @property
    def duration_days(self) -> float:
        return (self.end_time_s - self.start_time_s) / 86400.0

    def as_dict(self) -> dict[str, object]:
        residual = self.result.residual_summary()
        humidity_control = _humidity_control_inference_payload(self.result.humidity_control_inference())
        return {
            "label": self.label,
            "start_time_s": self.start_time_s,
            "end_time_s": self.end_time_s,
            "duration_days": self.duration_days,
            "sufficiency": self.sufficiency.as_dict(),
            "assessment": self.result.assessment(),
            "metrics": {
                name: {
                    "count": metrics.count,
                    "rmse": metrics.rmse,
                    "mae": metrics.mae,
                    "bias": metrics.bias,
                    "mean_observed": metrics.mean_observed,
                    "mean_predicted": metrics.mean_predicted,
                }
                for name, metrics in self.result.metrics.items()
            },
            "residual_rms": {
                "heat_correction_w_m2": residual.heat_correction_w_m2.rms,
                "vapour_source_kg_m2_s": residual.vapour_source_kg_m2_s.rms,
                "co2_source_mg_m2_s": residual.co2_source_mg_m2_s.rms,
            },
            "humidity_control_inference": humidity_control,
            "final_crop": {
                "lai": self.result.samples[-1].crop_lai,
                "fruit_g_m2": self.result.samples[-1].crop_fruit_g_m2,
                "harvested_g_m2": self.result.samples[-1].crop_harvested_g_m2,
            },
        }


@dataclass(frozen=True)
class GreenLightPeriodValidationSummary:
    installation: str
    period_days: float
    stride_days: float
    evaluated_periods: tuple[GreenLightPeriodValidation, ...]

    @property
    def sufficient_periods(self) -> tuple[GreenLightPeriodValidation, ...]:
        return tuple(period for period in self.evaluated_periods if period.sufficiency.sufficient)

    @property
    def sufficient_fraction(self) -> float:
        if not self.evaluated_periods:
            return 0.0
        return len(self.sufficient_periods) / len(self.evaluated_periods)

    def as_dict(self) -> dict[str, object]:
        return {
            "installation": self.installation,
            "period_days": self.period_days,
            "stride_days": self.stride_days,
            "evaluated_period_count": len(self.evaluated_periods),
            "sufficient_period_count": len(self.sufficient_periods),
            "sufficient_fraction": self.sufficient_fraction,
            "sufficient_humidity_control_inference": _period_collection_humidity_payload(self.sufficient_periods),
            "periods": [period.as_dict() for period in self.evaluated_periods],
        }


def split_greenlight_records_into_periods(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    period_days: float,
    stride_days: float | None = None,
    max_periods: int | None = None,
) -> tuple[tuple[CalibrationClimateRecord, ...], ...]:
    if period_days <= 0.0:
        raise ValueError("period_days must be positive")
    selected_stride_days = period_days if stride_days is None else stride_days
    if selected_stride_days <= 0.0:
        raise ValueError("stride_days must be positive")
    if max_periods is not None and max_periods <= 0:
        raise ValueError("max_periods must be positive")
    if len(records) < 3:
        return ()

    start_time_s = records[0].time_s
    final_time_s = records[-1].time_s
    period_s = period_days * 86400.0
    stride_s = selected_stride_days * 86400.0
    periods: list[tuple[CalibrationClimateRecord, ...]] = []
    window_start = start_time_s
    while window_start + period_s <= final_time_s + 1.0e-9:
        window_end = window_start + period_s
        period_records = tuple(record for record in records if window_start <= record.time_s <= window_end)
        if len(period_records) >= 3:
            periods.append(period_records)
        if max_periods is not None and len(periods) >= max_periods:
            break
        window_start += stride_s
    return tuple(periods)


def greenlight_period_sufficiency(
    result: GreenLightValidationResult,
    *,
    min_samples: int,
    min_duration_days: float,
    required_regime_samples: dict[str, int] | None = None,
) -> GreenLightPeriodSufficiency:
    if min_samples < 1:
        raise ValueError("min_samples must be positive")
    if min_duration_days <= 0.0:
        raise ValueError("min_duration_days must be positive")
    required = dict(DEFAULT_REQUIRED_REGIME_SAMPLES if required_regime_samples is None else required_regime_samples)
    for regime, count in required.items():
        if count < 0:
            raise ValueError(f"required sample count for {regime} must be non-negative")

    sample_count = len(result.samples)
    duration_days = (result.samples[-1].time_s - result.samples[0].time_s) / 86400.0 if sample_count >= 2 else 0.0
    regime_counts = greenlight_regime_sample_counts(result.samples)
    reasons: list[str] = []
    if sample_count < min_samples:
        reasons.append(f"sample_count {sample_count} < min_samples {min_samples}")
    if duration_days < min_duration_days:
        reasons.append(f"duration_days {duration_days:.3g} < min_duration_days {min_duration_days:.3g}")
    for regime, required_count in required.items():
        actual_count = regime_counts.get(regime, 0)
        if actual_count < required_count:
            reasons.append(f"{regime} samples {actual_count} < required {required_count}")
    return GreenLightPeriodSufficiency(
        sample_count=sample_count,
        duration_days=duration_days,
        min_samples=min_samples,
        min_duration_days=min_duration_days,
        required_regime_samples=required,
        regime_sample_counts=regime_counts,
        sufficient=not reasons,
        reasons=tuple(reasons),
    )


def validate_greenlight_periods(
    records: tuple[CalibrationClimateRecord, ...],
    parameters: GreenLightCalibrationParameters,
    *,
    installation: str,
    period_days: float,
    stride_days: float | None = None,
    max_periods: int | None = None,
    min_samples: int | None = None,
    min_duration_days: float | None = None,
    required_regime_samples: dict[str, int] | None = None,
    project: GreenhouseProject | None = None,
    ivp_options: ScipyIVPOptions | None = None,
) -> GreenLightPeriodValidationSummary:
    selected_stride_days = period_days if stride_days is None else stride_days
    selected_min_samples = int(period_days * 288 * 0.9) if min_samples is None else min_samples
    selected_min_duration_days = period_days * 0.9 if min_duration_days is None else min_duration_days
    valid_records, _dropped_count = filter_greenlight_replay_records(records)
    periods = split_greenlight_records_into_periods(
        valid_records,
        period_days=period_days,
        stride_days=selected_stride_days,
        max_periods=max_periods,
    )
    validations: list[GreenLightPeriodValidation] = []
    for index, period_records in enumerate(periods, start=1):
        result = simulate_greenlight_open_loop(
            period_records,
            installation=installation,
            project=project,
            ivp_options=ivp_options,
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
        validations.append(
            GreenLightPeriodValidation(
                label=f"period_{index:02d}",
                start_time_s=period_records[0].time_s,
                end_time_s=period_records[-1].time_s,
                result=result,
                sufficiency=greenlight_period_sufficiency(
                    result,
                    min_samples=selected_min_samples,
                    min_duration_days=selected_min_duration_days,
                    required_regime_samples=required_regime_samples,
                ),
            )
        )
    return GreenLightPeriodValidationSummary(
        installation=installation.upper(),
        period_days=period_days,
        stride_days=selected_stride_days,
        evaluated_periods=tuple(validations),
    )


def write_greenlight_period_validation_outputs(
    summary: GreenLightPeriodValidationSummary,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    json_path = destination / "period_summary.json"
    report_path = destination / "period_report.md"
    json_path.write_text(json.dumps(summary.as_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_period_report(summary, report_path)
    return json_path, report_path


def _write_period_report(summary: GreenLightPeriodValidationSummary, path: Path) -> None:
    lines = [
        "# GreenLight Period Sufficiency Validation",
        "",
        f"- Installation: `{summary.installation}`",
        f"- Period length: {summary.period_days:g} d",
        f"- Stride: {summary.stride_days:g} d",
        f"- Evaluated periods: {len(summary.evaluated_periods)}",
        f"- Sufficient periods: {len(summary.sufficient_periods)}",
        f"- Sufficient fraction: {summary.sufficient_fraction:.3g}",
        "",
        "## Sufficient-Period Humidity-Control Inference",
        "",
        "| Signal | Periods | Mean active steps | Max active steps | Mean flux kg m-2 s-1 | Max flux kg m-2 s-1 | Mean unexplained kg m-2 s-1 | Max unexplained kg m-2 s-1 | Mean required p95 kg m-2 s-1 | Max required kg m-2 s-1 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    humidity_summary = _period_collection_humidity_payload(summary.sufficient_periods)
    for label, key in (("Dehumidification", "dehumidification"), ("Fogging/misting", "fogging")):
        values = humidity_summary[key]
        lines.append(
            f"| {label} | {values['periods']} | {values['mean_active_steps']:.3g} | "
            f"{values['max_active_steps']} | {values['mean_flux_kg_m2_s']:.3g} | "
            f"{values['max_flux_kg_m2_s']:.3g} | {values['mean_unexplained_kg_m2_s']:.3g} | "
            f"{values['max_unexplained_kg_m2_s']:.3g} | "
            f"{values['mean_required_capacity_p95_kg_m2_s']:.3g} | "
            f"{values['max_required_capacity_max_kg_m2_s']:.3g} |"
        )
    lines.extend(
        [
        "",
        "## Period Metrics",
        "",
        "| Period | Sufficient | Samples | Duration d | Temperature RMSE | RH RMSE | Vapour RMSE | CO2 RMSE | CO2-on n | CO2-off n | Vapour residual RMS | CO2 residual RMS | Dehum steps | Fogging steps | Notes |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
    )
    for period in summary.evaluated_periods:
        metrics = period.result.metrics
        residual = period.result.residual_summary()
        humidity_control = _humidity_control_inference_payload(period.result.humidity_control_inference())
        counts = period.sufficiency.regime_sample_counts
        notes = "; ".join(period.sufficiency.reasons)
        lines.append(
            f"| `{period.label}` | {period.sufficiency.sufficient} | {period.sufficiency.sample_count} | "
            f"{period.sufficiency.duration_days:.3g} | {metrics['air_temperature_c'].rmse:.3g} | "
            f"{metrics['relative_humidity_percent'].rmse:.3g} | {metrics['vapour_pressure_pa'].rmse:.3g} | "
            f"{metrics['co2_ppm'].rmse:.3g} | {counts.get('co2_injection_on', 0)} | "
            f"{counts.get('co2_injection_off', 0)} | {residual.vapour_source_kg_m2_s.rms:.3g} | "
            f"{residual.co2_source_mg_m2_s.rms:.3g} | "
            f"{humidity_control['dehumidification']['active_steps']} | "
            f"{humidity_control['fogging']['active_steps']} | {notes} |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _humidity_control_inference_payload(
    schedule: tuple[GreenLightHumidityControlInferenceSample, ...],
) -> dict[str, dict[str, float | int]]:
    if not schedule:
        empty = {
            "active_steps": 0,
            "mean_kg_m2_s": 0.0,
            "max_kg_m2_s": 0.0,
            "mean_control": 0.0,
            "max_control": 0.0,
            "unexplained_mean_kg_m2_s": 0.0,
            "unexplained_max_kg_m2_s": 0.0,
        }
        return {"dehumidification": dict(empty), "fogging": dict(empty)}
    dehumidification = tuple(sample.inferred_dehumidification_kg_m2_s for sample in schedule)
    fogging = tuple(sample.inferred_fogging_kg_m2_s for sample in schedule)
    dehumidifier_control = tuple(sample.dehumidifier_control for sample in schedule)
    fogging_control = tuple(sample.fogging_control for sample in schedule)
    unexplained_sink = tuple(sample.unexplained_vapour_sink_kg_m2_s for sample in schedule)
    unexplained_source = tuple(sample.unexplained_vapour_source_kg_m2_s for sample in schedule)
    required_sink = tuple(value + unexplained for value, unexplained in zip(dehumidification, unexplained_sink, strict=True))
    required_source = tuple(value + unexplained for value, unexplained in zip(fogging, unexplained_source, strict=True))
    return {
        "dehumidification": {
            "active_steps": sum(1 for value in dehumidification if value > 0.0),
            "mean_kg_m2_s": mean(dehumidification),
            "max_kg_m2_s": max(dehumidification),
            "mean_control": mean(dehumidifier_control),
            "max_control": max(dehumidifier_control),
            "unexplained_mean_kg_m2_s": mean(unexplained_sink),
            "unexplained_max_kg_m2_s": max(unexplained_sink),
            "required_capacity_p95_kg_m2_s": _percentile(required_sink, 0.95),
            "required_capacity_max_kg_m2_s": max(required_sink),
        },
        "fogging": {
            "active_steps": sum(1 for value in fogging if value > 0.0),
            "mean_kg_m2_s": mean(fogging),
            "max_kg_m2_s": max(fogging),
            "mean_control": mean(fogging_control),
            "max_control": max(fogging_control),
            "unexplained_mean_kg_m2_s": mean(unexplained_source),
            "unexplained_max_kg_m2_s": max(unexplained_source),
            "required_capacity_p95_kg_m2_s": _percentile(required_source, 0.95),
            "required_capacity_max_kg_m2_s": max(required_source),
        },
    }


def _period_collection_humidity_payload(
    periods: tuple[GreenLightPeriodValidation, ...],
) -> dict[str, dict[str, float | int]]:
    if not periods:
        empty = {
            "periods": 0,
            "mean_active_steps": 0.0,
            "max_active_steps": 0,
            "mean_flux_kg_m2_s": 0.0,
            "max_flux_kg_m2_s": 0.0,
            "mean_unexplained_kg_m2_s": 0.0,
            "max_unexplained_kg_m2_s": 0.0,
            "mean_required_capacity_p95_kg_m2_s": 0.0,
            "max_required_capacity_max_kg_m2_s": 0.0,
        }
        return {"dehumidification": dict(empty), "fogging": dict(empty)}
    payloads = tuple(_humidity_control_inference_payload(period.result.humidity_control_inference()) for period in periods)
    return {
        "dehumidification": _aggregate_humidity_payload(payloads, "dehumidification"),
        "fogging": _aggregate_humidity_payload(payloads, "fogging"),
    }


def _aggregate_humidity_payload(
    payloads: tuple[dict[str, dict[str, float | int]], ...],
    key: str,
) -> dict[str, float | int]:
    active_steps = tuple(int(payload[key]["active_steps"]) for payload in payloads)
    means = tuple(float(payload[key]["mean_kg_m2_s"]) for payload in payloads)
    maxima = tuple(float(payload[key]["max_kg_m2_s"]) for payload in payloads)
    unexplained_means = tuple(float(payload[key]["unexplained_mean_kg_m2_s"]) for payload in payloads)
    unexplained_maxima = tuple(float(payload[key]["unexplained_max_kg_m2_s"]) for payload in payloads)
    required_p95 = tuple(float(payload[key]["required_capacity_p95_kg_m2_s"]) for payload in payloads)
    required_maxima = tuple(float(payload[key]["required_capacity_max_kg_m2_s"]) for payload in payloads)
    return {
        "periods": len(payloads),
        "mean_active_steps": mean(active_steps),
        "max_active_steps": max(active_steps),
        "mean_flux_kg_m2_s": mean(means),
        "max_flux_kg_m2_s": max(maxima),
        "mean_unexplained_kg_m2_s": mean(unexplained_means),
        "max_unexplained_kg_m2_s": max(unexplained_maxima),
        "mean_required_capacity_p95_kg_m2_s": mean(required_p95),
        "max_required_capacity_max_kg_m2_s": max(required_maxima),
    }


def _percentile(values: tuple[float, ...], fraction: float) -> float:
    if not values:
        return 0.0
    if not 0.0 <= fraction <= 1.0:
        raise ValueError("fraction must be in [0, 1]")
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(fraction * (len(ordered) - 1)))))
    return ordered[index]


__all__ = [
    "DEFAULT_REQUIRED_REGIME_SAMPLES",
    "GreenLightPeriodSufficiency",
    "GreenLightPeriodValidation",
    "GreenLightPeriodValidationSummary",
    "greenlight_period_sufficiency",
    "split_greenlight_records_into_periods",
    "validate_greenlight_periods",
    "write_greenlight_period_validation_outputs",
]
