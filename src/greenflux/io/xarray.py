"""xarray exporters for simulation results."""

from __future__ import annotations

from dataclasses import fields, is_dataclass
from numbers import Real
from typing import Any

from greenflux.simulators.core import SimulationResult
from greenflux.simulators.scipy import ScipyIVPResult


def _require_xarray():
    try:
        import xarray as xr
    except ModuleNotFoundError as exc:
        raise ModuleNotFoundError("Install greenflux[data] to export xarray datasets") from exc
    return xr


def _flatten_numeric(prefix: str, value: Any, output: dict[str, float]) -> None:
    if isinstance(value, Real):
        output[prefix] = float(value)
        return
    if is_dataclass(value):
        for field in fields(value):
            _flatten_numeric(f"{prefix}.{field.name}" if prefix else field.name, getattr(value, field.name), output)
        return
    if isinstance(value, (tuple, list)) and all(is_dataclass(item) for item in value):
        for index, item in enumerate(value):
            label = _sequence_item_label(item, index)
            _flatten_numeric(f"{prefix}.{label}" if prefix else label, item, output)


def _sequence_item_label(value: Any, index: int) -> str:
    name = getattr(value, "name", None)
    if not isinstance(name, str) or not name:
        return str(index)
    safe = "".join(character if character.isalnum() else "_" for character in name.strip().lower())
    safe = "_".join(part for part in safe.split("_") if part)
    return safe or str(index)


def records_to_dataset(result: SimulationResult, *, include_inputs: bool = True, include_fluxes: bool = True):
    """Convert fixed-step simulation records into an ``xarray.Dataset``.

    Nested dataclasses are flattened into dotted variable names. Non-scalar
    values, such as crop development arrays, are intentionally ignored until a
    domain-specific exporter supplies dimensions for them.
    """

    xr = _require_xarray()
    times = list(result.times_s)
    series: dict[str, list[float]] = {}
    for index, record in enumerate(result.records):
        values: dict[str, float] = {}
        _flatten_numeric("state", record.state, values)
        if include_inputs:
            _flatten_numeric("inputs", record.inputs, values)
        if include_fluxes and record.step is not None and hasattr(record.step, "fluxes"):
            _flatten_numeric("fluxes", getattr(record.step, "fluxes"), values)
        for name in values:
            series.setdefault(name, [float("nan")] * index)
        for name, items in series.items():
            items.append(values.get(name, float("nan")))
    return xr.Dataset(
        {name: ("time", values) for name, values in sorted(series.items())},
        coords={"time": ("time", times)},
        attrs={"time_units": "s"},
    )


def vector_result_to_dataset(result: ScipyIVPResult, *, state_names: tuple[str, ...] | None = None):
    """Convert a vector SciPy IVP result into an ``xarray.Dataset``."""

    count = result.states.shape[0]
    names = state_names or tuple(f"state_{index}" for index in range(count))
    if len(names) != count:
        raise ValueError("state_names length must match state vector size")
    xr = _require_xarray()
    return xr.Dataset(
        {name: ("time", result.states[index, :]) for index, name in enumerate(names)},
        coords={"time": ("time", list(result.time_s))},
        attrs={"time_units": "s", "success": result.success, "message": result.message},
    )
