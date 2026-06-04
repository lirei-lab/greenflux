"""Project persistence helpers."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from greenflux.projects.schema import GreenhouseProject


@dataclass(frozen=True)
class ProjectStore:
    root: Path

    def __init__(self, root: str | Path = "projects"):
        object.__setattr__(self, "root", Path(root))

    def project_path(self, project_id: str) -> Path:
        if not project_id:
            raise ValueError("project_id must not be empty")
        return self.root / project_id / "project.json"

    def save(self, project: GreenhouseProject, *, overwrite: bool = True) -> Path:
        project.validate()
        path = self.project_path(project.project_id)
        if path.exists() and not overwrite:
            raise FileExistsError(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(project.to_mapping(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return path

    def load(self, project_id: str) -> GreenhouseProject:
        return self.load_path(self.project_path(project_id))

    def load_path(self, path: str | Path) -> GreenhouseProject:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        project = GreenhouseProject.from_mapping(data)
        project.validate()
        return project

    def list_project_ids(self) -> tuple[str, ...]:
        if not self.root.exists():
            return ()
        return tuple(sorted(path.parent.name for path in self.root.glob("*/project.json")))


def load_project(path: str | Path) -> GreenhouseProject:
    return ProjectStore(Path(path).parent.parent).load_path(path)


def save_project(project: GreenhouseProject, path: str | Path) -> Path:
    project.validate()
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(project.to_mapping(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return output_path


__all__ = ["ProjectStore", "load_project", "save_project"]
