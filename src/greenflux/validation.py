"""Coherence checks for greenhouse models and example inputs."""

from __future__ import annotations

from dataclasses import dataclass

from greenflux.components.air import AirState, GreenhouseAirParameters
from greenflux.equations.psychrometrics import saturated_vapour_pressure


@dataclass(frozen=True)
class ValidationIssue:
    field: str
    message: str
    value: float | str | None = None


def validate_air_parameters(parameters: GreenhouseAirParameters) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    checks = {
        "floor_area_m2": parameters.floor_area_m2,
        "height_m": parameters.height_m,
        "density_kg_m3": parameters.density_kg_m3,
        "specific_heat_j_kg_k": parameters.specific_heat_j_kg_k,
        "atmospheric_pressure_pa": parameters.atmospheric_pressure_pa,
    }
    for field, value in checks.items():
        if value <= 0:
            issues.append(ValidationIssue(field, "must be positive", value))
    if parameters.atmospheric_pressure_pa < 80_000 or parameters.atmospheric_pressure_pa > 120_000:
        issues.append(
            ValidationIssue(
                "atmospheric_pressure_pa",
                "outside the expected near-surface atmospheric range",
                parameters.atmospheric_pressure_pa,
            )
        )
    return issues


def validate_air_state(state: AirState) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    if state.temperature_k < 240 or state.temperature_k > 330:
        issues.append(ValidationIssue("temperature_k", "outside greenhouse operating range", state.temperature_k))
    if state.vapour_pressure_pa < 0:
        issues.append(ValidationIssue("vapour_pressure_pa", "must be non-negative", state.vapour_pressure_pa))
    if state.vapour_pressure_pa > 20_000:
        issues.append(ValidationIssue("vapour_pressure_pa", "unusually high for greenhouse air", state.vapour_pressure_pa))
    saturated = saturated_vapour_pressure(state.temperature_k - 273.15)
    if state.vapour_pressure_pa > saturated:
        issues.append(ValidationIssue("vapour_pressure_pa", "exceeds saturation pressure", state.vapour_pressure_pa))
    return issues


def validate_fraction(name: str, value: float) -> list[ValidationIssue]:
    if value < 0 or value > 1:
        return [ValidationIssue(name, "must be in [0, 1]", value)]
    return []
