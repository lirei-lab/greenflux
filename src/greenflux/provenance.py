"""Shared run-record provenance for reproducible runs.

Both the experiment framework (`greenflux.experiments`, one problem-run) and declarative
studies (`greenflux.studies`, a multi-run analysis) produce results tagged with the SAME
provenance envelope. They differ in granularity, not in how a run is identified. This is the
single run-record shape both layers share.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from typing import Any

RUN_KINDS = ("experiment", "study")


def _greenflux_version() -> str:
    try:
        return version("greenflux")
    except PackageNotFoundError:  # pragma: no cover - only when running from a non-installed tree
        return "0.0.0"


@dataclass(frozen=True)
class RunProvenance:
    """Identity + provenance for one reproducible run (experiment or study)."""

    kind: str
    run_id: str
    project_id: str
    greenflux_version: str
    created_at_utc: str
    metrics: dict[str, Any] = field(default_factory=dict)
    tags: tuple[str, ...] = ()
    notes: str = ""

    @classmethod
    def create(
        cls,
        *,
        kind: str,
        run_id: str,
        project_id: str,
        metrics: dict[str, Any] | None = None,
        tags: tuple[str, ...] = (),
        notes: str = "",
        created_at_utc: str | None = None,
        greenflux_version: str | None = None,
    ) -> "RunProvenance":
        if kind not in RUN_KINDS:
            raise ValueError(f"unknown run kind '{kind}'; expected one of {RUN_KINDS}")
        return cls(
            kind=kind,
            run_id=run_id,
            project_id=project_id,
            greenflux_version=greenflux_version or _greenflux_version(),
            created_at_utc=created_at_utc or datetime.now(timezone.utc).isoformat(),
            metrics=dict(metrics or {}),
            tags=tuple(tags),
            notes=notes,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "run_id": self.run_id,
            "project_id": self.project_id,
            "greenflux_version": self.greenflux_version,
            "created_at_utc": self.created_at_utc,
            "metrics": dict(self.metrics),
            "tags": list(self.tags),
            "notes": self.notes,
        }
