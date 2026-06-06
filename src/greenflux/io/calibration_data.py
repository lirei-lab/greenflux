"""Load measured greenhouse calibration datasets."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable


AGC_TEAMS: tuple[str, ...] = ("AICU", "Automatoes", "Digilog", "IUACAAS", "Reference", "TheAutomators")
GREENLIGHT_INSTALLATIONS: tuple[str, ...] = ("HPS", "LED")


@dataclass(frozen=True)
class DatasetTableSummary:
    path: Path
    row_count: int
    column_count: int
    columns: tuple[str, ...]


@dataclass(frozen=True)
class CalibrationClimateRecord:
    time_s: float
    timestamp: datetime | None
    source: str
    outside_temperature_c: float | None = None
    outside_relative_humidity_percent: float | None = None
    global_radiation_w_m2: float | None = None
    par_umol_m2_s: float | None = None
    indoor_par_umol_m2_s: float | None = None
    wind_speed_m_s: float | None = None
    rain: float | None = None
    indoor_temperature_c: float | None = None
    indoor_relative_humidity_percent: float | None = None
    indoor_vapour_deficit_g_m3: float | None = None
    indoor_co2_ppm: float | None = None
    lighting_percent: float | None = None
    energy_screen_percent: float | None = None
    blackout_screen_percent: float | None = None
    vent_lee_percent: float | None = None
    vent_wind_percent: float | None = None
    pipe_grow_temperature_c: float | None = None
    pipe_low_temperature_c: float | None = None
    co2_injection: float | None = None


@dataclass(frozen=True)
class AGCProductionRecord:
    time_s: float
    timestamp: datetime
    source: str
    fresh_yield_kg_m2: float
    class_a_fruit_count: float | None = None
    class_a_fruit_weight_g: float | None = None
    class_b_fruit_count: float | None = None
    class_b_fruit_weight_g: float | None = None


@dataclass(frozen=True)
class AGCCropObservationRecord:
    time_s: float
    timestamp: datetime
    source: str
    stem_elongation_cm: float | None = None
    stem_thickness_mm: float | None = None
    cumulative_trusses: float | None = None
    stem_density_m2: float | None = None
    plant_density_m2: float | None = None


@dataclass(frozen=True)
class AGCTomQualityRecord:
    time_s: float
    timestamp: datetime
    source: str
    fruit_weight_g: float | None = None
    dry_matter_content_percent: float | None = None
    total_soluble_solids_brix: float | None = None


@dataclass(frozen=True)
class AGCResourceRecord:
    time_s: float
    timestamp: datetime
    source: str
    heat_kwh_m2: float | None = None
    electricity_high_kwh_m2: float | None = None
    electricity_low_kwh_m2: float | None = None
    co2_kg_m2: float | None = None
    irrigation_l_m2: float | None = None
    drain_l_m2: float | None = None


def summarize_csv(path: str | Path, *, has_header: bool = True, encoding: str = "utf-8-sig") -> DatasetTableSummary:
    csv_path = Path(path)
    with csv_path.open("r", encoding=encoding, newline="") as handle:
        reader = csv.reader(handle)
        rows = list(reader)
    if not rows:
        return DatasetTableSummary(path=csv_path, row_count=0, column_count=0, columns=())
    if has_header:
        columns = tuple(_clean_header(column) for column in rows[0])
        row_count = len(rows) - 1
    else:
        columns = tuple(f"column_{index + 1}" for index in range(len(rows[0])))
        row_count = len(rows)
    return DatasetTableSummary(path=csv_path, row_count=row_count, column_count=len(columns), columns=columns)


def load_agc_climate_records(
    root: str | Path = "data/raw/agc_2019",
    *,
    team: str = "Reference",
    limit: int | None = None,
) -> tuple[CalibrationClimateRecord, ...]:
    """Load joined AGC outdoor and greenhouse-climate records for one team."""

    if team not in AGC_TEAMS:
        raise ValueError(f"team must be one of {', '.join(AGC_TEAMS)}")
    root_path = Path(root)
    weather_rows = _read_dict_rows(root_path / "Weather" / "Weather.csv")
    climate_rows = _read_dict_rows(root_path / team / "GreenhouseClimate.csv")
    rows = zip(weather_rows, climate_rows)
    if limit is not None:
        rows = _take(rows, limit)

    records: list[CalibrationClimateRecord] = []
    first_time: float | None = None
    for weather, climate in rows:
        time_days = _parse_float(weather["time"])
        if first_time is None:
            first_time = time_days
        timestamp = _excel_day_to_datetime(time_days)
        records.append(
            CalibrationClimateRecord(
                time_s=(time_days - first_time) * 86400.0,
                timestamp=timestamp,
                source=f"agc_2019:{team}",
                outside_temperature_c=_parse_optional_float(weather.get("Tout")),
                outside_relative_humidity_percent=_parse_optional_float(weather.get("Rhout")),
                global_radiation_w_m2=_parse_optional_float(weather.get("Iglob")),
                par_umol_m2_s=_parse_optional_float(weather.get("PARout")),
                indoor_par_umol_m2_s=_parse_optional_float(climate.get("Tot_PAR")),
                wind_speed_m_s=_parse_optional_float(weather.get("Windsp")),
                rain=_parse_optional_float(weather.get("Rain")),
                indoor_temperature_c=_parse_optional_float(climate.get("Tair")),
                indoor_relative_humidity_percent=_parse_optional_float(climate.get("Rhair")),
                indoor_vapour_deficit_g_m3=_parse_optional_float(climate.get("HumDef")),
                indoor_co2_ppm=_parse_optional_float(climate.get("CO2air")),
                lighting_percent=_parse_optional_float(climate.get("AssimLight")),
                energy_screen_percent=_parse_optional_float(climate.get("EnScr")),
                blackout_screen_percent=_parse_optional_float(climate.get("BlackScr")),
                vent_lee_percent=_parse_optional_float(climate.get("VentLee")),
                vent_wind_percent=_parse_optional_float(climate.get("Ventwind")),
                pipe_grow_temperature_c=_parse_optional_float(climate.get("PipeGrow")),
                pipe_low_temperature_c=_parse_optional_float(climate.get("PipeLow")),
                co2_injection=_parse_optional_float(climate.get("co2_dos")),
            )
        )
    return tuple(records)


def load_agc_crop_observation_records(
    root: str | Path = "data/raw/agc_2019",
    *,
    team: str = "Reference",
    reference_time: datetime | None = None,
) -> tuple[AGCCropObservationRecord, ...]:
    """Load AGC crop observations including plant density."""

    if team not in AGC_TEAMS:
        raise ValueError(f"team must be one of {', '.join(AGC_TEAMS)}")
    rows = _read_dict_rows(Path(root) / team / "CropParameters.csv")
    if not rows:
        return ()
    first_timestamp = reference_time or _excel_day_to_datetime(_parse_float(rows[0]["Time"]))
    records: list[AGCCropObservationRecord] = []
    for row in rows:
        timestamp = _excel_day_to_datetime(_parse_float(row["Time"]))
        records.append(
            AGCCropObservationRecord(
                time_s=(timestamp - first_timestamp).total_seconds(),
                timestamp=timestamp,
                source=f"agc_2019:{team}",
                stem_elongation_cm=_parse_optional_float(row.get("Stem_elong")),
                stem_thickness_mm=_parse_optional_float(row.get("Stem_thick")),
                cumulative_trusses=_parse_optional_float(row.get("Cum_trusses")),
                stem_density_m2=_parse_optional_float(row.get("stem_dens")),
                plant_density_m2=_parse_optional_float(row.get("plant_dens")),
            )
        )
    return tuple(records)


def load_agc_production_records(
    root: str | Path = "data/raw/agc_2019",
    *,
    team: str = "Reference",
    reference_time: datetime | None = None,
) -> tuple[AGCProductionRecord, ...]:
    """Load AGC production records with fresh yield per square metre."""

    if team not in AGC_TEAMS:
        raise ValueError(f"team must be one of {', '.join(AGC_TEAMS)}")
    rows = _read_dict_rows(Path(root) / team / "Production.csv")
    if not rows:
        return ()
    first_timestamp = reference_time or _excel_day_to_datetime(_parse_float(rows[0]["time"]))
    records: list[AGCProductionRecord] = []
    for row in rows:
        timestamp = _excel_day_to_datetime(_parse_float(row["time"]))
        prod_a = _parse_optional_float(row.get("ProdA")) or 0.0
        prod_b = _parse_optional_float(row.get("ProdB")) or 0.0
        records.append(
            AGCProductionRecord(
                time_s=(timestamp - first_timestamp).total_seconds(),
                timestamp=timestamp,
                source=f"agc_2019:{team}",
                fresh_yield_kg_m2=max(0.0, prod_a + prod_b),
                class_a_fruit_count=_parse_optional_float(row.get("Nr_fruits_ClassA")),
                class_a_fruit_weight_g=_parse_optional_float(row.get("Weight_fruits_ClassA")),
                class_b_fruit_count=_parse_optional_float(row.get("Nr_fruits_ClassB")),
                class_b_fruit_weight_g=_parse_optional_float(row.get("Weight_fruits_ClassB")),
            )
        )
    return tuple(records)


def load_agc_tom_quality_records(
    root: str | Path = "data/raw/agc_2019",
    *,
    team: str = "Reference",
    reference_time: datetime | None = None,
) -> tuple[AGCTomQualityRecord, ...]:
    """Load AGC tomato quality records including fruit dry-matter content."""

    if team not in AGC_TEAMS:
        raise ValueError(f"team must be one of {', '.join(AGC_TEAMS)}")
    rows = _read_dict_rows(Path(root) / team / "TomQuality.csv")
    if not rows:
        return ()
    first_timestamp = reference_time or _excel_day_to_datetime(_parse_float(rows[0]["time"]))
    records: list[AGCTomQualityRecord] = []
    for row in rows:
        timestamp = _excel_day_to_datetime(_parse_float(row["time"]))
        records.append(
            AGCTomQualityRecord(
                time_s=(timestamp - first_timestamp).total_seconds(),
                timestamp=timestamp,
                source=f"agc_2019:{team}",
                fruit_weight_g=_parse_optional_float(row.get("Weight") or row.get("WeightDMC_fruit")),
                dry_matter_content_percent=_parse_optional_float(row.get("DMC_fruit") or row.get("extra_1")),
                total_soluble_solids_brix=_parse_optional_float(row.get("TSS")),
            )
        )
    return tuple(records)


def load_agc_resource_records(
    root: str | Path = "data/raw/agc_2019",
    *,
    team: str = "Reference",
    reference_time: datetime | None = None,
) -> tuple[AGCResourceRecord, ...]:
    """Load AGC daily resource records for heat, electricity, CO2 and water."""

    if team not in AGC_TEAMS:
        raise ValueError(f"team must be one of {', '.join(AGC_TEAMS)}")
    rows = _read_dict_rows(Path(root) / team / "Resources.csv")
    if not rows:
        return ()
    first_timestamp = reference_time or _excel_day_to_datetime(_parse_float(rows[0]["Time"]))
    records: list[AGCResourceRecord] = []
    for row in rows:
        timestamp = _excel_day_to_datetime(_parse_float(row["Time"]))
        records.append(
            AGCResourceRecord(
                time_s=(timestamp - first_timestamp).total_seconds(),
                timestamp=timestamp,
                source=f"agc_2019:{team}",
                heat_kwh_m2=_parse_optional_float(row.get("Heat_cons")),
                electricity_high_kwh_m2=_parse_optional_float(row.get("ElecHigh")),
                electricity_low_kwh_m2=_parse_optional_float(row.get("ElecLow")),
                co2_kg_m2=_parse_optional_float(row.get("CO2_cons")),
                irrigation_l_m2=_parse_optional_float(row.get("Irr")),
                drain_l_m2=_parse_optional_float(row.get("Drain")),
            )
        )
    return tuple(records)


def load_greenlight_raw_records(
    root: str | Path = "data/raw/greenlight_led_hps",
    *,
    installation: str = "HPS",
    limit: int | None = None,
) -> tuple[CalibrationClimateRecord, ...]:
    """Load joined GreenLight raw weather and compartment records."""

    installation_key = installation.upper()
    if installation_key not in GREENLIGHT_INSTALLATIONS:
        raise ValueError(f"installation must be one of {', '.join(GREENLIGHT_INSTALLATIONS)}")
    root_path = Path(root)
    weather_rows = _read_dict_rows(root_path / "Raw data" / "Weather raw.csv")
    greenhouse_rows = _read_dict_rows(root_path / "Raw data" / f"{installation_key} raw.csv")
    weather_by_time = {_parse_greenlight_timestamp(row["Local time"]): row for row in weather_rows}
    paired_rows = (
        (timestamp, weather_by_time[timestamp], row)
        for row in greenhouse_rows
        for timestamp in (_parse_greenlight_timestamp(row["Local time"]),)
        if timestamp in weather_by_time
    )
    if limit is not None:
        paired_rows = _take(paired_rows, limit)

    records: list[CalibrationClimateRecord] = []
    first_timestamp: datetime | None = None
    for timestamp, weather, greenhouse in paired_rows:
        if first_timestamp is None:
            first_timestamp = timestamp
        records.append(
            CalibrationClimateRecord(
                time_s=(timestamp - first_timestamp).total_seconds(),
                timestamp=timestamp,
                source=f"greenlight:{installation_key}",
                outside_temperature_c=_parse_optional_float(weather.get("Outdoor temperature (C)")),
                outside_relative_humidity_percent=_parse_optional_float(weather.get("Outdoor relative humidity (%)")),
                global_radiation_w_m2=_parse_optional_float(weather.get("Global radiation (W/m2)")),
                wind_speed_m_s=_parse_optional_float(weather.get("Wind speed (m/s)")),
                rain=_parse_optional_float(weather.get("Rain (1=raining, 0=dry)")),
                indoor_temperature_c=_parse_optional_float(greenhouse.get("Indoor temperature (C)")),
                indoor_relative_humidity_percent=_parse_optional_float(greenhouse.get("Indoor relative humidity (%)")),
                indoor_vapour_deficit_g_m3=_parse_optional_float(greenhouse.get("Indoor vapor pressure deficit (g/m3)")),
                indoor_co2_ppm=_parse_optional_float(greenhouse.get("Indoor CO2 concentration (ppm)")),
                lighting_percent=_parse_optional_float(greenhouse.get("Lighting on or off (%)")),
                energy_screen_percent=_parse_optional_float(greenhouse.get("Energy screen position (%)")),
                blackout_screen_percent=_parse_optional_float(
                    greenhouse.get("Blackout screen position (%)") or greenhouse.get("Black out screen position (%)")
                ),
                vent_lee_percent=_parse_optional_float(greenhouse.get("Lee side ventilation opening (%)")),
                vent_wind_percent=_parse_optional_float(greenhouse.get("Wind side ventilation opening (%)")),
                pipe_grow_temperature_c=_parse_optional_float(greenhouse.get("Grow pipe temperature (C)")),
                pipe_low_temperature_c=_parse_optional_float(greenhouse.get("Pipe rail temperature (C)")),
                co2_injection=_parse_optional_float(greenhouse.get("CO2 injection: (1=on, 2=off)")),
            )
        )
    return tuple(records)


def _read_dict_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        rows: list[dict[str, str]] = []
        for row in reader:
            cleaned = {_clean_header(key): value for key, value in row.items() if key is not None}
            extras = row.get(None)
            if extras:
                for index, value in enumerate(extras, start=1):
                    cleaned[f"extra_{index}"] = value
            if any(value.strip() for value in cleaned.values() if value is not None):
                rows.append(cleaned)
        return rows


def _clean_header(value: str | None) -> str:
    if value is None:
        return ""
    cleaned = value.strip()
    if cleaned.startswith("%"):
        cleaned = cleaned[1:]
    return cleaned.replace("\t", "").replace("°", "").replace("²", "2").replace("^{-2}", "-2").replace("m−2", "m-2")


def _parse_float(value: str | float | int | None) -> float:
    parsed = _parse_optional_float(value)
    if parsed is None:
        raise ValueError("expected a finite float")
    return parsed


def _parse_optional_float(value: str | float | int | None) -> float | None:
    if value is None:
        return None
    if isinstance(value, (float, int)):
        return float(value)
    cleaned = value.strip().replace("\ufeff", "")
    if not cleaned or cleaned.lower() == "nan":
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _excel_day_to_datetime(value: float) -> datetime:
    return datetime(1899, 12, 30) + timedelta(days=value)


def _parse_greenlight_timestamp(value: str) -> datetime:
    return datetime.strptime(value.strip(), "%d.%m.%y %H:%M")


def _take(iterable: Iterable, limit: int):
    if limit < 0:
        raise ValueError("limit must be non-negative")
    for index, item in enumerate(iterable):
        if index >= limit:
            break
        yield item


__all__ = [
    "AGC_TEAMS",
    "AGCProductionRecord",
    "AGCResourceRecord",
    "AGCCropObservationRecord",
    "AGCTomQualityRecord",
    "GREENLIGHT_INSTALLATIONS",
    "CalibrationClimateRecord",
    "DatasetTableSummary",
    "load_agc_climate_records",
    "load_agc_crop_observation_records",
    "load_agc_production_records",
    "load_agc_resource_records",
    "load_agc_tom_quality_records",
    "load_greenlight_raw_records",
    "summarize_csv",
]
