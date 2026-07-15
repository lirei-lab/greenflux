"""Load/save StudyDefinition JSON files."""

from __future__ import annotations

import json
from pathlib import Path

from greenflux.studies.schema import StudyDefinition


def load_study(path: str | Path) -> StudyDefinition:
    mapping = json.loads(Path(path).read_text())
    study = StudyDefinition.from_mapping(mapping)
    study.validate()
    return study


def save_study(study: StudyDefinition, path: str | Path) -> Path:
    study.validate()
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(study.to_mapping(), indent=2, sort_keys=True))
    return target
