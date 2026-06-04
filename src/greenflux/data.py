"""Readers for Modelica ``CombiTimeTable`` text resources."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ModelicaTable:
    """Numeric table loaded from a Modelica text resource."""

    path: Path
    rows: tuple[tuple[float, ...], ...]

    @property
    def width(self) -> int:
        return len(self.rows[0]) if self.rows else 0

    @property
    def times(self) -> tuple[float, ...]:
        return tuple(row[0] for row in self.rows)

    def validate(self) -> None:
        if not self.rows:
            raise ValueError(f"{self.path} contains no numeric rows")
        if self.width < 2:
            raise ValueError(f"{self.path} must contain time plus at least one value column")
        for index, row in enumerate(self.rows):
            if len(row) != self.width:
                raise ValueError(f"{self.path} row {index} has width {len(row)}, expected {self.width}")
        previous = self.rows[0][0]
        for row in self.rows[1:]:
            if row[0] <= previous:
                raise ValueError(f"{self.path} time column must be strictly increasing")
            previous = row[0]

    def interpolate(self, time_s: float) -> tuple[float, ...]:
        """Linearly interpolate value columns at ``time_s``."""

        if time_s <= self.rows[0][0]:
            return self.rows[0]
        if time_s >= self.rows[-1][0]:
            return self.rows[-1]

        lo = 0
        hi = len(self.rows) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if self.rows[mid][0] <= time_s:
                lo = mid
            else:
                hi = mid

        left = self.rows[lo]
        right = self.rows[hi]
        span = right[0] - left[0]
        alpha = (time_s - left[0]) / span
        values = [time_s]
        values.extend(left[i] + alpha * (right[i] - left[i]) for i in range(1, self.width))
        return tuple(values)


def load_modelica_table(path: str | Path) -> ModelicaTable:
    """Load a Modelica text table such as ``double tab(8280,10)``."""

    table_path = Path(path)
    rows: list[tuple[float, ...]] = []
    for raw_line in table_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("double "):
            continue
        rows.append(tuple(float(part) for part in line.split()))

    table = ModelicaTable(path=table_path, rows=tuple(rows))
    table.validate()
    return table
