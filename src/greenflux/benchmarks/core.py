"""Benchmark collections for greenhouse experiments."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite

from greenflux.experiments.core import GreenhouseExperiment, GreenhouseExperimentResult
from greenflux.weather.schema import WeatherDataset


@dataclass(frozen=True)
class BenchmarkThreshold:
    metric: str
    maximum: float

    def validate(self) -> None:
        if not self.metric:
            raise ValueError("threshold.metric must not be empty")
        if not isfinite(self.maximum):
            raise ValueError("threshold.maximum must be finite")


@dataclass(frozen=True)
class GreenhouseBenchmarkCase:
    name: str
    experiment: GreenhouseExperiment
    thresholds: tuple[BenchmarkThreshold, ...] = ()

    def validate(self) -> None:
        if not self.name:
            raise ValueError("benchmark case name must not be empty")
        self.experiment.validate()
        for threshold in self.thresholds:
            threshold.validate()


@dataclass(frozen=True)
class GreenhouseBenchmarkCaseResult:
    case: GreenhouseBenchmarkCase
    experiment_result: GreenhouseExperimentResult
    passed: bool
    violations: tuple[str, ...]


@dataclass(frozen=True)
class GreenhouseBenchmarkResult:
    benchmark_id: str
    case_results: tuple[GreenhouseBenchmarkCaseResult, ...]

    @property
    def passed(self) -> bool:
        return all(result.passed for result in self.case_results)

    def summary(self) -> dict[str, object]:
        return {
            "benchmark_id": self.benchmark_id,
            "passed": self.passed,
            "cases": [
                {
                    "name": result.case.name,
                    "experiment_id": result.case.experiment.experiment_id,
                    "passed": result.passed,
                    "violations": list(result.violations),
                    "objective_score": result.experiment_result.objective_score,
                }
                for result in self.case_results
            ],
        }


@dataclass(frozen=True)
class GreenhouseBenchmark:
    benchmark_id: str
    cases: tuple[GreenhouseBenchmarkCase, ...]

    def validate(self) -> None:
        if not self.benchmark_id:
            raise ValueError("benchmark_id must not be empty")
        if not self.cases:
            raise ValueError("benchmark must contain at least one case")
        for case in self.cases:
            case.validate()

    def run(self, *, weather_by_case: dict[str, WeatherDataset] | None = None, data_root: str = "data/raw", project_root: str = ".") -> GreenhouseBenchmarkResult:
        self.validate()
        weather_map = weather_by_case or {}
        results = tuple(
            _run_case(case, weather=weather_map.get(case.name), data_root=data_root, project_root=project_root)
            for case in self.cases
        )
        return GreenhouseBenchmarkResult(benchmark_id=self.benchmark_id, case_results=results)


def _run_case(
    case: GreenhouseBenchmarkCase,
    *,
    weather: WeatherDataset | None,
    data_root: str,
    project_root: str,
) -> GreenhouseBenchmarkCaseResult:
    experiment_result = case.experiment.run(weather=weather, data_root=data_root, project_root=project_root)
    metrics = _case_metrics(experiment_result)
    violations = tuple(
        f"{threshold.metric}={metrics.get(threshold.metric, float('nan')):.6g} > {threshold.maximum:.6g}"
        for threshold in case.thresholds
        if metrics.get(threshold.metric, float("inf")) > threshold.maximum
    )
    return GreenhouseBenchmarkCaseResult(
        case=case,
        experiment_result=experiment_result,
        passed=not violations,
        violations=violations,
    )


def _case_metrics(result: GreenhouseExperimentResult) -> dict[str, float]:
    objective = result.problem_result.objective
    metrics = dict(objective.metrics if objective is not None else {})
    metrics["objective_score"] = result.objective_score
    final = result.problem_result.final_observation
    metrics["final_air_temperature_c"] = final.air_temperature_c
    metrics["final_relative_humidity_percent"] = final.relative_humidity_percent
    metrics["final_co2_ppm"] = final.co2_ppm
    metrics["final_harvested_dry_kg_m2"] = final.harvested_dry_kg_m2
    return metrics
