"""Hierarchical calibration assessment for greenhouse and crop models."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from statistics import mean

from greenflux.analysis.crop_statistics import CropMacroAssessment, CropMacroStatistics, CropPhaseStatistics
from greenflux.analysis.reliability import GreenLightReliabilityAssessment
from greenflux.analysis.resource_statistics import (
    ResourceComparisonAssessment,
    ResourceMacroAssessment,
    ResourceMacroStatistics,
)


@dataclass(frozen=True)
class HierarchicalCalibrationCheck:
    """One scalar check inside a calibration layer."""

    name: str
    value: float
    limit: float
    passed: bool
    unit: str = ""
    comparator: str = "<="

    @property
    def normalized_penalty(self) -> float:
        if self.passed:
            return 0.0
        if self.comparator == "<=":
            return max(0.0, self.value / max(abs(self.limit), 1e-12) - 1.0)
        if self.comparator == ">=":
            return max(0.0, (self.limit - self.value) / max(abs(self.limit), 1e-12))
        return 1.0

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "value": self.value,
            "limit": self.limit,
            "unit": self.unit,
            "comparator": self.comparator,
            "passed": self.passed,
            "normalized_penalty": self.normalized_penalty,
        }


@dataclass(frozen=True)
class HierarchicalCalibrationLayer:
    """A calibration/validation layer with a declared physical role."""

    name: str
    role: str
    horizon_days: float
    checks: tuple[HierarchicalCalibrationCheck, ...]
    weight: float = 1.0
    blocking: bool = True
    description: str = ""

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("layer.name must not be empty")
        if not self.role:
            raise ValueError("layer.role must not be empty")
        if self.horizon_days <= 0.0:
            raise ValueError("layer.horizon_days must be positive")
        if self.weight < 0.0:
            raise ValueError("layer.weight must be non-negative")
        if not self.checks:
            raise ValueError("layer.checks must not be empty")

    @property
    def accepted(self) -> bool:
        return all(check.passed for check in self.checks)

    @property
    def failed_checks(self) -> tuple[HierarchicalCalibrationCheck, ...]:
        return tuple(check for check in self.checks if not check.passed)

    @property
    def score(self) -> float:
        return mean(check.normalized_penalty for check in self.checks)

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "role": self.role,
            "horizon_days": self.horizon_days,
            "weight": self.weight,
            "blocking": self.blocking,
            "description": self.description,
            "accepted": self.accepted,
            "score": self.score,
            "checks": [check.as_dict() for check in self.checks],
            "failed_checks": [check.as_dict() for check in self.failed_checks],
        }


@dataclass(frozen=True)
class HierarchicalCalibrationAssessment:
    """Overall decision for layered model calibration."""

    model_id: str
    layers: tuple[HierarchicalCalibrationLayer, ...]
    strategy: str = "short climate -> resource windows -> full crop cycle -> phase holdout"

    def __post_init__(self) -> None:
        if not self.model_id:
            raise ValueError("model_id must not be empty")
        if not self.layers:
            raise ValueError("assessment.layers must not be empty")

    @property
    def accepted(self) -> bool:
        return all(layer.accepted for layer in self.layers if layer.blocking)

    @property
    def decision(self) -> str:
        return "accepted_for_declared_hierarchy" if self.accepted else "not_accepted_for_declared_hierarchy"

    @property
    def score(self) -> float:
        total_weight = sum(layer.weight for layer in self.layers)
        if total_weight <= 0.0:
            return 0.0
        return sum(layer.weight * layer.score for layer in self.layers) / total_weight

    @property
    def failed_layers(self) -> tuple[HierarchicalCalibrationLayer, ...]:
        return tuple(layer for layer in self.layers if layer.blocking and not layer.accepted)

    def as_dict(self) -> dict[str, object]:
        return {
            "model_id": self.model_id,
            "strategy": self.strategy,
            "accepted": self.accepted,
            "decision": self.decision,
            "score": self.score,
            "layers": [layer.as_dict() for layer in self.layers],
            "failed_layers": [layer.name for layer in self.failed_layers],
        }


def climate_replay_layer(
    assessment: GreenLightReliabilityAssessment,
    *,
    name: str = "climate_short_replay",
    weight: float = 1.0,
    blocking: bool = True,
) -> HierarchicalCalibrationLayer:
    """Wrap a short-window GreenLight reliability gate as a hierarchy layer."""

    return HierarchicalCalibrationLayer(
        name=name,
        role="short-window climate and balance dynamics",
        horizon_days=assessment.horizon_days,
        weight=weight,
        blocking=blocking,
        description=assessment.scope,
        checks=tuple(
            HierarchicalCalibrationCheck(
                name=check.name,
                value=check.value,
                limit=check.limit,
                unit=check.unit,
                comparator=check.comparator,
                passed=check.passed,
            )
            for check in assessment.checks
        ),
    )


def crop_cycle_layer(
    assessment: CropMacroAssessment,
    statistics: CropMacroStatistics,
    *,
    name: str = "crop_cycle_macro",
    weight: float = 1.0,
    blocking: bool = True,
) -> HierarchicalCalibrationLayer:
    """Wrap crop macro checks as a full-cycle crop calibration layer."""

    return HierarchicalCalibrationLayer(
        name=name,
        role="full-cycle crop biomass, yield and driver statistics",
        horizon_days=statistics.duration_days,
        weight=weight,
        blocking=blocking,
        description="Crop macro-statistics gate for data-generation readiness.",
        checks=tuple(
            HierarchicalCalibrationCheck(
                name=check.name,
                value=check.value,
                limit=check.threshold,
                unit=check.unit,
                comparator=">=" if check.name in {"sample_count", "duration_days", "net_photosynthesis_kg_m2", "mean_water_stress"} else "<=",
                passed=check.passed,
            )
            for check in assessment.checks
        ),
    )


def resource_window_layer(
    *,
    checks: tuple[HierarchicalCalibrationCheck, ...],
    horizon_days: float,
    name: str = "resource_multi_day",
    weight: float = 0.75,
    blocking: bool = True,
) -> HierarchicalCalibrationLayer:
    """Create a multi-day resource layer for energy, CO2, water or actuator use."""

    return HierarchicalCalibrationLayer(
        name=name,
        role="multi-day resource and actuation consistency",
        horizon_days=horizon_days,
        weight=weight,
        blocking=blocking,
        description="Resource layer for accumulated energy, CO2, irrigation, drainage and actuator duty checks.",
        checks=checks,
    )


def resource_macro_layer(
    assessment: ResourceMacroAssessment,
    statistics: ResourceMacroStatistics,
    *,
    name: str = "resource_macro",
    weight: float = 0.75,
    blocking: bool = True,
) -> HierarchicalCalibrationLayer:
    """Wrap resource macro checks as a greenhouse resource-consistency layer."""

    return HierarchicalCalibrationLayer(
        name=name,
        role="multi-day resource and actuation consistency",
        horizon_days=statistics.duration_days,
        weight=weight,
        blocking=blocking,
        description="Measured resource macro-statistics for heat, electricity, CO2, irrigation and drainage.",
        checks=tuple(
            HierarchicalCalibrationCheck(
                name=check.name,
                value=check.value,
                limit=check.threshold,
                unit=check.unit,
                comparator=check.comparator,
                passed=check.passed,
            )
            for check in assessment.checks
        ),
    )


def resource_fit_layer(
    assessment: ResourceComparisonAssessment,
    *,
    name: str = "resource_fit",
    weight: float = 0.75,
    blocking: bool = True,
) -> HierarchicalCalibrationLayer:
    """Wrap measured-vs-simulated resource bias checks as a hierarchy layer."""

    horizon_days = min(assessment.measured.duration_days, assessment.simulated.duration_days)
    return HierarchicalCalibrationLayer(
        name=name,
        role="measured-vs-simulated resource fit",
        horizon_days=max(horizon_days, 1.0e-9),
        weight=weight,
        blocking=blocking,
        description="Bias checks for accumulated heat, electricity, CO2, irrigation and drainage.",
        checks=tuple(
            HierarchicalCalibrationCheck(
                name=check.name,
                value=check.value,
                limit=check.threshold,
                unit=check.unit,
                comparator=check.comparator,
                passed=check.passed,
            )
            for check in assessment.checks
        ),
    )


def crop_phase_holdout_layer(
    phases: tuple[CropPhaseStatistics, ...],
    *,
    min_phase_duration_days: float = 1.0,
    min_phase_net_photosynthesis_kg_m2: float = 0.0,
    min_phase_mean_water_stress: float = 0.4,
    name: str = "crop_phase_holdout",
    weight: float = 0.75,
    blocking: bool = True,
) -> HierarchicalCalibrationLayer:
    """Create a layer that checks macro plausibility by crop-cycle phase."""

    if not phases:
        raise ValueError("at least one crop phase statistic is required")
    checks: list[HierarchicalCalibrationCheck] = []
    for phase in phases:
        checks.extend(
            (
                HierarchicalCalibrationCheck(
                    name=f"{phase.name}.duration_days",
                    value=phase.duration_days,
                    limit=min_phase_duration_days,
                    comparator=">=",
                    passed=phase.duration_days >= min_phase_duration_days,
                    unit="d",
                ),
                HierarchicalCalibrationCheck(
                    name=f"{phase.name}.net_photosynthesis_kg_m2",
                    value=phase.net_photosynthesis_kg_m2,
                    limit=min_phase_net_photosynthesis_kg_m2,
                    comparator=">=",
                    passed=phase.net_photosynthesis_kg_m2 > min_phase_net_photosynthesis_kg_m2,
                    unit="kg m-2",
                ),
                HierarchicalCalibrationCheck(
                    name=f"{phase.name}.mean_water_stress",
                    value=phase.mean_water_stress,
                    limit=min_phase_mean_water_stress,
                    comparator=">=",
                    passed=phase.mean_water_stress >= min_phase_mean_water_stress,
                    unit="fraction",
                ),
            )
        )
    return HierarchicalCalibrationLayer(
        name=name,
        role="crop phase holdout and biological regime coverage",
        horizon_days=sum(phase.duration_days for phase in phases),
        weight=weight,
        blocking=blocking,
        description="Phase-level guardrail for crop-cycle data generation and calibration promotion.",
        checks=tuple(checks),
    )


def write_hierarchical_calibration_outputs(
    assessment: HierarchicalCalibrationAssessment,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    json_path = destination / "hierarchical_calibration_assessment.json"
    report_path = destination / "hierarchical_calibration_report.md"
    json_path.write_text(json.dumps(assessment.as_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    report_path.write_text(_assessment_report(assessment), encoding="utf-8")
    return json_path, report_path


def _assessment_report(assessment: HierarchicalCalibrationAssessment) -> str:
    lines = [
        "# Hierarchical Calibration Assessment",
        "",
        f"- Model: `{assessment.model_id}`",
        f"- Strategy: {assessment.strategy}",
        f"- Decision: `{assessment.decision}`",
        f"- Accepted: {assessment.accepted}",
        f"- Score: {assessment.score:.4g}",
        "",
        "## Layers",
        "",
        "| Layer | Role | Horizon | Score | Blocking | Accepted |",
        "| --- | --- | ---: | ---: | --- | --- |",
    ]
    for layer in assessment.layers:
        lines.append(
            f"| `{layer.name}` | {layer.role} | {layer.horizon_days:.4g} d | "
            f"{layer.score:.4g} | {layer.blocking} | {layer.accepted} |"
        )
    for layer in assessment.layers:
        if not layer.failed_checks:
            continue
        lines.extend(["", f"## Failed Checks: `{layer.name}`", ""])
        for check in layer.failed_checks:
            lines.append(
                f"- `{check.name}`: {check.value:.4g} {check.unit} {check.comparator} {check.limit:.4g}"
            )
    lines.append("")
    return "\n".join(lines)


__all__ = [
    "HierarchicalCalibrationAssessment",
    "HierarchicalCalibrationCheck",
    "HierarchicalCalibrationLayer",
    "climate_replay_layer",
    "crop_phase_holdout_layer",
    "crop_cycle_layer",
    "resource_fit_layer",
    "resource_macro_layer",
    "resource_window_layer",
    "write_hierarchical_calibration_outputs",
]
