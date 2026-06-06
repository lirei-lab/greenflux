"""Residual-input correlation diagnostics for GreenLight replay."""

from __future__ import annotations

import json
from dataclasses import dataclass
from math import sqrt
from pathlib import Path
from statistics import mean

from greenflux.analysis.greenlight_periods import GreenLightPeriodValidationSummary
from greenflux.io.calibration_data import CalibrationClimateRecord


DEFAULT_RESIDUAL_LAGS_MINUTES: tuple[float, ...] = (0.0, 5.0, 10.0, 30.0, 60.0, 120.0)


@dataclass(frozen=True)
class ResidualInputCorrelation:
    """Correlation between one inferred residual and one input signal."""

    residual: str
    input_signal: str
    lag_minutes: float
    count: int
    correlation: float
    interpretation: str

    @property
    def abs_correlation(self) -> float:
        return abs(self.correlation)

    def as_dict(self) -> dict[str, object]:
        return {
            "residual": self.residual,
            "input_signal": self.input_signal,
            "lag_minutes": self.lag_minutes,
            "count": self.count,
            "correlation": self.correlation,
            "abs_correlation": self.abs_correlation,
            "interpretation": self.interpretation,
        }


@dataclass(frozen=True)
class ResidualRegimeSummary:
    """Mean and RMS residuals for one operating regime."""

    regime: str
    sample_count: int
    heat_mean_w_m2: float
    heat_rms_w_m2: float
    vapour_mean_kg_m2_s: float
    vapour_rms_kg_m2_s: float
    co2_mean_mg_m2_s: float
    co2_rms_mg_m2_s: float

    def as_dict(self) -> dict[str, object]:
        return {
            "regime": self.regime,
            "sample_count": self.sample_count,
            "heat_mean_w_m2": self.heat_mean_w_m2,
            "heat_rms_w_m2": self.heat_rms_w_m2,
            "vapour_mean_kg_m2_s": self.vapour_mean_kg_m2_s,
            "vapour_rms_kg_m2_s": self.vapour_rms_kg_m2_s,
            "co2_mean_mg_m2_s": self.co2_mean_mg_m2_s,
            "co2_rms_mg_m2_s": self.co2_rms_mg_m2_s,
        }


@dataclass(frozen=True)
class GreenLightResidualCorrelationDiagnostic:
    """Residual-input correlation diagnostic for a multi-period replay."""

    installation: str
    period_count: int
    sufficient_period_count: int
    sample_count: int
    lags_minutes: tuple[float, ...]
    correlations: tuple[ResidualInputCorrelation, ...]
    regime_summaries: tuple[ResidualRegimeSummary, ...]

    def strongest_correlations(self, *, limit: int = 12) -> tuple[ResidualInputCorrelation, ...]:
        return tuple(sorted(self.correlations, key=lambda item: item.abs_correlation, reverse=True)[:limit])

    def as_dict(self) -> dict[str, object]:
        return {
            "installation": self.installation,
            "period_count": self.period_count,
            "sufficient_period_count": self.sufficient_period_count,
            "sample_count": self.sample_count,
            "lags_minutes": list(self.lags_minutes),
            "strongest_correlations": [item.as_dict() for item in self.strongest_correlations()],
            "correlations": [item.as_dict() for item in self.correlations],
            "regime_summaries": [item.as_dict() for item in self.regime_summaries],
        }


@dataclass(frozen=True)
class _ResidualInputRow:
    time_s: float
    heat_w_m2: float
    vapour_kg_m2_s: float
    co2_mg_m2_s: float
    inputs: dict[str, float]


def diagnose_residual_input_correlations(
    summary: GreenLightPeriodValidationSummary,
    *,
    records: tuple[CalibrationClimateRecord, ...] | list[CalibrationClimateRecord] = (),
    lags_minutes: tuple[float, ...] = DEFAULT_RESIDUAL_LAGS_MINUTES,
    min_samples: int = 8,
    sufficient_only: bool = True,
) -> GreenLightResidualCorrelationDiagnostic:
    """Rank residual correlations against weather, control and crop inputs."""

    if min_samples < 3:
        raise ValueError("min_samples must be at least three")
    if any(lag < 0.0 for lag in lags_minutes):
        raise ValueError("lags_minutes must be non-negative")

    selected_periods = summary.sufficient_periods if sufficient_only else summary.evaluated_periods
    weather_by_time = {record.time_s: record for record in records}
    rows: list[_ResidualInputRow] = []
    for period in selected_periods:
        samples_by_time = {sample.time_s: sample for sample in period.result.samples}
        for residual in period.result.residual_attribution():
            sample = samples_by_time.get(residual.time_s)
            weather = weather_by_time.get(residual.time_s)
            rows.append(
                _ResidualInputRow(
                    time_s=residual.time_s,
                    heat_w_m2=residual.inferred_heat_correction_w_m2,
                    vapour_kg_m2_s=residual.inferred_vapour_source_kg_m2_s,
                    co2_mg_m2_s=residual.inferred_co2_source_mg_m2_s,
                    inputs=_input_signals(residual, sample=sample, weather=weather),
                )
            )
    rows = sorted(rows, key=lambda row: row.time_s)
    correlations = _diagnose_correlations(rows, lags_minutes=lags_minutes, min_samples=min_samples)
    regimes = _regime_summaries(rows, min_samples=min_samples)
    return GreenLightResidualCorrelationDiagnostic(
        installation=summary.installation,
        period_count=len(summary.evaluated_periods),
        sufficient_period_count=len(summary.sufficient_periods),
        sample_count=len(rows),
        lags_minutes=tuple(lags_minutes),
        correlations=correlations,
        regime_summaries=regimes,
    )


def write_residual_correlation_report(
    diagnostic: GreenLightResidualCorrelationDiagnostic,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    """Write residual correlation diagnostics as JSON and Markdown."""

    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    json_path = destination / "residual_correlations.json"
    report_path = destination / "residual_correlations.md"
    json_path.write_text(json.dumps(diagnostic.as_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_report(diagnostic, report_path)
    return json_path, report_path


def _input_signals(residual, *, sample, weather) -> dict[str, float]:
    signals = {
        "roof_opening": residual.roof_opening,
        "screen_closure": residual.screen_closure,
        "lighting_power_w_m2": residual.lighting_power_w_m2,
        "heating_power_w_m2": residual.heating_power_w_m2,
        "crop_transpiration_kg_m2_s": residual.crop_transpiration_kg_m2_s,
        "crop_co2_exchange_mg_m2_s": residual.crop_co2_exchange_mg_m2_s,
    }
    if sample is not None:
        signals.update(
            {
                "co2_injection_signal": sample.measured_co2_injection_signal,
                "co2_injection_mg_m2_s": sample.co2_injection_mg_m2_s,
                "vapour_condensation_kg_m2_s": sample.vapour_condensation_kg_m2_s,
                "crop_lai": sample.crop_lai,
                "dehumidifier_control": sample.dehumidifier_control,
                "fogging_control": sample.fogging_control,
            }
        )
    if weather is not None:
        weather_fields = {
            "outside_temperature_c": weather.outside_temperature_c,
            "outside_relative_humidity_percent": weather.outside_relative_humidity_percent,
            "global_radiation_w_m2": weather.global_radiation_w_m2,
            "wind_speed_m_s": weather.wind_speed_m_s,
            "rain": weather.rain,
            "vent_lee_percent": weather.vent_lee_percent,
            "vent_wind_percent": weather.vent_wind_percent,
            "pipe_grow_temperature_c": weather.pipe_grow_temperature_c,
            "pipe_low_temperature_c": weather.pipe_low_temperature_c,
            "lighting_percent": weather.lighting_percent,
            "energy_screen_percent": weather.energy_screen_percent,
            "blackout_screen_percent": weather.blackout_screen_percent,
            "raw_co2_injection": weather.co2_injection,
        }
        signals.update({name: float(value) for name, value in weather_fields.items() if value is not None})
    return {name: value for name, value in signals.items() if _is_finite_number(value)}


def _diagnose_correlations(
    rows: list[_ResidualInputRow],
    *,
    lags_minutes: tuple[float, ...],
    min_samples: int,
) -> tuple[ResidualInputCorrelation, ...]:
    if not rows:
        return ()
    input_names = sorted({name for row in rows for name in row.inputs})
    residuals = {
        "heat_correction_w_m2": tuple(row.heat_w_m2 for row in rows),
        "vapour_source_kg_m2_s": tuple(row.vapour_kg_m2_s for row in rows),
        "co2_source_mg_m2_s": tuple(row.co2_mg_m2_s for row in rows),
    }
    correlations: list[ResidualInputCorrelation] = []
    median_step_s = _median_step_s(tuple(row.time_s for row in rows))
    for residual_name, residual_values in residuals.items():
        for input_name in input_names:
            input_values = tuple(row.inputs.get(input_name) for row in rows)
            for lag_minutes in lags_minutes:
                lag_steps = int(round((lag_minutes * 60.0) / median_step_s)) if median_step_s > 0.0 else 0
                paired_residuals, paired_inputs = _lagged_pairs(residual_values, input_values, lag_steps)
                if len(paired_residuals) < min_samples:
                    continue
                correlation = _pearson(paired_residuals, paired_inputs)
                if correlation is None:
                    continue
                correlations.append(
                    ResidualInputCorrelation(
                        residual=residual_name,
                        input_signal=input_name,
                        lag_minutes=lag_minutes,
                        count=len(paired_residuals),
                        correlation=correlation,
                        interpretation=_interpret_correlation(residual_name, input_name, correlation),
                    )
                )
    return tuple(sorted(correlations, key=lambda item: item.abs_correlation, reverse=True))


def _lagged_pairs(
    residual_values: tuple[float, ...],
    input_values: tuple[float | None, ...],
    lag_steps: int,
) -> tuple[tuple[float, ...], tuple[float, ...]]:
    paired_residuals: list[float] = []
    paired_inputs: list[float] = []
    for index, residual in enumerate(residual_values):
        input_index = index - lag_steps
        if input_index < 0:
            continue
        input_value = input_values[input_index]
        if input_value is None or not _is_finite_number(input_value):
            continue
        paired_residuals.append(residual)
        paired_inputs.append(float(input_value))
    return tuple(paired_residuals), tuple(paired_inputs)


def _regime_summaries(rows: list[_ResidualInputRow], *, min_samples: int) -> tuple[ResidualRegimeSummary, ...]:
    regimes = {
        "all": rows,
        "lighting_on": tuple(row for row in rows if row.inputs.get("lighting_power_w_m2", 0.0) > 1.0),
        "lighting_off": tuple(row for row in rows if row.inputs.get("lighting_power_w_m2", 0.0) <= 1.0),
        "heating_on": tuple(row for row in rows if row.inputs.get("heating_power_w_m2", 0.0) > 1.0),
        "heating_off": tuple(row for row in rows if row.inputs.get("heating_power_w_m2", 0.0) <= 1.0),
        "screen_closed": tuple(row for row in rows if row.inputs.get("screen_closure", 0.0) >= 0.5),
        "screen_open": tuple(row for row in rows if row.inputs.get("screen_closure", 0.0) < 0.5),
        "roof_open": tuple(row for row in rows if row.inputs.get("roof_opening", 0.0) > 0.05),
        "roof_closed": tuple(row for row in rows if row.inputs.get("roof_opening", 0.0) <= 0.05),
        "co2_dosing_on": tuple(row for row in rows if row.inputs.get("co2_injection_signal", 0.0) > 0.5),
        "co2_dosing_off": tuple(row for row in rows if row.inputs.get("co2_injection_signal", 0.0) <= 0.5),
    }
    summaries: list[ResidualRegimeSummary] = []
    for name, group in regimes.items():
        if len(group) < min_samples:
            continue
        heat = tuple(row.heat_w_m2 for row in group)
        vapour = tuple(row.vapour_kg_m2_s for row in group)
        co2 = tuple(row.co2_mg_m2_s for row in group)
        summaries.append(
            ResidualRegimeSummary(
                regime=name,
                sample_count=len(group),
                heat_mean_w_m2=mean(heat),
                heat_rms_w_m2=_rms(heat),
                vapour_mean_kg_m2_s=mean(vapour),
                vapour_rms_kg_m2_s=_rms(vapour),
                co2_mean_mg_m2_s=mean(co2),
                co2_rms_mg_m2_s=_rms(co2),
            )
        )
    return tuple(summaries)


def _pearson(left: tuple[float, ...], right: tuple[float, ...]) -> float | None:
    if len(left) != len(right) or len(left) < 3:
        return None
    left_mean = mean(left)
    right_mean = mean(right)
    left_centered = tuple(value - left_mean for value in left)
    right_centered = tuple(value - right_mean for value in right)
    left_var = sum(value * value for value in left_centered)
    right_var = sum(value * value for value in right_centered)
    if left_var <= 0.0 or right_var <= 0.0:
        return None
    return sum(a * b for a, b in zip(left_centered, right_centered, strict=True)) / sqrt(left_var * right_var)


def _median_step_s(times: tuple[float, ...]) -> float:
    diffs = sorted(b - a for a, b in zip(times[:-1], times[1:], strict=True) if b > a)
    if not diffs:
        return 0.0
    mid = len(diffs) // 2
    if len(diffs) % 2:
        return diffs[mid]
    return 0.5 * (diffs[mid - 1] + diffs[mid])


def _rms(values: tuple[float, ...]) -> float:
    if not values:
        return 0.0
    return sqrt(mean(tuple(value * value for value in values)))


def _is_finite_number(value) -> bool:
    return isinstance(value, (int, float)) and value == value and value not in (float("inf"), float("-inf"))


def _interpret_correlation(residual_name: str, input_name: str, correlation: float) -> str:
    direction = "positive" if correlation >= 0.0 else "negative"
    if residual_name == "heat_correction_w_m2" and "lighting" in input_name:
        mechanism = "lamp heat partition, radiation split or LED fixture cooling"
    elif residual_name == "heat_correction_w_m2" and ("heating" in input_name or "pipe" in input_name):
        mechanism = "pipe heat transfer, water-side dynamics or pipe thermal mass"
    elif residual_name == "heat_correction_w_m2" and "screen" in input_name:
        mechanism = "screen insulation, leakage or cover boundary state"
    elif residual_name == "vapour_source_kg_m2_s" and ("screen" in input_name or "humidity" in input_name):
        mechanism = "condensation, screen/floor moisture storage or hidden humidity control"
    elif residual_name == "vapour_source_kg_m2_s" and ("crop" in input_name or "radiation" in input_name):
        mechanism = "crop transpiration, LAI or stomatal conductance"
    elif residual_name == "co2_source_mg_m2_s" and ("co2" in input_name or "injection" in input_name):
        mechanism = "CO2 duty cycle, source capacity, pulse memory or local sensor mixing"
    elif residual_name == "co2_source_mg_m2_s" and ("roof" in input_name or "vent" in input_name or "wind" in input_name):
        mechanism = "ventilation exchange, leakage or outside CO2 assumption"
    else:
        mechanism = "structured input-dependent residual; inspect before widening calibration bounds"
    return f"{direction} correlation with {input_name}; candidate mechanism: {mechanism}"


def _write_report(diagnostic: GreenLightResidualCorrelationDiagnostic, path: Path) -> None:
    lines = [
        "# Residual-Input Correlation Diagnostics",
        "",
        f"- Installation: `{diagnostic.installation}`",
        f"- Periods: {diagnostic.period_count}",
        f"- Sufficient periods: {diagnostic.sufficient_period_count}",
        f"- Residual samples: {diagnostic.sample_count}",
        f"- Lags minutes: {', '.join(f'{lag:g}' for lag in diagnostic.lags_minutes)}",
        "",
        "## Strongest Correlations",
        "",
        "| Residual | Input | Lag min | Count | r | Interpretation |",
        "| --- | --- | ---: | ---: | ---: | --- |",
    ]
    for item in diagnostic.strongest_correlations(limit=16):
        lines.append(
            f"| `{item.residual}` | `{item.input_signal}` | {item.lag_minutes:g} | "
            f"{item.count} | {item.correlation:.3f} | {item.interpretation} |"
        )
    lines.extend(
        [
            "",
            "## Regime Residual Summary",
            "",
            "| Regime | Samples | Heat mean | Heat RMS | Vapour mean | Vapour RMS | CO2 mean | CO2 RMS |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for regime in diagnostic.regime_summaries:
        lines.append(
            f"| `{regime.regime}` | {regime.sample_count} | "
            f"{regime.heat_mean_w_m2:.4g} | {regime.heat_rms_w_m2:.4g} | "
            f"{regime.vapour_mean_kg_m2_s:.4g} | {regime.vapour_rms_kg_m2_s:.4g} | "
            f"{regime.co2_mean_mg_m2_s:.4g} | {regime.co2_rms_mg_m2_s:.4g} |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


__all__ = [
    "DEFAULT_RESIDUAL_LAGS_MINUTES",
    "GreenLightResidualCorrelationDiagnostic",
    "ResidualInputCorrelation",
    "ResidualRegimeSummary",
    "diagnose_residual_input_correlations",
    "write_residual_correlation_report",
]
