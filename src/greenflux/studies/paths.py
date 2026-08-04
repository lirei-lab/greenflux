"""Result directory layout for studies (mirrors projects/paths.py)."""

from __future__ import annotations

from pathlib import Path

from greenflux.projects.paths import timestamp_run_id


def study_results_dir(study_path: str | Path, *, run_id: str | None = None) -> Path:
    """`studies/<id>/results/<run_id>/` next to the study.json file."""

    base = Path(study_path).resolve().parent
    return base / "results" / (run_id or timestamp_run_id())
