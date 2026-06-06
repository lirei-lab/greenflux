"""Macro statistics for greenhouse resource use."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import median
from typing import TYPE_CHECKING

from greenflux.io.calibration_data import AGCResourceRecord

if TYPE_CHECKING:
    from greenflux.systems.greenhouse_unit import GreenhouseUnitFluxes


SECONDS_PER_HOUR = 3600.0
MG_PER_KG = 1.0e6


@dataclass(frozen=True)
class ResourceMacroStatistics:
    """Aggregated heat, electricity, CO2 and water use over a project window."""

    record_count: int
    duration_days: float
    heat_kwh_m2: float
    electricity_high_kwh_m2: float
    electricity_low_kwh_m2: float
    electricity_total_kwh_m2: float
    co2_kg_m2: float
    irrigation_l_m2: float
    drain_l_m2: float
    drain_fraction: float
    heat_daily_kwh_m2: float
    electricity_daily_kwh_m2: float
    co2_daily_kg_m2: float
    irrigation_daily_l_m2: float
    drain_daily_l_m2: float
    fresh_yield_kg_m2: float | None = None
    water_use_efficiency_kg_fresh_per_l: float | None = None
    co2_use_efficiency_kg_fresh_per_kg_co2: float | None = None
    energy_use_efficiency_kg_fresh_per_kwh: float | None = None


@dataclass(frozen=True)
class ResourceFluxSample:
    """Resource rates over one simulation interval."""

    time_s: float
    dt_s: float
    heat_power_w_m2: float = 0.0
    electric_power_w_m2: float = 0.0
    co2_flow_mg_m2_s: float = 0.0
    irrigation_kg_m2_s: float = 0.0
    drain_kg_m2_s: float = 0.0

    def __post_init__(self) -> None:
        if self.time_s < 0.0:
            raise ValueError("time_s must be non-negative")
        if self.dt_s <= 0.0:
            raise ValueError("dt_s must be positive")


@dataclass(frozen=True)
class ResourceMacroThresholds:
    """Plausibility gates for measured or simulated resource windows."""

    min_records: int = 7
    min_duration_days: float = 7.0
    max_heat_daily_kwh_m2: float = 30.0
    max_electricity_daily_kwh_m2: float = 20.0
    max_co2_daily_kg_m2: float = 1.0
    max_irrigation_daily_l_m2: float = 30.0
    max_drain_fraction: float = 0.8
    max_energy_use_per_kg_fresh_kwh_kg: float = 250.0
    max_co2_use_per_kg_fresh_kg_kg: float = 10.0
    max_water_use_per_kg_fresh_l_kg: float = 500.0


@dataclass(frozen=True)
class ResourceComparisonThresholds:
    """Relative-bias gates for measured-vs-simulated resource totals."""

    max_heat_bias_fraction: float = 0.25
    max_electricity_bias_fraction: float = 0.25
    max_co2_bias_fraction: float = 0.35
    max_irrigation_bias_fraction: float = 0.35
    max_drain_bias_fraction: float = 0.5
    max_drain_fraction_bias: float = 0.2
    min_reference_heat_kwh_m2: float = 1.0
    min_reference_electricity_kwh_m2: float = 1.0
    min_reference_co2_kg_m2: float = 0.01
    min_reference_water_l_m2: float = 1.0


@dataclass(frozen=True)
class ResourceMacroCheck:
    name: str
    value: float
    threshold: float
    unit: str
    comparator: str
    passed: bool

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class ResourceMacroAssessment:
    accepted: bool
    checks: tuple[ResourceMacroCheck, ...]

    @property
    def failed_checks(self) -> tuple[ResourceMacroCheck, ...]:
        return tuple(check for check in self.checks if not check.passed)

    def as_dict(self) -> dict[str, object]:
        return {
            "accepted": self.accepted,
            "checks": [check.as_dict() for check in self.checks],
            "failed_checks": [check.as_dict() for check in self.failed_checks],
        }


@dataclass(frozen=True)
class ResourceComparisonAssessment:
    accepted: bool
    checks: tuple[ResourceMacroCheck, ...]
    measured: ResourceMacroStatistics
    simulated: ResourceMacroStatistics

    @property
    def failed_checks(self) -> tuple[ResourceMacroCheck, ...]:
        return tuple(check for check in self.checks if not check.passed)

    def as_dict(self) -> dict[str, object]:
        return {
            "accepted": self.accepted,
            "measured": asdict(self.measured),
            "simulated": asdict(self.simulated),
            "checks": [check.as_dict() for check in self.checks],
            "failed_checks": [check.as_dict() for check in self.failed_checks],
        }


def summarize_agc_resources(
    records: tuple[AGCResourceRecord, ...],
    *,
    fresh_yield_kg_m2: float | None = None,
) -> ResourceMacroStatistics:
    """Summarize AGC resource records over their represented time span."""

    if not records:
        return ResourceMacroStatistics(
            record_count=0,
            duration_days=0.0,
            heat_kwh_m2=0.0,
            electricity_high_kwh_m2=0.0,
            electricity_low_kwh_m2=0.0,
            electricity_total_kwh_m2=0.0,
            co2_kg_m2=0.0,
            irrigation_l_m2=0.0,
            drain_l_m2=0.0,
            drain_fraction=0.0,
            heat_daily_kwh_m2=0.0,
            electricity_daily_kwh_m2=0.0,
            co2_daily_kg_m2=0.0,
            irrigation_daily_l_m2=0.0,
            drain_daily_l_m2=0.0,
            fresh_yield_kg_m2=fresh_yield_kg_m2,
        )

    duration_days = _represented_duration_days(records)
    heat = _sum_optional(record.heat_kwh_m2 for record in records)
    electricity_high = _sum_optional(record.electricity_high_kwh_m2 for record in records)
    electricity_low = _sum_optional(record.electricity_low_kwh_m2 for record in records)
    electricity_total = electricity_high + electricity_low
    co2 = _sum_optional(record.co2_kg_m2 for record in records)
    irrigation = _sum_optional(record.irrigation_l_m2 for record in records)
    drain = _sum_optional(record.drain_l_m2 for record in records)
    drain_fraction = drain / irrigation if irrigation > 0.0 else 0.0
    energy_total = heat + electricity_total
    return ResourceMacroStatistics(
        record_count=len(records),
        duration_days=duration_days,
        heat_kwh_m2=heat,
        electricity_high_kwh_m2=electricity_high,
        electricity_low_kwh_m2=electricity_low,
        electricity_total_kwh_m2=electricity_total,
        co2_kg_m2=co2,
        irrigation_l_m2=irrigation,
        drain_l_m2=drain,
        drain_fraction=drain_fraction,
        heat_daily_kwh_m2=heat / duration_days if duration_days > 0.0 else 0.0,
        electricity_daily_kwh_m2=electricity_total / duration_days if duration_days > 0.0 else 0.0,
        co2_daily_kg_m2=co2 / duration_days if duration_days > 0.0 else 0.0,
        irrigation_daily_l_m2=irrigation / duration_days if duration_days > 0.0 else 0.0,
        drain_daily_l_m2=drain / duration_days if duration_days > 0.0 else 0.0,
        fresh_yield_kg_m2=fresh_yield_kg_m2,
        water_use_efficiency_kg_fresh_per_l=_ratio(fresh_yield_kg_m2, irrigation),
        co2_use_efficiency_kg_fresh_per_kg_co2=_ratio(fresh_yield_kg_m2, co2),
        energy_use_efficiency_kg_fresh_per_kwh=_ratio(fresh_yield_kg_m2, energy_total),
    )


def summarize_resource_fluxes(
    samples: tuple[ResourceFluxSample, ...],
    *,
    fresh_yield_kg_m2: float | None = None,
) -> ResourceMacroStatistics:
    """Convert simulated resource-rate samples into macro resource statistics."""

    if not samples:
        return summarize_agc_resources((), fresh_yield_kg_m2=fresh_yield_kg_m2)
    duration_days = sum(sample.dt_s for sample in samples) / 86400.0
    heat = sum(max(0.0, sample.heat_power_w_m2) * sample.dt_s for sample in samples) / SECONDS_PER_HOUR / 1000.0
    electricity = sum(max(0.0, sample.electric_power_w_m2) * sample.dt_s for sample in samples) / SECONDS_PER_HOUR / 1000.0
    co2 = sum(max(0.0, sample.co2_flow_mg_m2_s) * sample.dt_s for sample in samples) / MG_PER_KG
    irrigation = sum(max(0.0, sample.irrigation_kg_m2_s) * sample.dt_s for sample in samples)
    drain = sum(max(0.0, sample.drain_kg_m2_s) * sample.dt_s for sample in samples)
    drain_fraction = drain / irrigation if irrigation > 0.0 else 0.0
    energy_total = heat + electricity
    return ResourceMacroStatistics(
        record_count=len(samples),
        duration_days=duration_days,
        heat_kwh_m2=heat,
        electricity_high_kwh_m2=electricity,
        electricity_low_kwh_m2=0.0,
        electricity_total_kwh_m2=electricity,
        co2_kg_m2=co2,
        irrigation_l_m2=irrigation,
        drain_l_m2=drain,
        drain_fraction=drain_fraction,
        heat_daily_kwh_m2=heat / duration_days if duration_days > 0.0 else 0.0,
        electricity_daily_kwh_m2=electricity / duration_days if duration_days > 0.0 else 0.0,
        co2_daily_kg_m2=co2 / duration_days if duration_days > 0.0 else 0.0,
        irrigation_daily_l_m2=irrigation / duration_days if duration_days > 0.0 else 0.0,
        drain_daily_l_m2=drain / duration_days if duration_days > 0.0 else 0.0,
        fresh_yield_kg_m2=fresh_yield_kg_m2,
        water_use_efficiency_kg_fresh_per_l=_ratio(fresh_yield_kg_m2, irrigation),
        co2_use_efficiency_kg_fresh_per_kg_co2=_ratio(fresh_yield_kg_m2, co2),
        energy_use_efficiency_kg_fresh_per_kwh=_ratio(fresh_yield_kg_m2, energy_total),
    )


def greenhouse_unit_resource_flux_sample(
    *,
    time_s: float,
    dt_s: float,
    fluxes: "GreenhouseUnitFluxes",
    irrigation_kg_m2_s: float = 0.0,
    drain_kg_m2_s: float = 0.0,
) -> ResourceFluxSample:
    """Map `GreenhouseUnitFluxes` to a resource-rate sample."""

    return ResourceFluxSample(
        time_s=time_s,
        dt_s=dt_s,
        heat_power_w_m2=fluxes.heating_w_m2,
        electric_power_w_m2=(
            fluxes.lighting_electric_power_w_m2
            + fluxes.dehumidifier_electric_power_w_m2
            + fluxes.fogging_electric_power_w_m2
        ),
        co2_flow_mg_m2_s=fluxes.co2_injection_mg_m2_s,
        irrigation_kg_m2_s=irrigation_kg_m2_s,
        drain_kg_m2_s=drain_kg_m2_s,
    )


def assess_resource_macro_statistics(
    statistics: ResourceMacroStatistics,
    *,
    thresholds: ResourceMacroThresholds | None = None,
) -> ResourceMacroAssessment:
    """Assess whether resource macro-statistics are complete and plausible."""

    thresholds = thresholds or ResourceMacroThresholds()
    checks = [
        _check("record_count", statistics.record_count, thresholds.min_records, "records", ">="),
        _check("duration_days", statistics.duration_days, thresholds.min_duration_days, "d", ">="),
        _check("heat_daily_kwh_m2", statistics.heat_daily_kwh_m2, thresholds.max_heat_daily_kwh_m2, "kWh m-2 d-1", "<="),
        _check(
            "electricity_daily_kwh_m2",
            statistics.electricity_daily_kwh_m2,
            thresholds.max_electricity_daily_kwh_m2,
            "kWh m-2 d-1",
            "<=",
        ),
        _check("co2_daily_kg_m2", statistics.co2_daily_kg_m2, thresholds.max_co2_daily_kg_m2, "kg m-2 d-1", "<="),
        _check(
            "irrigation_daily_l_m2",
            statistics.irrigation_daily_l_m2,
            thresholds.max_irrigation_daily_l_m2,
            "L m-2 d-1",
            "<=",
        ),
        _check("drain_fraction", statistics.drain_fraction, thresholds.max_drain_fraction, "fraction", "<="),
    ]
    if statistics.fresh_yield_kg_m2 is not None and statistics.fresh_yield_kg_m2 > 0.0:
        checks.extend(
            (
                _check(
                    "energy_use_per_kg_fresh",
                    _inverse_efficiency(statistics.energy_use_efficiency_kg_fresh_per_kwh),
                    thresholds.max_energy_use_per_kg_fresh_kwh_kg,
                    "kWh kg-1",
                    "<=",
                ),
                _check(
                    "co2_use_per_kg_fresh",
                    _inverse_efficiency(statistics.co2_use_efficiency_kg_fresh_per_kg_co2),
                    thresholds.max_co2_use_per_kg_fresh_kg_kg,
                    "kg kg-1",
                    "<=",
                ),
                _check(
                    "water_use_per_kg_fresh",
                    _inverse_efficiency(statistics.water_use_efficiency_kg_fresh_per_l),
                    thresholds.max_water_use_per_kg_fresh_l_kg,
                    "L kg-1",
                    "<=",
                ),
            )
        )
    return ResourceMacroAssessment(accepted=all(check.passed for check in checks), checks=tuple(checks))


def compare_resource_macro_statistics(
    measured: ResourceMacroStatistics,
    simulated: ResourceMacroStatistics,
    *,
    thresholds: ResourceComparisonThresholds | None = None,
) -> ResourceComparisonAssessment:
    """Compare measured and simulated accumulated resources with relative-bias checks."""

    thresholds = thresholds or ResourceComparisonThresholds()
    checks = [
        _relative_bias_check(
            "heat_bias_fraction",
            measured.heat_kwh_m2,
            simulated.heat_kwh_m2,
            thresholds.max_heat_bias_fraction,
            thresholds.min_reference_heat_kwh_m2,
        ),
        _relative_bias_check(
            "electricity_bias_fraction",
            measured.electricity_total_kwh_m2,
            simulated.electricity_total_kwh_m2,
            thresholds.max_electricity_bias_fraction,
            thresholds.min_reference_electricity_kwh_m2,
        ),
        _relative_bias_check(
            "co2_bias_fraction",
            measured.co2_kg_m2,
            simulated.co2_kg_m2,
            thresholds.max_co2_bias_fraction,
            thresholds.min_reference_co2_kg_m2,
        ),
        _relative_bias_check(
            "irrigation_bias_fraction",
            measured.irrigation_l_m2,
            simulated.irrigation_l_m2,
            thresholds.max_irrigation_bias_fraction,
            thresholds.min_reference_water_l_m2,
        ),
        _relative_bias_check(
            "drain_bias_fraction",
            measured.drain_l_m2,
            simulated.drain_l_m2,
            thresholds.max_drain_bias_fraction,
            thresholds.min_reference_water_l_m2,
        ),
        _check(
            "drain_fraction_abs_bias",
            abs(simulated.drain_fraction - measured.drain_fraction),
            thresholds.max_drain_fraction_bias,
            "fraction",
            "<=",
        ),
    ]
    return ResourceComparisonAssessment(
        accepted=all(check.passed for check in checks),
        checks=tuple(checks),
        measured=measured,
        simulated=simulated,
    )


def write_resource_statistics_outputs(
    statistics: ResourceMacroStatistics,
    assessment: ResourceMacroAssessment,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    """Write resource statistics as machine-readable JSON and a short report."""

    path = Path(output_dir)
    path.mkdir(parents=True, exist_ok=True)
    json_path = path / "resource_statistics.json"
    report_path = path / "resource_statistics.md"
    payload = {"statistics": asdict(statistics), "assessment": assessment.as_dict()}
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    report_path.write_text(_resource_report(statistics, assessment), encoding="utf-8")
    return json_path, report_path


def write_resource_comparison_outputs(
    assessment: ResourceComparisonAssessment,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    """Write measured-vs-simulated resource comparison outputs."""

    path = Path(output_dir)
    path.mkdir(parents=True, exist_ok=True)
    json_path = path / "resource_comparison.json"
    report_path = path / "resource_comparison.md"
    json_path.write_text(json.dumps(assessment.as_dict(), indent=2, sort_keys=True), encoding="utf-8")
    report_path.write_text(_resource_comparison_report(assessment), encoding="utf-8")
    return json_path, report_path


def _represented_duration_days(records: tuple[AGCResourceRecord, ...]) -> float:
    if len(records) == 1:
        return 1.0
    sorted_records = tuple(sorted(records, key=lambda record: record.time_s))
    deltas = [
        (right.timestamp - left.timestamp).total_seconds() / 86400.0
        for left, right in zip(sorted_records, sorted_records[1:])
        if right.timestamp > left.timestamp
    ]
    represented_step = median(deltas) if deltas else 1.0
    span_days = (sorted_records[-1].timestamp - sorted_records[0].timestamp).total_seconds() / 86400.0
    return max(represented_step, span_days + represented_step)


def _sum_optional(values) -> float:
    return sum(max(0.0, value) for value in values if value is not None)


def _ratio(numerator: float | None, denominator: float) -> float | None:
    if numerator is None or denominator <= 0.0:
        return None
    return numerator / denominator


def _inverse_efficiency(value: float | None) -> float:
    if value is None or value <= 0.0:
        return 1.0e12
    return 1.0 / value


def _check(name: str, value: float, threshold: float, unit: str, comparator: str) -> ResourceMacroCheck:
    passed = value <= threshold if comparator == "<=" else value >= threshold
    return ResourceMacroCheck(name=name, value=value, threshold=threshold, unit=unit, comparator=comparator, passed=passed)


def _relative_bias_check(
    name: str,
    measured: float,
    simulated: float,
    threshold: float,
    floor: float,
) -> ResourceMacroCheck:
    reference = max(abs(measured), floor)
    bias = abs(simulated - measured) / reference
    return _check(name, bias, threshold, "fraction", "<=")


def _resource_report(statistics: ResourceMacroStatistics, assessment: ResourceMacroAssessment) -> str:
    lines = [
        "# Resource Macro Statistics",
        "",
        f"- Accepted: `{assessment.accepted}`",
        f"- Records: `{statistics.record_count}` over `{statistics.duration_days:.2f}` d",
        f"- Heat: `{statistics.heat_kwh_m2:.3f}` kWh m-2 (`{statistics.heat_daily_kwh_m2:.3f}` kWh m-2 d-1)",
        "- Electricity: "
        f"`{statistics.electricity_total_kwh_m2:.3f}` kWh m-2 "
        f"(`{statistics.electricity_daily_kwh_m2:.3f}` kWh m-2 d-1)",
        f"- CO2: `{statistics.co2_kg_m2:.3f}` kg m-2 (`{statistics.co2_daily_kg_m2:.3f}` kg m-2 d-1)",
        f"- Irrigation: `{statistics.irrigation_l_m2:.3f}` L m-2 (`{statistics.irrigation_daily_l_m2:.3f}` L m-2 d-1)",
        f"- Drain: `{statistics.drain_l_m2:.3f}` L m-2; fraction `{statistics.drain_fraction:.3f}`",
    ]
    if statistics.fresh_yield_kg_m2 is not None:
        lines.append(f"- Fresh yield used for efficiencies: `{statistics.fresh_yield_kg_m2:.3f}` kg m-2")
    lines.extend(["", "## Checks", ""])
    for check in assessment.checks:
        status = "PASS" if check.passed else "FAIL"
        lines.append(f"- `{status}` `{check.name}`: `{check.value:.5g}` {check.comparator} `{check.threshold:.5g}` {check.unit}")
    return "\n".join(lines) + "\n"


def _resource_comparison_report(assessment: ResourceComparisonAssessment) -> str:
    measured = assessment.measured
    simulated = assessment.simulated
    lines = [
        "# Resource Comparison",
        "",
        f"- Accepted: `{assessment.accepted}`",
        f"- Measured horizon: `{measured.duration_days:.2f}` d",
        f"- Simulated horizon: `{simulated.duration_days:.2f}` d",
        "",
        "| Resource | Measured | Simulated |",
        "| --- | ---: | ---: |",
        f"| Heat kWh m-2 | {measured.heat_kwh_m2:.4g} | {simulated.heat_kwh_m2:.4g} |",
        f"| Electricity kWh m-2 | {measured.electricity_total_kwh_m2:.4g} | {simulated.electricity_total_kwh_m2:.4g} |",
        f"| CO2 kg m-2 | {measured.co2_kg_m2:.4g} | {simulated.co2_kg_m2:.4g} |",
        f"| Irrigation L m-2 | {measured.irrigation_l_m2:.4g} | {simulated.irrigation_l_m2:.4g} |",
        f"| Drain L m-2 | {measured.drain_l_m2:.4g} | {simulated.drain_l_m2:.4g} |",
        f"| Drain fraction | {measured.drain_fraction:.4g} | {simulated.drain_fraction:.4g} |",
        "",
        "## Checks",
        "",
    ]
    for check in assessment.checks:
        status = "PASS" if check.passed else "FAIL"
        lines.append(f"- `{status}` `{check.name}`: `{check.value:.5g}` {check.comparator} `{check.threshold:.5g}` {check.unit}")
    return "\n".join(lines) + "\n"


__all__ = [
    "ResourceComparisonAssessment",
    "ResourceComparisonThresholds",
    "ResourceFluxSample",
    "ResourceMacroAssessment",
    "ResourceMacroCheck",
    "ResourceMacroStatistics",
    "ResourceMacroThresholds",
    "assess_resource_macro_statistics",
    "compare_resource_macro_statistics",
    "greenhouse_unit_resource_flux_sample",
    "summarize_agc_resources",
    "summarize_resource_fluxes",
    "write_resource_comparison_outputs",
    "write_resource_statistics_outputs",
]
