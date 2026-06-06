"""Bias diagnostics for GreenLight multi-period replay."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from statistics import mean

from greenflux.analysis.greenlight_periods import GreenLightPeriodValidationSummary
from greenflux.analysis.greenlight_validation import GreenLightSimulationSample
from greenflux.analysis.metrics import RegressionMetrics


@dataclass(frozen=True)
class GreenLightBiasMetrics:
    """Bias diagnostics for one state variable in one sample group."""

    count: int
    bias: float
    rmse: float
    mean_observed: float
    mean_predicted: float

    @classmethod
    def from_series(cls, observed, predicted) -> "GreenLightBiasMetrics":
        metrics = RegressionMetrics.from_series(observed, predicted)
        return cls(
            count=metrics.count,
            bias=metrics.bias,
            rmse=metrics.rmse,
            mean_observed=metrics.mean_observed,
            mean_predicted=metrics.mean_predicted,
        )

    def as_dict(self) -> dict[str, float | int]:
        return {
            "count": self.count,
            "bias": self.bias,
            "rmse": self.rmse,
            "mean_observed": self.mean_observed,
            "mean_predicted": self.mean_predicted,
        }


@dataclass(frozen=True)
class GreenLightRegimeBias:
    """Bias diagnostics for a physical operating regime."""

    regime: str
    sample_count: int
    metrics: dict[str, GreenLightBiasMetrics]

    def as_dict(self) -> dict[str, object]:
        return {
            "regime": self.regime,
            "sample_count": self.sample_count,
            "metrics": {name: metrics.as_dict() for name, metrics in self.metrics.items()},
        }


@dataclass(frozen=True)
class GreenLightPeriodBias:
    """Bias diagnostics for one validation period."""

    label: str
    sufficient: bool
    duration_days: float
    sample_count: int
    regimes: tuple[GreenLightRegimeBias, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "label": self.label,
            "sufficient": self.sufficient,
            "duration_days": self.duration_days,
            "sample_count": self.sample_count,
            "regimes": [regime.as_dict() for regime in self.regimes],
        }


@dataclass(frozen=True)
class GreenLightBiasDiagnosticSummary:
    """Multi-period bias diagnostic summary."""

    installation: str
    period_count: int
    sufficient_period_count: int
    periods: tuple[GreenLightPeriodBias, ...]
    aggregate_regimes: tuple[GreenLightRegimeBias, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "installation": self.installation,
            "period_count": self.period_count,
            "sufficient_period_count": self.sufficient_period_count,
            "periods": [period.as_dict() for period in self.periods],
            "aggregate_regimes": [regime.as_dict() for regime in self.aggregate_regimes],
            "dominant_biases": [item.as_dict() for item in dominant_greenlight_biases(self)],
        }


@dataclass(frozen=True)
class GreenLightDominantBias:
    """Largest absolute aggregate bias entry."""

    regime: str
    variable: str
    bias: float
    rmse: float
    sample_count: int
    interpretation: str

    def as_dict(self) -> dict[str, object]:
        return {
            "regime": self.regime,
            "variable": self.variable,
            "bias": self.bias,
            "rmse": self.rmse,
            "sample_count": self.sample_count,
            "interpretation": self.interpretation,
        }


def diagnose_greenlight_period_bias(
    summary: GreenLightPeriodValidationSummary,
    *,
    min_regime_samples: int = 8,
    sufficient_only: bool = True,
) -> GreenLightBiasDiagnosticSummary:
    """Build bias diagnostics from a GreenLight period validation summary."""

    if min_regime_samples < 1:
        raise ValueError("min_regime_samples must be positive")
    selected_periods = summary.sufficient_periods if sufficient_only else summary.evaluated_periods
    period_biases = tuple(_period_bias(period, min_regime_samples=min_regime_samples) for period in selected_periods)
    aggregate_samples = tuple(sample for period in selected_periods for sample in period.result.samples)
    aggregate_regimes = _regime_biases(aggregate_samples, min_regime_samples=min_regime_samples)
    return GreenLightBiasDiagnosticSummary(
        installation=summary.installation,
        period_count=len(summary.evaluated_periods),
        sufficient_period_count=len(summary.sufficient_periods),
        periods=period_biases,
        aggregate_regimes=aggregate_regimes,
    )


def dominant_greenlight_biases(
    summary: GreenLightBiasDiagnosticSummary,
    *,
    limit: int = 8,
) -> tuple[GreenLightDominantBias, ...]:
    """Return the largest absolute aggregate biases across regimes and variables."""

    candidates: list[GreenLightDominantBias] = []
    for regime in summary.aggregate_regimes:
        for variable, metrics in regime.metrics.items():
            candidates.append(
                GreenLightDominantBias(
                    regime=regime.regime,
                    variable=variable,
                    bias=metrics.bias,
                    rmse=metrics.rmse,
                    sample_count=metrics.count,
                    interpretation=_interpret_bias(regime.regime, variable, metrics.bias),
                )
            )
    ranked = sorted(candidates, key=lambda item: abs(_normalized_bias(item.variable, item.bias)), reverse=True)
    return tuple(ranked[:limit])


def write_greenlight_bias_diagnostics(
    summary: GreenLightBiasDiagnosticSummary,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    """Write JSON and Markdown bias diagnostics."""

    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    json_path = destination / "bias_diagnostics.json"
    report_path = destination / "bias_diagnostics.md"
    json_path.write_text(json.dumps(summary.as_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_bias_report(summary, report_path)
    return json_path, report_path


def _period_bias(period, *, min_regime_samples: int) -> GreenLightPeriodBias:
    return GreenLightPeriodBias(
        label=period.label,
        sufficient=period.sufficiency.sufficient,
        duration_days=period.duration_days,
        sample_count=len(period.result.samples),
        regimes=_regime_biases(period.result.samples, min_regime_samples=min_regime_samples),
    )


def _regime_biases(
    samples: tuple[GreenLightSimulationSample, ...],
    *,
    min_regime_samples: int,
) -> tuple[GreenLightRegimeBias, ...]:
    regimes = _sample_groups(samples)
    results: list[GreenLightRegimeBias] = []
    for name, group in regimes.items():
        if len(group) < min_regime_samples:
            continue
        results.append(
            GreenLightRegimeBias(
                regime=name,
                sample_count=len(group),
                metrics=_bias_metrics(group),
            )
        )
    return tuple(results)


def _sample_groups(samples: tuple[GreenLightSimulationSample, ...]) -> dict[str, tuple[GreenLightSimulationSample, ...]]:
    return {
        "all": samples,
        "day_lighting_on": tuple(sample for sample in samples if sample.lighting_power_w_m2 > 1.0),
        "night_lighting_off": tuple(sample for sample in samples if sample.lighting_power_w_m2 <= 1.0),
        "screen_closed": tuple(sample for sample in samples if sample.screen_closure >= 0.5),
        "screen_open": tuple(sample for sample in samples if sample.screen_closure < 0.5),
        "heating_on": tuple(sample for sample in samples if sample.heating_power_w_m2 > 1.0),
        "heating_off": tuple(sample for sample in samples if sample.heating_power_w_m2 <= 1.0),
        "roof_open": tuple(sample for sample in samples if sample.roof_opening > 0.05),
        "roof_closed": tuple(sample for sample in samples if sample.roof_opening <= 0.05),
        "co2_dosing_on": tuple(sample for sample in samples if sample.measured_co2_injection_signal > 0.5),
        "co2_dosing_off": tuple(sample for sample in samples if sample.measured_co2_injection_signal <= 0.5),
        "high_humidity": tuple(sample for sample in samples if sample.measured_relative_humidity_percent >= 85.0),
        "normal_humidity": tuple(sample for sample in samples if sample.measured_relative_humidity_percent < 85.0),
    }


def _bias_metrics(samples: tuple[GreenLightSimulationSample, ...]) -> dict[str, GreenLightBiasMetrics]:
    return {
        "air_temperature_c": GreenLightBiasMetrics.from_series(
            (sample.measured_air_temperature_c for sample in samples),
            (sample.simulated_air_temperature_c for sample in samples),
        ),
        "relative_humidity_percent": GreenLightBiasMetrics.from_series(
            (sample.measured_relative_humidity_percent for sample in samples),
            (sample.simulated_relative_humidity_percent for sample in samples),
        ),
        "vapour_pressure_pa": GreenLightBiasMetrics.from_series(
            (sample.measured_vapour_pressure_pa for sample in samples),
            (sample.simulated_vapour_pressure_pa for sample in samples),
        ),
        "co2_ppm": GreenLightBiasMetrics.from_series(
            (sample.measured_co2_ppm for sample in samples),
            (sample.simulated_co2_ppm for sample in samples),
        ),
    }


def _normalized_bias(variable: str, bias: float) -> float:
    scales = {
        "air_temperature_c": 3.0,
        "relative_humidity_percent": 10.0,
        "vapour_pressure_pa": 400.0,
        "co2_ppm": 250.0,
    }
    return bias / scales[variable]


def _interpret_bias(regime: str, variable: str, bias: float) -> str:
    sign = "over-predicted" if bias > 0.0 else "under-predicted"
    if variable == "air_temperature_c":
        if regime in {"heating_on", "screen_closed", "night_lighting_off"}:
            return f"{sign} temperature in {regime}; inspect heating/envelope/screen boundary states"
        if regime == "day_lighting_on":
            return f"{sign} temperature during lighting; inspect lamp heat partition or fixture cooling"
        return f"{sign} temperature; inspect slow thermal boundary initialization"
    if variable in {"relative_humidity_percent", "vapour_pressure_pa"}:
        if regime in {"screen_closed", "high_humidity", "night_lighting_off"}:
            return f"{sign} humidity/vapour in {regime}; inspect condensation, screen/floor storage or hidden humidity control"
        return f"{sign} humidity/vapour; inspect crop transpiration, ventilation and moisture storage"
    if variable == "co2_ppm":
        if regime == "co2_dosing_on":
            return f"{sign} CO2 during dosing; inspect dosing duty, local mixing and sensor placement"
        if regime == "roof_open":
            return f"{sign} CO2 with roof open; inspect ventilation CO2 exchange"
        return f"{sign} CO2; inspect initial CO2 memory, dosing pulses and ventilation losses"
    return f"{sign} {variable}"


def _write_bias_report(summary: GreenLightBiasDiagnosticSummary, path: Path) -> None:
    lines = [
        "# GreenLight Bias Diagnostics",
        "",
        f"- Installation: `{summary.installation}`",
        f"- Evaluated periods: {summary.period_count}",
        f"- Sufficient periods: {summary.sufficient_period_count}",
        "",
        "## Dominant Aggregate Biases",
        "",
        "| Regime | Variable | Bias | RMSE | Samples | Interpretation |",
        "| --- | --- | ---: | ---: | ---: | --- |",
    ]
    for item in dominant_greenlight_biases(summary):
        lines.append(
            f"| `{item.regime}` | `{item.variable}` | {item.bias:.4g} | {item.rmse:.4g} | "
            f"{item.sample_count} | {item.interpretation} |"
        )
    lines.extend(
        [
            "",
            "## Aggregate Regimes",
            "",
            "| Regime | Samples | T bias C | RH bias pp | Vapour bias Pa | CO2 bias ppm |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for regime in summary.aggregate_regimes:
        metrics = regime.metrics
        lines.append(
            f"| `{regime.regime}` | {regime.sample_count} | "
            f"{metrics['air_temperature_c'].bias:.4g} | "
            f"{metrics['relative_humidity_percent'].bias:.4g} | "
            f"{metrics['vapour_pressure_pa'].bias:.4g} | "
            f"{metrics['co2_ppm'].bias:.4g} |"
        )
    lines.extend(["", "## Period Overview", "", "| Period | Samples | T bias C | RH bias pp | Vapour bias Pa | CO2 bias ppm |", "| --- | ---: | ---: | ---: | ---: | ---: |"])
    for period in summary.periods:
        all_regime = next((regime for regime in period.regimes if regime.regime == "all"), None)
        if all_regime is None:
            continue
        metrics = all_regime.metrics
        lines.append(
            f"| `{period.label}` | {period.sample_count} | "
            f"{metrics['air_temperature_c'].bias:.4g} | "
            f"{metrics['relative_humidity_percent'].bias:.4g} | "
            f"{metrics['vapour_pressure_pa'].bias:.4g} | "
            f"{metrics['co2_ppm'].bias:.4g} |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


__all__ = [
    "GreenLightBiasDiagnosticSummary",
    "GreenLightBiasMetrics",
    "GreenLightDominantBias",
    "GreenLightPeriodBias",
    "GreenLightRegimeBias",
    "diagnose_greenlight_period_bias",
    "dominant_greenlight_biases",
    "write_greenlight_bias_diagnostics",
]
