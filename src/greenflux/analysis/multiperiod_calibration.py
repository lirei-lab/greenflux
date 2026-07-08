"""Multi-period GreenLight calibration utilities."""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from math import isfinite
from pathlib import Path
from statistics import mean

from greenflux.analysis.greenlight_periods import GreenLightPeriodValidationSummary, validate_greenlight_periods
from greenflux.analysis.greenlight_validation import GreenLightCalibrationParameters
from greenflux.analysis.optimization import BoundedParameter, OptunaOptimizationOptions, optimize_bounded_parameters_optuna
from greenflux.analysis.reliability import (
    GREENLIGHT_SHORT_REPLAY_RELIABILITY_THRESHOLDS,
    GreenLightReliabilityAssessment,
    GreenLightReliabilityThresholds,
    assess_greenlight_reliability,
)
from greenflux.io.calibration_data import CalibrationClimateRecord
from greenflux.projects.schema import GreenhouseProject
from greenflux.simulators.scipy import ScipyIVPOptions


@dataclass(frozen=True)
class GreenLightMultiPeriodObjective:
    """Score parameters over independent measured-replay periods."""

    temperature_weight: float = 1.0
    relative_humidity_weight: float = 1.0
    vapour_pressure_weight: float = 1.0
    co2_weight: float = 1.0
    increment_weight: float = 0.35
    residual_weight: float = 0.25
    insufficient_period_penalty: float = 10.0
    temperature_scale_c: float = 5.0
    relative_humidity_scale_percent: float = 20.0
    vapour_pressure_scale_pa: float = 500.0
    co2_scale_ppm: float = 350.0
    temperature_increment_scale_c: float = 0.8
    relative_humidity_increment_scale_percent: float = 4.0
    vapour_pressure_increment_scale_pa: float = 120.0
    co2_increment_scale_ppm: float = 80.0
    heat_residual_scale_w_m2: float = 15.0
    vapour_residual_scale_kg_m2_s: float = 4.0e-6
    co2_residual_scale_mg_m2_s: float = 1.0

    def __post_init__(self) -> None:
        scales = (
            self.temperature_scale_c,
            self.relative_humidity_scale_percent,
            self.vapour_pressure_scale_pa,
            self.co2_scale_ppm,
            self.temperature_increment_scale_c,
            self.relative_humidity_increment_scale_percent,
            self.vapour_pressure_increment_scale_pa,
            self.co2_increment_scale_ppm,
            self.heat_residual_scale_w_m2,
            self.vapour_residual_scale_kg_m2_s,
            self.co2_residual_scale_mg_m2_s,
        )
        if any(value <= 0.0 for value in scales):
            raise ValueError("objective scales must be positive")

    def score(self, summary: GreenLightPeriodValidationSummary) -> float:
        periods = summary.sufficient_periods
        if not periods:
            return float("inf")
        period_scores = []
        for period in periods:
            metrics = period.result.metrics
            dynamic = period.result.dynamic_metrics(window_s=None)
            residual = period.result.residual_summary()
            level_score = (
                self.temperature_weight * metrics["air_temperature_c"].rmse / self.temperature_scale_c
                + self.relative_humidity_weight
                * metrics["relative_humidity_percent"].rmse
                / self.relative_humidity_scale_percent
                + self.vapour_pressure_weight * metrics["vapour_pressure_pa"].rmse / self.vapour_pressure_scale_pa
                + self.co2_weight * metrics["co2_ppm"].rmse / self.co2_scale_ppm
            )
            increment_score = self.increment_weight * (
                dynamic["air_temperature_c"].increments.rmse / self.temperature_increment_scale_c
                + dynamic["relative_humidity_percent"].increments.rmse / self.relative_humidity_increment_scale_percent
                + dynamic["vapour_pressure_pa"].increments.rmse / self.vapour_pressure_increment_scale_pa
                + dynamic["co2_ppm"].increments.rmse / self.co2_increment_scale_ppm
            )
            residual_score = self.residual_weight * (
                residual.heat_correction_w_m2.rms / self.heat_residual_scale_w_m2
                + residual.vapour_source_kg_m2_s.rms / self.vapour_residual_scale_kg_m2_s
                + residual.co2_source_mg_m2_s.rms / self.co2_residual_scale_mg_m2_s
            )
            period_scores.append(level_score + increment_score + residual_score)
        insufficiency_penalty = self.insufficient_period_penalty * (1.0 - summary.sufficient_fraction)
        return mean(period_scores) + insufficiency_penalty


@dataclass(frozen=True)
class GreenLightMultiPeriodCalibrationResult:
    installation: str
    parameters: GreenLightCalibrationParameters
    objective: GreenLightMultiPeriodObjective
    score: float
    period_summary: GreenLightPeriodValidationSummary
    reliability_assessment: GreenLightReliabilityAssessment
    score_history: tuple[tuple[str, float, GreenLightCalibrationParameters], ...]
    optimizer_backend: str = "coordinate_search"
    optimizer_message: str | None = None
    optimizer_evaluations: int = 0

    def as_dict(self) -> dict[str, object]:
        return {
            "installation": self.installation,
            "score": self.score,
            "parameters": self.parameters.__dict__,
            "objective": self.objective.__dict__,
            "reliability": self.reliability_assessment.as_dict(),
            "optimizer_backend": self.optimizer_backend,
            "optimizer_message": self.optimizer_message,
            "optimizer_evaluations": self.optimizer_evaluations,
            "score_history": [
                {"step": step, "score": score, "parameters": parameters.__dict__}
                for step, score, parameters in self.score_history
            ],
        }


def calibrate_greenlight_multi_period(
    records: tuple[CalibrationClimateRecord, ...],
    initial_parameters: GreenLightCalibrationParameters,
    *,
    installation: str,
    period_days: float,
    stride_days: float | None = None,
    max_periods: int | None = None,
    rounds: int = 1,
    backend: str = "coordinate",
    optuna_options: OptunaOptimizationOptions | None = None,
    objective: GreenLightMultiPeriodObjective | None = None,
    reliability_thresholds: GreenLightReliabilityThresholds = GREENLIGHT_SHORT_REPLAY_RELIABILITY_THRESHOLDS,
    required_regime_samples: dict[str, int] | None = None,
    project: GreenhouseProject | None = None,
    ivp_options: ScipyIVPOptions | None = None,
) -> GreenLightMultiPeriodCalibrationResult:
    """Calibrate existing replay parameters against multiple independent periods.

    ``project`` drives every trial simulation (e.g. with the canopy node enabled),
    so the multi-period heat budget is re-fitted around that structural change.
    """

    selected_backend = backend.lower()
    if selected_backend not in {"coordinate", "optuna", "optuna-staged"}:
        raise ValueError("backend must be 'coordinate', 'optuna' or 'optuna-staged'")
    if rounds < 1 and selected_backend == "coordinate":
        raise ValueError("rounds must be at least one")
    objective = objective or GreenLightMultiPeriodObjective()
    current = initial_parameters
    current_summary = _evaluate_parameters(
        records,
        current,
        installation=installation,
        period_days=period_days,
        stride_days=stride_days,
        max_periods=max_periods,
        required_regime_samples=required_regime_samples,
        project=project,
        ivp_options=ivp_options,
    )
    current_score = objective.score(current_summary)
    # WR-01: every appended ``current``/``selected`` parameter object is a
    # ``GreenLightCalibrationParameters`` (``frozen=True``), so threading the live
    # ``current`` into ``history`` and also returning it as ``result.parameters`` is
    # alias-safe: no holder can mutate a shared instance, and the per-step values are
    # produced by ``replace(...)`` (a fresh frozen copy) rather than in-place edits.
    # If this container is ever made mutable, snapshot here with ``replace(current)``.
    history: list[tuple[str, float, GreenLightCalibrationParameters]] = [("initial", current_score, current)]
    optimizer_backend = "coordinate_search"
    optimizer_message = None
    optimizer_evaluations = 0

    if selected_backend == "optuna":
        optimizer_result = optimize_bounded_parameters_optuna(
            _optuna_objective(
                records,
                current,
                objective,
                installation=installation,
                period_days=period_days,
                stride_days=stride_days,
                max_periods=max_periods,
                required_regime_samples=required_regime_samples,
                project=project,
                ivp_options=ivp_options,
            ),
            _optuna_parameters(current),
            options=optuna_options or OptunaOptimizationOptions(trials=80, sampler_seed=7),
        )
        optimizer_backend = optimizer_result.backend
        optimizer_message = optimizer_result.message
        optimizer_evaluations = optimizer_result.evaluations
        if optimizer_result.score < current_score:
            current = _parameters_from_trial(current, optimizer_result.parameters)
            current_summary = _evaluate_parameters(
                records,
                current,
                installation=installation,
                period_days=period_days,
                stride_days=stride_days,
                max_periods=max_periods,
                required_regime_samples=required_regime_samples,
                project=project,
                ivp_options=ivp_options,
            )
            current_score = optimizer_result.score
            history.append(("optuna", current_score, current))
    elif selected_backend == "optuna-staged":
        optimizer_backend = "optuna_staged"
        optuna_options = optuna_options or OptunaOptimizationOptions(trials=80, sampler_seed=7)
        for stage_index, (stage_name, stage_parameters) in enumerate(_optuna_parameter_groups(current).items()):
            stage_seed = None if optuna_options.sampler_seed is None else optuna_options.sampler_seed + stage_index
            stage_options = replace(
                optuna_options,
                sampler_seed=stage_seed,
                study_name=None
                if optuna_options.study_name is None
                else f"{optuna_options.study_name}_{stage_name}",
            )
            optimizer_result = optimize_bounded_parameters_optuna(
                _optuna_objective(
                    records,
                    current,
                    objective,
                    installation=installation,
                    period_days=period_days,
                    stride_days=stride_days,
                    max_periods=max_periods,
                    required_regime_samples=required_regime_samples,
                    project=project,
                    ivp_options=ivp_options,
                ),
                stage_parameters,
                options=stage_options,
            )
            optimizer_message = optimizer_result.message
            optimizer_evaluations += optimizer_result.evaluations
            optimizer_backend = f"{optimizer_backend}+{stage_name}:{optimizer_result.backend}"
            if optimizer_result.score < current_score:
                current = _parameters_from_trial(current, optimizer_result.parameters)
                current_summary = _evaluate_parameters(
                    records,
                    current,
                    installation=installation,
                    period_days=period_days,
                    stride_days=stride_days,
                    max_periods=max_periods,
                    required_regime_samples=required_regime_samples,
                    project=project,
                    ivp_options=ivp_options,
                )
                current_score = optimizer_result.score
                history.append((f"optuna_{stage_name}", current_score, current))
    else:
        for round_index in range(rounds):
            for field_name, candidates in _candidate_grid(current).items():
                selected = current
                selected_summary = current_summary
                selected_score = current_score
                for candidate in candidates:
                    trial = replace(current, **{field_name: candidate})
                    trial_summary = _evaluate_parameters(
                        records,
                        trial,
                        installation=installation,
                        period_days=period_days,
                        stride_days=stride_days,
                        max_periods=max_periods,
                        required_regime_samples=required_regime_samples,
                        project=project,
                        ivp_options=ivp_options,
                    )
                    trial_score = objective.score(trial_summary)
                    if trial_score < selected_score:
                        selected = trial
                        selected_summary = trial_summary
                        selected_score = trial_score
                if selected_score < current_score:
                    current = selected
                    current_summary = selected_summary
                    current_score = selected_score
                    history.append((f"round_{round_index + 1}.{field_name}", current_score, current))

    reliability = assess_greenlight_reliability(current_summary, thresholds=reliability_thresholds)
    return GreenLightMultiPeriodCalibrationResult(
        installation=installation.upper(),
        parameters=current,
        objective=objective,
        score=current_score,
        period_summary=current_summary,
        reliability_assessment=reliability,
        score_history=tuple(history),
        optimizer_backend=optimizer_backend,
        optimizer_message=optimizer_message,
        optimizer_evaluations=optimizer_evaluations,
    )


def write_greenlight_multi_period_calibration_outputs(
    result: GreenLightMultiPeriodCalibrationResult,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    """Write multi-period calibration parameters and a concise report."""

    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    json_path = destination / "parameters.json"
    report_path = destination / "report.md"
    json_path.write_text(json.dumps(result.as_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_report(result, report_path)
    return json_path, report_path


def _evaluate_parameters(
    records: tuple[CalibrationClimateRecord, ...],
    parameters: GreenLightCalibrationParameters,
    *,
    installation: str,
    period_days: float,
    stride_days: float | None,
    max_periods: int | None,
    required_regime_samples: dict[str, int] | None,
    project: GreenhouseProject | None = None,
    ivp_options: ScipyIVPOptions | None = None,
) -> GreenLightPeriodValidationSummary:
    return validate_greenlight_periods(
        records,
        parameters,
        installation=installation,
        period_days=period_days,
        stride_days=stride_days,
        max_periods=max_periods,
        required_regime_samples=required_regime_samples,
        project=project,
        ivp_options=ivp_options,
    )


def _candidate_grid(parameters: GreenLightCalibrationParameters) -> dict[str, tuple[float, ...]]:
    return {
        "pipe_heat_transfer_multiplier": _scaled_candidates(parameters.pipe_heat_transfer_multiplier, 0.35, 2.5),
        "effective_envelope_u_w_m2_k": _scaled_candidates(parameters.effective_envelope_u_w_m2_k, 0.8, 4.5),
        "ventilation_opening_scale": _scaled_candidates(parameters.ventilation_opening_scale, 0.1, 1.5),
        "co2_injection_duty_factor": _bounded_candidates(
            (parameters.co2_injection_duty_factor, 0.25, 0.5, 0.75, 1.0),
            lower=0.0,
            upper=1.0,
        ),
        "condensation_multiplier": _bounded_candidates(
            (parameters.condensation_multiplier, 0.0, 0.25, 0.5, 1.0, 2.0, 4.0),
            lower=0.0,
            upper=8.0,
        ),
    }


def _optuna_objective(
    records: tuple[CalibrationClimateRecord, ...],
    base_parameters: GreenLightCalibrationParameters,
    objective: GreenLightMultiPeriodObjective,
    *,
    installation: str,
    period_days: float,
    stride_days: float | None,
    max_periods: int | None,
    required_regime_samples: dict[str, int] | None,
    project: GreenhouseProject | None = None,
    ivp_options: ScipyIVPOptions | None = None,
):
    def score(values: dict[str, float]) -> float:
        parameters = _parameters_from_trial(base_parameters, values)
        summary = _evaluate_parameters(
            records,
            parameters,
            installation=installation,
            period_days=period_days,
            stride_days=stride_days,
            max_periods=max_periods,
            required_regime_samples=required_regime_samples,
            project=project,
            ivp_options=ivp_options,
        )
        return objective.score(summary)

    return score


def _optuna_parameters(parameters: GreenLightCalibrationParameters) -> tuple[BoundedParameter, ...]:
    return tuple(parameter for group in _optuna_parameter_groups(parameters).values() for parameter in group)


def _optuna_parameter_groups(
    parameters: GreenLightCalibrationParameters,
) -> dict[str, tuple[BoundedParameter, ...]]:
    """Return physically staged Optuna search spaces."""

    return {
        "thermal_ventilation": (
            BoundedParameter(
                "pipe_heat_transfer_multiplier",
                parameters.pipe_heat_transfer_multiplier,
                lower_bound=0.35,
                upper_bound=2.5,
            ),
            BoundedParameter(
                "effective_envelope_u_w_m2_k",
                parameters.effective_envelope_u_w_m2_k,
                lower_bound=0.8,
                upper_bound=4.5,
            ),
            BoundedParameter(
                "envelope_screen_insulation_factor",
                parameters.envelope_screen_insulation_factor,
                lower_bound=0.0,
                upper_bound=0.6,
            ),
            BoundedParameter(
                "ventilation_opening_scale",
                parameters.ventilation_opening_scale,
                lower_bound=0.1,
                upper_bound=1.5,
            ),
            BoundedParameter(
                "vent_area_multiplier",
                parameters.vent_area_multiplier,
                lower_bound=0.75,
                upper_bound=3.0,
            ),
            BoundedParameter(
                "vent_discharge_coefficient",
                parameters.vent_discharge_coefficient,
                lower_bound=0.5,
                upper_bound=1.2,
            ),
            BoundedParameter(
                "vent_flow_resistance_coefficient",
                parameters.vent_flow_resistance_coefficient,
                lower_bound=0.0,
                upper_bound=120.0,
            ),
            BoundedParameter(
                "wind_pressure_coefficient",
                parameters.wind_pressure_coefficient,
                lower_bound=0.0,
                upper_bound=0.15,
            ),
        ),
        "co2_distribution": (
            BoundedParameter(
                "co2_injection_duty_factor",
                parameters.co2_injection_duty_factor,
                lower_bound=0.0,
                upper_bound=1.0,
            ),
            BoundedParameter(
                "co2_capacity_multiplier",
                parameters.co2_capacity_multiplier,
                lower_bound=0.5,
                upper_bound=2.0,
            ),
            BoundedParameter(
                "co2_ventilation_loss_multiplier",
                parameters.co2_ventilation_loss_multiplier,
                lower_bound=0.25,
                upper_bound=1.5,
            ),
            BoundedParameter(
                "co2_injection_timing_blend",
                parameters.co2_injection_timing_blend,
                lower_bound=0.0,
                upper_bound=1.0,
            ),
            BoundedParameter(
                "co2_pulse_gain",
                parameters.co2_pulse_gain,
                lower_bound=0.0,
                upper_bound=3.0,
            ),
            BoundedParameter(
                "co2_pulse_time_constant_s",
                parameters.co2_pulse_time_constant_s,
                lower_bound=60.0,
                upper_bound=1800.0,
            ),
            BoundedParameter(
                "co2_local_volume_fraction",
                parameters.co2_local_volume_fraction,
                lower_bound=0.05,
                upper_bound=1.0,
            ),
            BoundedParameter(
                "co2_local_exchange_rate_s",
                parameters.co2_local_exchange_rate_s,
                lower_bound=0.0,
                upper_bound=0.03,
            ),
            BoundedParameter(
                "co2_local_injection_capture_fraction",
                parameters.co2_local_injection_capture_fraction,
                lower_bound=0.0,
                upper_bound=1.0,
            ),
            BoundedParameter(
                "co2_sensor_global_weight",
                parameters.co2_sensor_global_weight,
                lower_bound=0.0,
                upper_bound=1.0,
            ),
        ),
        "vapour_condensation": (
            BoundedParameter(
                "condensation_multiplier",
                parameters.condensation_multiplier,
                lower_bound=0.0,
                upper_bound=8.0,
            ),
            BoundedParameter(
                "dynamic_condensation_enabled",
                1.0 if parameters.dynamic_condensation_enabled else 0.0,
                lower_bound=0.0,
                upper_bound=1.0,
            ),
            BoundedParameter(
                "cover_condensation_area_fraction",
                parameters.cover_condensation_area_fraction,
                lower_bound=0.05,
                upper_bound=1.0,
            ),
            BoundedParameter(
                "cover_condensation_air_temperature_weight",
                parameters.cover_condensation_air_temperature_weight,
                lower_bound=0.0,
                upper_bound=0.8,
            ),
            BoundedParameter(
                "cover_condensation_time_constant_s",
                parameters.cover_condensation_time_constant_s,
                lower_bound=300.0,
                upper_bound=7200.0,
            ),
            BoundedParameter(
                "cover_condensation_heat_exchange_base_w_m2_k",
                parameters.cover_condensation_heat_exchange_base_w_m2_k,
                lower_bound=0.5,
                upper_bound=8.0,
            ),
            BoundedParameter(
                "cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s",
                parameters.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s,
                lower_bound=0.0,
                upper_bound=3.5,
            ),
        ),
    }


def _parameters_from_trial(
    base_parameters: GreenLightCalibrationParameters,
    values: dict[str, float],
) -> GreenLightCalibrationParameters:
    allowed = {field.name for field in GreenLightCalibrationParameters.__dataclass_fields__.values()}
    updates = {name: value for name, value in values.items() if name in allowed}
    if "dynamic_condensation_enabled" in updates:
        updates["dynamic_condensation_enabled"] = updates["dynamic_condensation_enabled"] >= 0.5
    return replace(base_parameters, **updates)


def _scaled_candidates(value: float, lower: float, upper: float) -> tuple[float, ...]:
    return _bounded_candidates((value * factor for factor in (0.5, 0.75, 1.0, 1.25, 1.5)), lower=lower, upper=upper)


def _bounded_candidates(values, *, lower: float, upper: float) -> tuple[float, ...]:
    unique = sorted({round(float(value), 8) for value in values if isfinite(float(value))})
    return tuple(min(upper, max(lower, value)) for value in unique)


def _write_report(result: GreenLightMultiPeriodCalibrationResult, path: Path) -> None:
    lines = [
        "# GreenLight Multi-Period Calibration",
        "",
        f"- Installation: `{result.installation}`",
        f"- Score: {result.score:.5g}",
        f"- Periods: {len(result.period_summary.evaluated_periods)}",
        f"- Sufficient periods: {len(result.period_summary.sufficient_periods)}",
        f"- Sufficient fraction: {result.period_summary.sufficient_fraction:.3g}",
        f"- Reliability decision: `{result.reliability_assessment.decision}`",
        f"- Reliability accepted: {result.reliability_assessment.accepted}",
        f"- Optimizer backend: `{result.optimizer_backend}`",
        f"- Optimizer evaluations: {result.optimizer_evaluations}",
        "",
        "## Parameters",
        "",
        "| Parameter | Value |",
        "| --- | ---: |",
    ]
    for name, value in result.parameters.__dict__.items():
        lines.append(f"| `{name}` | {value} |")
    lines.extend(["", "## Score History", "", "| Step | Score |", "| --- | ---: |"])
    for step, score, _parameters in result.score_history:
        lines.append(f"| `{step}` | {score:.5g} |")
    if result.reliability_assessment.failed_checks:
        lines.extend(["", "## Failed Reliability Checks", ""])
        for check in result.reliability_assessment.failed_checks:
            lines.append(f"- `{check.name}`: {check.value:.4g} {check.unit} {check.comparator} {check.limit:.4g}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


__all__ = [
    "GreenLightMultiPeriodCalibrationResult",
    "GreenLightMultiPeriodObjective",
    "calibrate_greenlight_multi_period",
    "write_greenlight_multi_period_calibration_outputs",
]
