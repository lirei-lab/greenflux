"""Experiment packaging for reproducible greenhouse studies."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from greenflux.problems.greenhouse import GreenhouseProblem, GreenhouseProblemResult
from greenflux.provenance import RunProvenance
from greenflux.weather.schema import WeatherDataset


@dataclass(frozen=True)
class GreenhouseExperiment:
    """A named, reproducible run of one greenhouse problem."""

    experiment_id: str
    problem: GreenhouseProblem
    model: str = "greenhouse_unit"
    parameters: dict[str, float | int | str | bool] = field(default_factory=dict)
    tags: tuple[str, ...] = ()
    notes: str = ""

    def validate(self) -> None:
        if not self.experiment_id:
            raise ValueError("experiment_id must not be empty")
        if self.model != "greenhouse_unit":
            raise ValueError("only greenhouse_unit experiments are supported today")
        self.problem.validate()

    def run(self, *, weather: WeatherDataset | None = None, data_root: str = "data/raw", project_root: str = ".") -> "GreenhouseExperimentResult":
        return run_experiment(self, weather=weather, data_root=data_root, project_root=project_root)


@dataclass(frozen=True)
class GreenhouseExperimentResult:
    """Compact experiment result suitable for reports and benchmark manifests."""

    experiment: GreenhouseExperiment
    problem_result: GreenhouseProblemResult
    created_at_utc: str
    greenflux_version: str

    @property
    def objective_score(self) -> float:
        if self.problem_result.objective is None:
            return 0.0
        return self.problem_result.objective.score

    def summary(self) -> dict[str, object]:
        final = self.problem_result.final_observation
        objective = self.problem_result.objective
        return {
            "experiment_id": self.experiment.experiment_id,
            "problem_id": self.experiment.problem.problem_id,
            "project_id": self.experiment.problem.project.project_id,
            "case_name": self.experiment.problem.case_name,
            "model": self.experiment.model,
            "created_at_utc": self.created_at_utc,
            "greenflux_version": self.greenflux_version,
            "record_count": len(self.problem_result.simulation.records),
            "objective": None
            if objective is None
            else {
                "name": objective.name,
                "score": objective.score,
                "metrics": objective.metrics,
            },
            "final_observation": asdict(final),
            "tags": list(self.experiment.tags),
            "parameters": dict(self.experiment.parameters),
            "notes": self.experiment.notes,
            "provenance": RunProvenance.create(
                kind="experiment",
                run_id=self.experiment.experiment_id,
                project_id=self.experiment.problem.project.project_id,
                metrics={} if objective is None else {"objective_score": objective.score},
                tags=self.experiment.tags,
                notes=self.experiment.notes,
                created_at_utc=self.created_at_utc,
                greenflux_version=self.greenflux_version,
            ).to_dict(),
        }

    def write_summary(self, path: str | Path) -> Path:
        output_path = Path(path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(self.summary(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return output_path


def run_experiment(
    experiment: GreenhouseExperiment,
    *,
    weather: WeatherDataset | None = None,
    data_root: str = "data/raw",
    project_root: str = ".",
) -> GreenhouseExperimentResult:
    experiment.validate()
    environment = experiment.problem.environment(weather=weather, data_root=data_root, project_root=project_root)
    problem_result = environment.run()
    return GreenhouseExperimentResult(
        experiment=experiment,
        problem_result=problem_result,
        created_at_utc=datetime.now(timezone.utc).isoformat(),
        greenflux_version=_greenflux_version(),
    )


def _greenflux_version() -> str:
    try:
        return version("greenflux")
    except PackageNotFoundError:
        return "0+local"
