"""Accuracy metrics, residual attribution and regime breakdowns for GreenLight validation.

Extracted from greenlight_validation.py. Regime metrics exist because an aggregate RMSE hides
where a model is wrong: this repository's day/night and humid/dry splits are what localised the
night-time thermal divergence and the day-wet/night-dry moisture swing.

This module is the leaf of the GreenLight validation layering: it scores sample and metric
containers and constructs none of the result types, so greenlight_types can import it (its
result classes expose these as methods) without a cycle. The sample types named in the
annotations are therefore deliberately not imported -- see greenlight_types.
"""

from __future__ import annotations

from statistics import mean

from greenflux.analysis.metrics import DynamicRegressionMetrics, RegressionMetrics


def _metrics(
    samples: tuple[GreenLightSimulationSample, ...] | list[GreenLightSimulationSample],
) -> dict[str, RegressionMetrics]:
    return {
        "air_temperature_c": RegressionMetrics.from_series(
            (sample.measured_air_temperature_c for sample in samples),
            (sample.simulated_air_temperature_c for sample in samples),
        ),
        "relative_humidity_percent": RegressionMetrics.from_series(
            (sample.measured_relative_humidity_percent for sample in samples),
            (sample.simulated_relative_humidity_percent for sample in samples),
        ),
        "vapour_pressure_pa": RegressionMetrics.from_series(
            (sample.measured_vapour_pressure_pa for sample in samples),
            (sample.simulated_vapour_pressure_pa for sample in samples),
        ),
        "co2_ppm": RegressionMetrics.from_series(
            (sample.measured_co2_ppm for sample in samples),
            (sample.simulated_co2_ppm for sample in samples),
        ),
    }


def greenlight_dynamic_metrics(
    samples: tuple[GreenLightSimulationSample, ...] | list[GreenLightSimulationSample],
    *,
    window_s: float | None = 86400.0,
) -> dict[str, DynamicRegressionMetrics]:
    if len(samples) < 2:
        raise ValueError("dynamic GreenLight metrics require at least two samples")
    times = tuple(sample.time_s for sample in samples)
    return {
        "air_temperature_c": DynamicRegressionMetrics.from_time_series(
            times,
            (sample.measured_air_temperature_c for sample in samples),
            (sample.simulated_air_temperature_c for sample in samples),
            window_s=window_s,
        ),
        "relative_humidity_percent": DynamicRegressionMetrics.from_time_series(
            times,
            (sample.measured_relative_humidity_percent for sample in samples),
            (sample.simulated_relative_humidity_percent for sample in samples),
            window_s=window_s,
        ),
        "vapour_pressure_pa": DynamicRegressionMetrics.from_time_series(
            times,
            (sample.measured_vapour_pressure_pa for sample in samples),
            (sample.simulated_vapour_pressure_pa for sample in samples),
            window_s=window_s,
        ),
        "co2_ppm": DynamicRegressionMetrics.from_time_series(
            times,
            (sample.measured_co2_ppm for sample in samples),
            (sample.simulated_co2_ppm for sample in samples),
            window_s=window_s,
        ),
    }


def greenlight_regime_metrics(
    samples: tuple[GreenLightSimulationSample, ...],
    *,
    min_samples: int = 2,
) -> dict[str, dict[str, RegressionMetrics]]:
    """Compute validation metrics by operating regime.

    Regime metrics are intentionally orthogonal to the global fit. They expose
    whether calibration only works in the average case or remains credible
    during heating, ventilation, screen, lighting and CO2 dosing transitions.
    """

    if min_samples < 1:
        raise ValueError("min_samples must be positive")
    result: dict[str, dict[str, RegressionMetrics]] = {}
    for regime_name, regime_samples in _regime_samples(samples).items():
        if len(regime_samples) < min_samples:
            continue
        result[regime_name] = _metrics(tuple(regime_samples))
    return result


def greenlight_regime_sample_counts(
    samples: tuple[GreenLightSimulationSample, ...],
) -> dict[str, int]:
    """Return sample counts for each operating regime."""

    return {regime: len(regime_samples) for regime, regime_samples in _regime_samples(samples).items()}


def _regime_samples(
    samples: tuple[GreenLightSimulationSample, ...],
) -> dict[str, tuple[GreenLightSimulationSample, ...]]:
    return {
        "heating_on": tuple(sample for sample in samples if sample.heating_power_w_m2 > 1.0),
        "heating_off": tuple(sample for sample in samples if sample.heating_power_w_m2 <= 1.0),
        "roof_open": tuple(sample for sample in samples if sample.roof_opening > 0.01),
        "roof_closed": tuple(sample for sample in samples if sample.roof_opening <= 0.01),
        "screen_closed": tuple(sample for sample in samples if sample.screen_closure > 0.5),
        "screen_open": tuple(sample for sample in samples if sample.screen_closure <= 0.01),
        "lighting_on": tuple(sample for sample in samples if sample.lighting_power_w_m2 > 1.0),
        "lighting_off": tuple(sample for sample in samples if sample.lighting_power_w_m2 <= 1.0),
        "co2_injection_on": tuple(sample for sample in samples if sample.measured_co2_injection_signal > 0.0),
        "co2_injection_off": tuple(sample for sample in samples if sample.measured_co2_injection_signal == 0.0),
        "high_humidity": tuple(sample for sample in samples if sample.measured_relative_humidity_percent >= 85.0),
        "normal_humidity": tuple(sample for sample in samples if sample.measured_relative_humidity_percent < 85.0),
    }


def _regime_objective_score(
    regime_metrics: dict[str, dict[str, RegressionMetrics]],
    objective: GreenLightCalibrationObjective,
) -> float:
    if not regime_metrics:
        return 0.0
    scores = tuple(_metrics_objective_score(metrics, objective) for metrics in regime_metrics.values())
    return mean(scores)


def _residual_objective_score(
    summary: GreenLightResidualSummary,
    objective: GreenLightCalibrationObjective,
) -> float:
    if summary.sample_count == 0:
        return 0.0
    return (
        objective.heat_residual_weight * summary.heat_correction_w_m2.rms / objective.heat_residual_scale_w_m2
        + objective.vapour_residual_weight * summary.vapour_source_kg_m2_s.rms / objective.vapour_residual_scale_kg_m2_s
        + objective.co2_residual_weight * summary.co2_source_mg_m2_s.rms / objective.co2_residual_scale_mg_m2_s
    )


def _metrics_objective_score(
    metrics: dict[str, RegressionMetrics],
    objective: GreenLightCalibrationObjective,
) -> float:
    return (
        objective.temperature_weight * metrics["air_temperature_c"].rmse / objective.temperature_scale_c
        + objective.humidity_weight * metrics["relative_humidity_percent"].rmse / objective.humidity_scale_percent
        + objective.vapour_pressure_weight * metrics["vapour_pressure_pa"].rmse / objective.vapour_pressure_scale_pa
        + objective.co2_weight * metrics["co2_ppm"].rmse / objective.co2_scale_ppm
    )
