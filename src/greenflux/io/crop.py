"""Crop-specific xarray exporters."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from greenflux.crop.state import TomatoCropRecord, TomatoStagedCropState
from greenflux.io.xarray import _require_xarray


def tomato_records_to_dataset(records: Sequence[TomatoCropRecord]):
    """Convert compact tomato crop records into an ``xarray.Dataset``."""

    xr = _require_xarray()
    times = [record.time_s for record in records]
    fields = tuple(name for name in TomatoCropRecord.__dataclass_fields__ if name != "time_s")
    return xr.Dataset(
        {field: ("time", [getattr(record, field) for record in records]) for field in fields},
        coords={"time": ("time", times)},
        attrs={"time_units": "s", "crop": "tomato"},
    )


def staged_crop_states_to_dataset(states: Sequence[TomatoStagedCropState], *, times_s: Sequence[float] | None = None):
    """Convert staged tomato states into an ``xarray.Dataset``.

    Fruit development arrays are exported with dimensions ``time`` and
    ``stage`` so biomass and fruit-count distributions can be inspected
    directly.
    """

    xr = _require_xarray()
    states = tuple(states)
    if not states:
        raise ValueError("states must not be empty")
    stage_count = len(states[0].fruit.fruit_biomass_mg_m2)
    for state in states:
        if len(state.fruit.fruit_biomass_mg_m2) != stage_count or len(state.fruit.fruit_count_m2) != stage_count:
            raise ValueError("all staged crop states must use the same fruit stage count")
    times = list(times_s) if times_s is not None else list(range(len(states)))
    if len(times) != len(states):
        raise ValueError("times_s length must match states length")

    fruit_biomass = np.stack([state.fruit.fruit_biomass_mg_m2 for state in states])
    fruit_count = np.stack([state.fruit.fruit_count_m2 for state in states])
    return xr.Dataset(
        {
            "buffer_mg_m2": ("time", [state.buffer_mg_m2 for state in states]),
            "leaf_mg_m2": ("time", [state.leaf_mg_m2 for state in states]),
            "stem_mg_m2": ("time", [state.stem_mg_m2 for state in states]),
            "harvested_mg_m2": ("time", [state.harvested_mg_m2 for state in states]),
            "temperature_sum_c_d": ("time", [state.temperature_sum_c_d for state in states]),
            "temperature_24h_c": ("time", [state.temperature_24h_c for state in states]),
            "fruit_biomass_mg_m2": (("time", "stage"), fruit_biomass),
            "fruit_count_m2": (("time", "stage"), fruit_count),
            "fruit_total_mg_m2": ("time", np.sum(fruit_biomass, axis=1)),
            "fruit_count_total_m2": ("time", np.sum(fruit_count, axis=1)),
            "potential_stage_one_mg": ("time", [state.fruit.potential_stage_one_mg for state in states]),
        },
        coords={"time": ("time", times), "stage": ("stage", list(range(1, stage_count + 1)))},
        attrs={"time_units": "s" if times_s is not None else "index", "crop": "staged_tomato"},
    )


def staged_crop_state_to_dataset(state: TomatoStagedCropState, *, time_s: float = 0.0):
    """Convert one staged tomato state into a one-time-step dataset."""

    return staged_crop_states_to_dataset((state,), times_s=(time_s,))
