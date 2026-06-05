"""Canonical project-local output paths."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path


def timestamp_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def project_results_dir(project_path: str | Path, *, case_name: str, run_id: str | None = None) -> Path:
    """Return the canonical project-local simulation results directory."""

    path = Path(project_path)
    return path.parent / "results" / case_name / (run_id or timestamp_run_id())


def project_calibration_dir(project_path: str | Path, *, name: str = "greenlight_replay", run_id: str | None = None) -> Path:
    """Return the canonical project-local calibration artifact directory."""

    path = Path(project_path)
    return path.parent / "calibration" / name / (run_id or timestamp_run_id())


def project_validation_dir(project_path: str | Path, *, name: str = "greenlight_open_loop", run_id: str | None = None) -> Path:
    """Return the canonical project-local validation artifact directory."""

    path = Path(project_path)
    return path.parent / "results" / "validation" / name / (run_id or timestamp_run_id())


__all__ = [
    "project_calibration_dir",
    "project_results_dir",
    "project_validation_dir",
    "timestamp_run_id",
]
