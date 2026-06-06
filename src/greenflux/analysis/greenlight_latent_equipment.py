"""Latent equipment variant evaluation for GreenLight replay periods."""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import mean

from greenflux.analysis.greenlight_periods import (
    DEFAULT_REQUIRED_REGIME_SAMPLES,
    GreenLightPeriodSufficiency,
    greenlight_period_sufficiency,
    split_greenlight_records_into_periods,
)
from greenflux.analysis.greenlight_validation import (
    GreenLightCalibrationParameters,
    GreenLightHumidityControlCommand,
    GreenLightHumidityControlInferenceSample,
    GreenLightSimulationSample,
    GreenLightValidationResult,
    filter_greenlight_replay_records,
    simulate_greenlight_open_loop,
)
from greenflux.io.calibration_data import CalibrationClimateRecord


@dataclass(frozen=True)
class GreenLightHumidityControlPolicy:
    """Simple regime-conditioned equivalent humidity-control policy."""

    dehumidifier_capacity_kg_m2_s: float
    fogging_capacity_kg_m2_s: float
    controls_by_regime: dict[str, tuple[float, float]]

    def __post_init__(self) -> None:
        if self.dehumidifier_capacity_kg_m2_s <= 0.0:
            raise ValueError("dehumidifier_capacity_kg_m2_s must be positive")
        if self.fogging_capacity_kg_m2_s <= 0.0:
            raise ValueError("fogging_capacity_kg_m2_s must be positive")
        if "all" not in self.controls_by_regime:
            raise ValueError("controls_by_regime must include an 'all' fallback")

    def command_for_record(
        self,
        record: CalibrationClimateRecord,
        *,
        time_s: float,
    ) -> GreenLightHumidityControlCommand:
        for regime in _record_regime_priority(record):
            if regime in self.controls_by_regime:
                dehumidifier, fogging = self.controls_by_regime[regime]
                return GreenLightHumidityControlCommand(
                    time_s=time_s,
                    dehumidifier_control=_clip_fraction(dehumidifier),
                    fogging_control=_clip_fraction(fogging),
                )
        dehumidifier, fogging = self.controls_by_regime["all"]
        return GreenLightHumidityControlCommand(
            time_s=time_s,
            dehumidifier_control=_clip_fraction(dehumidifier),
            fogging_control=_clip_fraction(fogging),
        )

    def schedule_for_records(
        self,
        records: tuple[CalibrationClimateRecord, ...],
    ) -> tuple[GreenLightHumidityControlCommand, ...]:
        commands: list[GreenLightHumidityControlCommand] = []
        for record, next_record in zip(records[:-1], records[1:], strict=True):
            commands.append(self.command_for_record(record, time_s=next_record.time_s))
        return tuple(commands)

    def as_dict(self) -> dict[str, object]:
        return {
            "dehumidifier_capacity_kg_m2_s": self.dehumidifier_capacity_kg_m2_s,
            "fogging_capacity_kg_m2_s": self.fogging_capacity_kg_m2_s,
            "controls_by_regime": {
                regime: {
                    "dehumidifier_control": controls[0],
                    "fogging_control": controls[1],
                }
                for regime, controls in sorted(self.controls_by_regime.items())
            },
        }


@dataclass(frozen=True)
class GreenLightLatentEquipmentVariant:
    """Parameter and latent-equipment switches for one validation variant."""

    name: str
    description: str
    parameters: GreenLightCalibrationParameters
    humidity_policy: GreenLightHumidityControlPolicy | None = None


@dataclass(frozen=True)
class GreenLightVariantPeriodMetrics:
    label: str
    split: str
    sufficient: bool
    assessment: str
    temperature_rmse_c: float
    relative_humidity_rmse_percent: float
    vapour_pressure_rmse_pa: float
    co2_rmse_ppm: float
    heat_residual_rms_w_m2: float
    vapour_residual_rms_kg_m2_s: float
    co2_residual_rms_mg_m2_s: float

    def as_dict(self) -> dict[str, object]:
        return self.__dict__


@dataclass(frozen=True)
class GreenLightVariantEvaluation:
    variant: GreenLightLatentEquipmentVariant
    train_periods: tuple[GreenLightVariantPeriodMetrics, ...]
    validation_periods: tuple[GreenLightVariantPeriodMetrics, ...]

    @property
    def validation_score(self) -> float:
        return _aggregate_variant_score(self.validation_periods)

    @property
    def validation_mean_temperature_rmse_c(self) -> float:
        return _mean_field(self.validation_periods, "temperature_rmse_c")

    @property
    def validation_mean_relative_humidity_rmse_percent(self) -> float:
        return _mean_field(self.validation_periods, "relative_humidity_rmse_percent")

    @property
    def validation_mean_vapour_pressure_rmse_pa(self) -> float:
        return _mean_field(self.validation_periods, "vapour_pressure_rmse_pa")

    @property
    def validation_mean_co2_rmse_ppm(self) -> float:
        return _mean_field(self.validation_periods, "co2_rmse_ppm")

    @property
    def validation_sufficient_fraction(self) -> float:
        if not self.validation_periods:
            return 0.0
        return sum(1 for period in self.validation_periods if period.sufficient) / len(self.validation_periods)

    def as_dict(self) -> dict[str, object]:
        return {
            "variant": {
                "name": self.variant.name,
                "description": self.variant.description,
                "parameters": self.variant.parameters.__dict__,
                "humidity_policy": (
                    None if self.variant.humidity_policy is None else self.variant.humidity_policy.as_dict()
                ),
            },
            "validation_score": self.validation_score,
            "validation_sufficient_fraction": self.validation_sufficient_fraction,
            "validation_mean_temperature_rmse_c": self.validation_mean_temperature_rmse_c,
            "validation_mean_relative_humidity_rmse_percent": self.validation_mean_relative_humidity_rmse_percent,
            "validation_mean_vapour_pressure_rmse_pa": self.validation_mean_vapour_pressure_rmse_pa,
            "validation_mean_co2_rmse_ppm": self.validation_mean_co2_rmse_ppm,
            "train_periods": [period.as_dict() for period in self.train_periods],
            "validation_periods": [period.as_dict() for period in self.validation_periods],
        }


@dataclass(frozen=True)
class GreenLightLatentEquipmentComparison:
    installation: str
    period_days: float
    stride_days: float
    train_period_count: int
    validation_period_count: int
    variants: tuple[GreenLightVariantEvaluation, ...]

    @property
    def best_validation_variant(self) -> GreenLightVariantEvaluation | None:
        if not self.variants:
            return None
        return min(self.variants, key=lambda variant: variant.validation_score)

    def as_dict(self) -> dict[str, object]:
        best = self.best_validation_variant
        return {
            "installation": self.installation,
            "period_days": self.period_days,
            "stride_days": self.stride_days,
            "train_period_count": self.train_period_count,
            "validation_period_count": self.validation_period_count,
            "best_validation_variant": None if best is None else best.variant.name,
            "variants": [variant.as_dict() for variant in self.variants],
        }


def compare_greenlight_latent_equipment_variants(
    records: tuple[CalibrationClimateRecord, ...],
    parameters: GreenLightCalibrationParameters,
    *,
    installation: str,
    period_days: float = 1.0,
    stride_days: float | None = None,
    max_periods: int | None = 12,
    train_fraction: float = 0.5,
    required_regime_samples: dict[str, int] | None = None,
) -> GreenLightLatentEquipmentComparison:
    """Compare latent CO2/humidity hypotheses on train/hold-out periods."""

    if not 0.0 < train_fraction < 1.0:
        raise ValueError("train_fraction must be in (0, 1)")
    selected_stride_days = period_days if stride_days is None else stride_days
    valid_records, _dropped = filter_greenlight_replay_records(records)
    periods = split_greenlight_records_into_periods(
        valid_records,
        period_days=period_days,
        stride_days=selected_stride_days,
        max_periods=max_periods,
    )
    if len(periods) < 2:
        raise ValueError("at least two periods are required")
    train_count = max(1, min(len(periods) - 1, int(round(len(periods) * train_fraction))))
    train_periods = periods[:train_count]
    validation_periods = periods[train_count:]

    baseline_train_results = tuple(
        _simulate_period(period, parameters, installation=installation)
        for period in train_periods
    )
    humidity_policy = infer_greenlight_regime_humidity_policy(baseline_train_results)
    variants = default_greenlight_latent_equipment_variants(parameters, humidity_policy=humidity_policy)
    evaluations = tuple(
        _evaluate_variant(
            variant,
            train_periods,
            validation_periods,
            installation=installation,
            period_days=period_days,
            required_regime_samples=required_regime_samples,
        )
        for variant in variants
    )
    return GreenLightLatentEquipmentComparison(
        installation=installation.upper(),
        period_days=period_days,
        stride_days=selected_stride_days,
        train_period_count=len(train_periods),
        validation_period_count=len(validation_periods),
        variants=evaluations,
    )


def infer_greenlight_regime_humidity_policy(
    train_results: tuple[GreenLightValidationResult, ...],
    *,
    default_capacity_kg_m2_s: float = 5.0e-6,
    capacity_quantile: float = 0.95,
) -> GreenLightHumidityControlPolicy:
    """Infer a regime-conditioned humidity-equipment policy from train residuals."""

    if not train_results:
        raise ValueError("train_results must not be empty")
    if default_capacity_kg_m2_s <= 0.0:
        raise ValueError("default_capacity_kg_m2_s must be positive")
    if not 0.0 <= capacity_quantile <= 1.0:
        raise ValueError("capacity_quantile must be in [0, 1]")

    desired_by_regime: dict[str, list[tuple[float, float]]] = {}
    required_dehumidification: list[float] = []
    required_fogging: list[float] = []
    for result in train_results:
        samples_by_time = {sample.time_s: sample for sample in result.samples}
        for inferred in result.humidity_control_inference(
            dehumidifier_capacity_kg_m2_s=default_capacity_kg_m2_s,
            fogging_capacity_kg_m2_s=default_capacity_kg_m2_s,
        ):
            sample = samples_by_time.get(inferred.time_s)
            if sample is None:
                continue
            dehumidification = inferred.inferred_dehumidification_kg_m2_s + inferred.unexplained_vapour_sink_kg_m2_s
            fogging = inferred.inferred_fogging_kg_m2_s + inferred.unexplained_vapour_source_kg_m2_s
            required_dehumidification.append(dehumidification)
            required_fogging.append(fogging)
            for regime in _sample_regimes(sample):
                desired_by_regime.setdefault(regime, []).append((dehumidification, fogging))

    dehumidifier_capacity = max(default_capacity_kg_m2_s, _percentile(tuple(required_dehumidification), capacity_quantile))
    fogging_capacity = max(default_capacity_kg_m2_s, _percentile(tuple(required_fogging), capacity_quantile))
    controls: dict[str, tuple[float, float]] = {}
    for regime, values in desired_by_regime.items():
        dehumidification = mean(value[0] for value in values) / dehumidifier_capacity
        fogging = mean(value[1] for value in values) / fogging_capacity
        controls[regime] = (_clip_fraction(dehumidification), _clip_fraction(fogging))
    controls.setdefault("all", (0.0, 0.0))
    return GreenLightHumidityControlPolicy(
        dehumidifier_capacity_kg_m2_s=dehumidifier_capacity,
        fogging_capacity_kg_m2_s=fogging_capacity,
        controls_by_regime=controls,
    )


def default_greenlight_latent_equipment_variants(
    parameters: GreenLightCalibrationParameters,
    *,
    humidity_policy: GreenLightHumidityControlPolicy,
) -> tuple[GreenLightLatentEquipmentVariant, ...]:
    """Return the standard model-structure variants for latent-equipment checks."""

    co2_mixing = replace(
        parameters,
        co2_local_volume_fraction=0.25,
        co2_local_exchange_rate_s=0.001,
        co2_local_injection_capture_fraction=0.3,
        co2_sensor_global_weight=0.0,
    )
    dynamic_condensation = replace(
        parameters,
        dynamic_condensation_enabled=True,
        cover_condensation_area_fraction=1.0,
        cover_condensation_air_temperature_weight=0.35,
        cover_condensation_time_constant_s=1800.0,
        cover_condensation_heat_exchange_base_w_m2_k=2.8,
        cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s=1.2,
    )
    combined = replace(
        co2_mixing,
        dynamic_condensation_enabled=True,
        cover_condensation_area_fraction=1.0,
        cover_condensation_air_temperature_weight=0.35,
        cover_condensation_time_constant_s=1800.0,
        cover_condensation_heat_exchange_base_w_m2_k=2.8,
        cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s=1.2,
    )
    return (
        GreenLightLatentEquipmentVariant(
            name="baseline",
            description="Calibrated parameters without latent equipment replay.",
            parameters=parameters,
        ),
        GreenLightLatentEquipmentVariant(
            name="co2_local_mixing",
            description="Sensor-local CO2 enrichment and mixing memory hypothesis.",
            parameters=co2_mixing,
        ),
        GreenLightLatentEquipmentVariant(
            name="humidity_policy",
            description="Regime-conditioned dehumidifier/fogging policy inferred from training residuals.",
            parameters=parameters,
            humidity_policy=humidity_policy,
        ),
        GreenLightLatentEquipmentVariant(
            name="dynamic_condensation",
            description="Dynamic cover condensation sink in addition to replay condensation.",
            parameters=dynamic_condensation,
        ),
        GreenLightLatentEquipmentVariant(
            name="combined_latent",
            description="CO2 local mixing, dynamic condensation and inferred humidity-control policy.",
            parameters=combined,
            humidity_policy=humidity_policy,
        ),
    )


def write_greenlight_latent_equipment_comparison_outputs(
    comparison: GreenLightLatentEquipmentComparison,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    json_path = destination / "latent_equipment_comparison.json"
    report_path = destination / "latent_equipment_comparison.md"
    json_path.write_text(json.dumps(comparison.as_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_report(comparison, report_path)
    return json_path, report_path


def _evaluate_variant(
    variant: GreenLightLatentEquipmentVariant,
    train_periods: tuple[tuple[CalibrationClimateRecord, ...], ...],
    validation_periods: tuple[tuple[CalibrationClimateRecord, ...], ...],
    *,
    installation: str,
    period_days: float,
    required_regime_samples: dict[str, int] | None,
) -> GreenLightVariantEvaluation:
    train_metrics = tuple(
        _period_metrics(
            label=f"train_{index:02d}",
            split="train",
            result=_simulate_period(period, variant.parameters, installation=installation, humidity_policy=variant.humidity_policy),
            period_days=period_days,
            required_regime_samples=required_regime_samples,
        )
        for index, period in enumerate(train_periods, start=1)
    )
    validation_metrics = tuple(
        _period_metrics(
            label=f"validation_{index:02d}",
            split="validation",
            result=_simulate_period(period, variant.parameters, installation=installation, humidity_policy=variant.humidity_policy),
            period_days=period_days,
            required_regime_samples=required_regime_samples,
        )
        for index, period in enumerate(validation_periods, start=1)
    )
    return GreenLightVariantEvaluation(
        variant=variant,
        train_periods=train_metrics,
        validation_periods=validation_metrics,
    )


def _simulate_period(
    records: tuple[CalibrationClimateRecord, ...],
    parameters: GreenLightCalibrationParameters,
    *,
    installation: str,
    humidity_policy: GreenLightHumidityControlPolicy | None = None,
) -> GreenLightValidationResult:
    humidity_schedule = () if humidity_policy is None else humidity_policy.schedule_for_records(records)
    return simulate_greenlight_open_loop(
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
        humidity_control_schedule=humidity_schedule,
        dehumidifier_capacity_kg_m2_s=(
            0.0 if humidity_policy is None else humidity_policy.dehumidifier_capacity_kg_m2_s
        ),
        fogging_capacity_kg_m2_s=0.0 if humidity_policy is None else humidity_policy.fogging_capacity_kg_m2_s,
    )


def _period_metrics(
    *,
    label: str,
    split: str,
    result: GreenLightValidationResult,
    period_days: float,
    required_regime_samples: dict[str, int] | None,
) -> GreenLightVariantPeriodMetrics:
    sufficiency = greenlight_period_sufficiency(
        result,
        min_samples=int(period_days * 288 * 0.9),
        min_duration_days=period_days * 0.9,
        required_regime_samples=DEFAULT_REQUIRED_REGIME_SAMPLES if required_regime_samples is None else required_regime_samples,
    )
    residual = result.residual_summary()
    return GreenLightVariantPeriodMetrics(
        label=label,
        split=split,
        sufficient=sufficiency.sufficient,
        assessment=result.assessment(),
        temperature_rmse_c=result.metrics["air_temperature_c"].rmse,
        relative_humidity_rmse_percent=result.metrics["relative_humidity_percent"].rmse,
        vapour_pressure_rmse_pa=result.metrics["vapour_pressure_pa"].rmse,
        co2_rmse_ppm=result.metrics["co2_ppm"].rmse,
        heat_residual_rms_w_m2=residual.heat_correction_w_m2.rms,
        vapour_residual_rms_kg_m2_s=residual.vapour_source_kg_m2_s.rms,
        co2_residual_rms_mg_m2_s=residual.co2_source_mg_m2_s.rms,
    )


def _write_report(comparison: GreenLightLatentEquipmentComparison, path: Path) -> None:
    best = comparison.best_validation_variant
    lines = [
        "# GreenLight Latent Equipment Comparison",
        "",
        f"- Installation: `{comparison.installation}`",
        f"- Period length: {comparison.period_days:g} d",
        f"- Stride: {comparison.stride_days:g} d",
        f"- Train periods: {comparison.train_period_count}",
        f"- Validation periods: {comparison.validation_period_count}",
        f"- Best validation variant: `{best.variant.name if best is not None else 'none'}`",
        "",
        "## Validation Summary",
        "",
        "| Variant | Score | Sufficient fraction | T RMSE C | RH RMSE pp | Vapour RMSE Pa | CO2 RMSE ppm | Description |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for evaluation in sorted(comparison.variants, key=lambda item: item.validation_score):
        lines.append(
            f"| `{evaluation.variant.name}` | {evaluation.validation_score:.4g} | "
            f"{evaluation.validation_sufficient_fraction:.3g} | "
            f"{evaluation.validation_mean_temperature_rmse_c:.3g} | "
            f"{evaluation.validation_mean_relative_humidity_rmse_percent:.3g} | "
            f"{evaluation.validation_mean_vapour_pressure_rmse_pa:.3g} | "
            f"{evaluation.validation_mean_co2_rmse_ppm:.3g} | {evaluation.variant.description} |"
        )
    lines.extend(["", "## Latent Humidity Policy", ""])
    policy = next((variant.variant.humidity_policy for variant in comparison.variants if variant.variant.humidity_policy is not None), None)
    if policy is None:
        lines.append("No humidity policy was inferred.")
    else:
        lines.extend(
            [
                f"- Dehumidifier capacity: {policy.dehumidifier_capacity_kg_m2_s:.3g} kg m-2 s-1",
                f"- Fogging capacity: {policy.fogging_capacity_kg_m2_s:.3g} kg m-2 s-1",
                "",
                "| Regime | Dehumidifier control | Fogging control |",
                "| --- | ---: | ---: |",
            ]
        )
        for regime, controls in sorted(policy.controls_by_regime.items()):
            lines.append(f"| `{regime}` | {controls[0]:.3g} | {controls[1]:.3g} |")
    lines.extend(["", "## Interpretation", ""])
    lines.append(
        "A latent-equipment variant is useful only if it improves hold-out periods, "
        "not merely the training periods used to infer the equivalent controls."
    )
    lines.append(
        "If the humidity-policy variants do not improve vapour/RH on validation, "
        "the residuals are more likely caused by missing storage/condensation physics "
        "or control signals that require a richer state estimator."
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _sample_regimes(sample: GreenLightSimulationSample) -> tuple[str, ...]:
    regimes = ["all"]
    regimes.append("lighting_on" if sample.lighting_power_w_m2 > 1.0 else "lighting_off")
    regimes.append("roof_open" if sample.roof_opening > 0.05 else "roof_closed")
    regimes.append("screen_closed" if sample.screen_closure >= 0.5 else "screen_open")
    regimes.append("heating_on" if sample.heating_power_w_m2 > 1.0 else "heating_off")
    regimes.append("high_humidity" if sample.measured_relative_humidity_percent >= 85.0 else "normal_humidity")
    return tuple(regimes)


def _record_regime_priority(record: CalibrationClimateRecord) -> tuple[str, ...]:
    lighting = "lighting_on" if (record.lighting_percent or 0.0) > 1.0 else "lighting_off"
    roof_opening = _mean_or_zero(_defined(record.vent_lee_percent, record.vent_wind_percent))
    roof = "roof_open" if roof_opening > 5.0 else "roof_closed"
    screen = (
        "screen_closed"
        if max(_defined(record.energy_screen_percent, record.blackout_screen_percent), default=0.0) >= 50.0
        else "screen_open"
    )
    heating = (
        "heating_on"
        if max(_defined(record.pipe_grow_temperature_c, record.pipe_low_temperature_c), default=0.0) > 25.0
        else "heating_off"
    )
    humidity = (
        "high_humidity"
        if record.indoor_relative_humidity_percent is not None and record.indoor_relative_humidity_percent >= 85.0
        else "normal_humidity"
    )
    return (humidity, roof, lighting, screen, heating, "all")


def _aggregate_variant_score(periods: tuple[GreenLightVariantPeriodMetrics, ...]) -> float:
    if not periods:
        return float("inf")
    return mean(
        period.temperature_rmse_c / 5.0
        + period.relative_humidity_rmse_percent / 20.0
        + period.vapour_pressure_rmse_pa / 500.0
        + period.co2_rmse_ppm / 350.0
        + 0.15 * period.heat_residual_rms_w_m2 / 15.0
        + 0.15 * period.vapour_residual_rms_kg_m2_s / 4.0e-6
        + 0.15 * period.co2_residual_rms_mg_m2_s / 1.0
        for period in periods
    )


def _mean_field(periods: tuple[GreenLightVariantPeriodMetrics, ...], name: str) -> float:
    if not periods:
        return 0.0
    return mean(float(getattr(period, name)) for period in periods)


def _percentile(values: tuple[float, ...], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(fraction * (len(ordered) - 1)))))
    return ordered[index]


def _clip_fraction(value: float) -> float:
    return max(0.0, min(1.0, value))


def _defined(*values: float | None) -> tuple[float, ...]:
    return tuple(value for value in values if value is not None)


def _mean_or_zero(values: tuple[float, ...]) -> float:
    return mean(values) if values else 0.0


__all__ = [
    "GreenLightHumidityControlPolicy",
    "GreenLightLatentEquipmentComparison",
    "GreenLightLatentEquipmentVariant",
    "GreenLightVariantEvaluation",
    "GreenLightVariantPeriodMetrics",
    "compare_greenlight_latent_equipment_variants",
    "default_greenlight_latent_equipment_variants",
    "infer_greenlight_regime_humidity_policy",
    "write_greenlight_latent_equipment_comparison_outputs",
]
