"""StudyDefinition: a declarative analysis that references a project by id."""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any

STUDY_TYPES = (
    "stochastic_planning",
    "anomaly_detection",
    "stochastic_mpc",
    "chance_constrained_control",
    "chilling_protection",
)


def _reject_unknown(model_type, mapping: dict[str, Any]) -> None:
    allowed = {f.name for f in fields(model_type)}
    unknown = set(mapping) - allowed
    if unknown:
        joined = ", ".join(sorted(unknown))
        raise ValueError(f"Unknown fields for {model_type.__name__}: {joined}")


@dataclass(frozen=True)
class StudyDefinition:
    """A study: a typed analysis over the project identified by ``project_id``."""

    study_id: str
    name: str
    project_id: str
    type: str
    params: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, str] = field(default_factory=dict)

    def validate(self) -> None:
        if not self.study_id:
            raise ValueError("study_id must be non-empty")
        if not self.project_id:
            raise ValueError("study project_id must be non-empty")
        if self.type not in STUDY_TYPES:
            raise ValueError(f"unknown study type '{self.type}'; expected one of {STUDY_TYPES}")

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "StudyDefinition":
        _reject_unknown(cls, mapping)
        values = dict(mapping)
        return cls(
            study_id=values["study_id"],
            name=values["name"],
            project_id=values["project_id"],
            type=values["type"],
            params=dict(values.get("params", {})),
            metadata=dict(values.get("metadata", {})),
        )

    def to_mapping(self) -> dict[str, Any]:
        return {
            "study_id": self.study_id,
            "name": self.name,
            "project_id": self.project_id,
            "type": self.type,
            "params": dict(self.params),
            "metadata": dict(self.metadata),
        }
