"""Turn a sampled planning scenario into a simulator-runnable weather dataset.

The planner samples *daily* paths (mean outdoor temperature, solar DLI). The full-physics
simulator consumes sub-daily records, so a Monte Carlo sweep over realized paths needs those
paths materialised as real weather: a per-day temperature offset and a per-day irradiance scale
applied to the measured season.
"""

from __future__ import annotations

from dataclasses import replace

from greenflux.weather.schema import WeatherDataset

_IRRADIANCE_FIELDS = (
    "global_horizontal_w_m2",
    "direct_normal_w_m2",
    "diffuse_horizontal_w_m2",
)


def perturb_weather_to_path(weather, *, base_days, path, horizon_days) -> WeatherDataset:
    """Apply ``path``'s per-day temperature offset and solar scale to ``weather``.

    Records outside ``horizon_days`` are passed through unchanged. A zero (or missing) base solar
    integral falls back to a scale of 1.0 so a dark day cannot produce a division by zero.
    """

    if not weather.records:
        raise ValueError("weather dataset is empty")
    t0 = weather.records[0].time_s
    offsets = []
    scales = []
    for day in range(min(horizon_days, len(base_days))):
        base = base_days[day]
        offsets.append(path.period_outdoor_temperature_c[day] - base.mean_outdoor_temperature_c)
        base_solar = base.solar_light_sum_mol_m2_day
        target_solar = path.period_solar_light_sum_mol_m2_day[day]
        scales.append(target_solar / base_solar if base_solar > 0.0 else 1.0)

    out = []
    for record in weather.records:
        day = int((record.time_s - t0) // 86400.0)
        if day < 0 or day >= len(offsets):
            out.append(record)
            continue
        changes = {}
        if record.temperature_c is not None:
            changes["temperature_c"] = record.temperature_c + offsets[day]
        for field in _IRRADIANCE_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                changes[field] = value * scales[day]
        out.append(replace(record, **changes) if changes else record)
    return WeatherDataset(records=tuple(out), site=weather.site, source_path=weather.source_path)
