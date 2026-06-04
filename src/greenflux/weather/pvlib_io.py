"""pvlib-backed EPW and TMY weather loaders."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from greenflux.weather.schema import WeatherDataset, WeatherRecord, WeatherSiteMetadata


def load_epw(path: str | Path, *, coerce_year: int | None = None, source_name: str | None = None) -> WeatherDataset:
    """Load an EnergyPlus EPW file through ``pvlib.iotools.read_epw``."""

    iotools = _require_pvlib_iotools()
    data, metadata = iotools.read_epw(str(path), coerce_year=coerce_year)
    return dataframe_to_weather_dataset(
        data,
        metadata=metadata,
        source=source_name or "epw",
        source_format="epw",
        source_path=str(path),
    )


def load_tmy3(
    path: str | Path,
    *,
    coerce_year: int | None = None,
    recolumn: bool = True,
    source_name: str | None = None,
) -> WeatherDataset:
    """Load a TMY3 file through ``pvlib.iotools.read_tmy3``."""

    iotools = _require_pvlib_iotools()
    data, metadata = iotools.read_tmy3(str(path), coerce_year=coerce_year, recolumn=recolumn)
    return dataframe_to_weather_dataset(
        data,
        metadata=metadata,
        source=source_name or "tmy3",
        source_format="tmy3",
        source_path=str(path),
    )


def load_weather_file(
    path: str | Path,
    *,
    file_type: str | None = None,
    coerce_year: int | None = None,
) -> WeatherDataset:
    """Load an EPW or TMY3 weather file.

    ``file_type`` may be ``"epw"`` or ``"tmy3"``. When omitted, ``.epw`` files
    are treated as EPW and all other files are treated as TMY3.
    """

    weather_path = Path(path)
    kind = (file_type or ("epw" if weather_path.suffix.lower() == ".epw" else "tmy3")).lower()
    if kind == "epw":
        return load_epw(weather_path, coerce_year=coerce_year)
    if kind in {"tmy", "tmy3"}:
        return load_tmy3(weather_path, coerce_year=coerce_year)
    raise ValueError("file_type must be epw or tmy3")


def dataframe_to_weather_dataset(
    data,
    *,
    metadata: Mapping[str, Any] | None = None,
    source: str,
    source_format: str,
    source_path: str | None = None,
) -> WeatherDataset:
    """Normalize a pvlib-like dataframe into ``WeatherDataset``.

    The function intentionally uses only ``iterrows`` and ``index`` so tests can
    exercise it without pandas while real pvlib dataframes work as expected.
    """

    rows = tuple(data.iterrows())
    if not rows:
        raise ValueError("weather dataframe must contain at least one row")
    first_timestamp = _timestamp_from_index(rows[0][0])
    records = tuple(
        _row_to_record(
            index=index,
            row=row,
            first_timestamp=first_timestamp,
            fallback_index=position,
            source=source,
        )
        for position, (index, row) in enumerate(rows)
    )
    return WeatherDataset(
        records=records,
        site=_site_metadata(metadata or {}, source_format=source_format),
        source_path=source_path,
    )


def _row_to_record(*, index, row, first_timestamp: datetime | None, fallback_index: int, source: str) -> WeatherRecord:
    timestamp = _timestamp_from_index(index)
    if timestamp is not None and first_timestamp is not None:
        time_s = (timestamp - first_timestamp).total_seconds()
    else:
        time_s = float(fallback_index * 3600.0)
    return WeatherRecord(
        time_s=time_s,
        timestamp=timestamp,
        source=source,
        temperature_c=_value(row, "temp_air", "DryBulb"),
        relative_humidity_percent=_value(row, "relative_humidity", "RHum"),
        pressure_pa=_value(row, "atmospheric_pressure", "pressure", "Pressure"),
        global_horizontal_w_m2=_value(row, "ghi", "GHI"),
        direct_normal_w_m2=_value(row, "dni", "DNI"),
        diffuse_horizontal_w_m2=_value(row, "dhi", "DHI"),
        longwave_horizontal_w_m2=_value(row, "ghi_infrared", "HIR", "Infrared"),
        dew_point_c=_value(row, "temp_dew", "DewPoint"),
        wind_speed_m_s=_value(row, "wind_speed", "Wspd"),
        wind_direction_deg=_value(row, "wind_direction", "Wdir"),
        rain_mm=_value(row, "rain", "Liquid Precipitation Depth"),
    )


def _site_metadata(metadata: Mapping[str, Any], *, source_format: str) -> WeatherSiteMetadata:
    return WeatherSiteMetadata(
        name=_string(metadata, "loc", "Name", "name"),
        city=_string(metadata, "city", "City"),
        country=_string(metadata, "country", "Country"),
        latitude_deg=_number(metadata, "latitude", "Latitude"),
        longitude_deg=_number(metadata, "longitude", "Longitude"),
        elevation_m=_number(metadata, "altitude", "elevation", "Elevation"),
        utc_offset_h=_number(metadata, "TZ", "timezone", "Time Zone"),
        source_format=source_format,
        raw=dict(metadata),
    )


def _timestamp_from_index(index) -> datetime | None:
    if isinstance(index, datetime):
        return index.replace(tzinfo=None)
    to_pydatetime = getattr(index, "to_pydatetime", None)
    if callable(to_pydatetime):
        converted = to_pydatetime()
        if isinstance(converted, datetime):
            return converted.replace(tzinfo=None)
    return None


def _value(row, *names: str) -> float | None:
    for name in names:
        try:
            value = row[name]
        except (KeyError, TypeError):
            continue
        parsed = _number_value(value)
        if parsed is not None:
            return parsed
    return None


def _number(mapping: Mapping[str, Any], *names: str) -> float | None:
    for name in names:
        if name in mapping:
            parsed = _number_value(mapping[name])
            if parsed is not None:
                return parsed
    return None


def _number_value(value) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:
        return None
    return number


def _string(mapping: Mapping[str, Any], *names: str) -> str | None:
    for name in names:
        value = mapping.get(name)
        if value is not None and str(value):
            return str(value)
    return None


def _require_pvlib_iotools():
    try:
        from pvlib import iotools
    except ModuleNotFoundError as exc:
        raise ModuleNotFoundError("Install greenflux[solar] to load EPW/TMY weather files with pvlib") from exc
    return iotools


__all__ = [
    "dataframe_to_weather_dataset",
    "load_epw",
    "load_tmy3",
    "load_weather_file",
]
