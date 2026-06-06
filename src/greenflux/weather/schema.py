"""Normalized weather records for greenhouse simulations."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from bisect import bisect_right

from greenflux.systems.greenhouse_unit import GreenhouseUnitInputs


@dataclass(frozen=True)
class WeatherSiteMetadata:
    name: str | None = None
    city: str | None = None
    country: str | None = None
    latitude_deg: float | None = None
    longitude_deg: float | None = None
    elevation_m: float | None = None
    utc_offset_h: float | None = None
    source_format: str | None = None
    raw: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class WeatherRecord:
    time_s: float
    timestamp: datetime | None
    source: str
    temperature_c: float | None = None
    relative_humidity_percent: float | None = None
    pressure_pa: float | None = None
    global_horizontal_w_m2: float | None = None
    direct_normal_w_m2: float | None = None
    diffuse_horizontal_w_m2: float | None = None
    longwave_horizontal_w_m2: float | None = None
    dew_point_c: float | None = None
    wind_speed_m_s: float | None = None
    wind_direction_deg: float | None = None
    rain_mm: float | None = None

    def to_greenhouse_unit_inputs(
        self,
        *,
        outside_co2_mg_m3: float = 700.0,
        roof_opening: float = 0.0,
        screen_closure: float = 0.0,
        heating_power_w_m2: float = 0.0,
        lighting_power_w_m2: float = 0.0,
        co2_injection_mg_m2_s: float = 0.0,
        crop_water_stress: float = 1.0,
        dehumidifier_control: float = 0.0,
        fogging_control: float = 0.0,
    ) -> GreenhouseUnitInputs:
        """Convert one weather record into explicit greenhouse-unit inputs."""

        if self.temperature_c is None:
            raise ValueError("temperature_c is required to build GreenhouseUnitInputs")
        if self.relative_humidity_percent is None:
            raise ValueError("relative_humidity_percent is required to build GreenhouseUnitInputs")
        return GreenhouseUnitInputs(
            outside_temperature_k=self.temperature_c + 273.15,
            outside_relative_humidity_percent=self.relative_humidity_percent,
            outside_co2_mg_m3=outside_co2_mg_m3,
            wind_speed_m_s=self.wind_speed_m_s or 0.0,
            global_radiation_w_m2=self.global_horizontal_w_m2 or 0.0,
            roof_opening=roof_opening,
            screen_closure=screen_closure,
            heating_power_w_m2=heating_power_w_m2,
            lighting_power_w_m2=lighting_power_w_m2,
            co2_injection_mg_m2_s=co2_injection_mg_m2_s,
            crop_water_stress=crop_water_stress,
            dehumidifier_control=dehumidifier_control,
            fogging_control=fogging_control,
        )


@dataclass(frozen=True)
class WeatherDataset:
    records: tuple[WeatherRecord, ...]
    site: WeatherSiteMetadata = field(default_factory=WeatherSiteMetadata)
    source_path: str | None = None

    def __post_init__(self) -> None:
        if not self.records:
            raise ValueError("weather dataset must contain at least one record")

    @property
    def duration_s(self) -> float:
        return self.records[-1].time_s - self.records[0].time_s

    @property
    def times_s(self) -> tuple[float, ...]:
        return tuple(record.time_s for record in self.records)

    def record_at(self, time_s: float) -> WeatherRecord:
        """Return the latest measured record at or before ``time_s``."""

        times = self.times_s
        index = bisect_right(times, time_s) - 1
        if index < 0:
            return self.records[0]
        if index >= len(self.records):
            return self.records[-1]
        return self.records[index]

    def greenhouse_inputs(self, **kwargs) -> tuple[GreenhouseUnitInputs, ...]:
        return tuple(record.to_greenhouse_unit_inputs(**kwargs) for record in self.records)

    def subset(self, *, start_s: float | None = None, stop_s: float | None = None) -> "WeatherDataset":
        records = tuple(
            record
            for record in self.records
            if (start_s is None or record.time_s >= start_s) and (stop_s is None or record.time_s <= stop_s)
        )
        return WeatherDataset(records=records, site=self.site, source_path=self.source_path)


__all__ = ["WeatherDataset", "WeatherRecord", "WeatherSiteMetadata"]
