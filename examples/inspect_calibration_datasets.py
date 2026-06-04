"""Inspect downloaded AGC and GreenLight calibration datasets."""

from __future__ import annotations

import argparse
from collections.abc import Iterable
from pathlib import Path
from statistics import mean

from greenflux.io.calibration_data import (
    CalibrationClimateRecord,
    load_agc_climate_records,
    load_greenlight_raw_records,
    summarize_csv,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agc-root", default="data/raw/agc_2019")
    parser.add_argument("--greenlight-root", default="data/raw/greenlight_led_hps")
    parser.add_argument("--limit", type=int, default=2000)
    parser.add_argument("--output", default="outputs/calibration/dataset_preview.md")
    args = parser.parse_args()

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    report = build_report(Path(args.agc_root), Path(args.greenlight_root), limit=args.limit)
    output_path.write_text(report, encoding="utf-8")
    print(output_path)


def build_report(agc_root: Path, greenlight_root: Path, *, limit: int = 2000) -> str:
    agc_records = load_agc_climate_records(agc_root, team="Reference", limit=limit)
    hps_records = load_greenlight_raw_records(greenlight_root, installation="HPS", limit=limit)
    led_records = load_greenlight_raw_records(greenlight_root, installation="LED", limit=limit)

    lines = [
        "# Calibration Dataset Preview",
        "",
        "## Tables",
        "",
        _summary_line(summarize_csv(agc_root / "Weather" / "Weather.csv")),
        _summary_line(summarize_csv(agc_root / "Reference" / "GreenhouseClimate.csv")),
        _summary_line(summarize_csv(agc_root / "Reference" / "Resources.csv")),
        _summary_line(summarize_csv(greenlight_root / "Raw data" / "Weather raw.csv")),
        _summary_line(summarize_csv(greenlight_root / "Raw data" / "HPS raw.csv")),
        _summary_line(summarize_csv(greenlight_root / "Raw data" / "LED raw.csv")),
        _summary_line(summarize_csv(greenlight_root / "Processed data" / "dataHPS.csv", has_header=False)),
        _summary_line(summarize_csv(greenlight_root / "Processed data" / "dataLED.csv", has_header=False)),
        "",
        "## Climate Preview",
        "",
        _records_section("AGC Reference", agc_records),
        "",
        _records_section("GreenLight HPS", hps_records),
        "",
        _records_section("GreenLight LED", led_records),
        "",
        "## First Loader Recommendation",
        "",
        "- Use AGC `Reference/GreenhouseClimate.csv` plus `Weather/Weather.csv` for full-system calibration.",
        "- Use GreenLight raw HPS/LED files for lighting and climate-control validation because those files have readable headers.",
        "- Use GreenLight processed files after assigning README-defined column names.",
    ]
    return "\n".join(lines) + "\n"


def _summary_line(summary) -> str:
    return f"- `{summary.path}`: {summary.row_count} rows, {summary.column_count} columns"


def _records_section(title: str, records: tuple[CalibrationClimateRecord, ...]) -> str:
    variables = (
        "outside_temperature_c",
        "outside_relative_humidity_percent",
        "global_radiation_w_m2",
        "wind_speed_m_s",
        "indoor_temperature_c",
        "indoor_relative_humidity_percent",
        "indoor_co2_ppm",
        "lighting_percent",
        "energy_screen_percent",
        "vent_lee_percent",
        "vent_wind_percent",
    )
    lines = [f"### {title}", "", f"Loaded preview rows: {len(records)}", "", "| Variable | Min | Mean | Max |", "| --- | ---: | ---: | ---: |"]
    for variable in variables:
        stats = _stats(getattr(record, variable) for record in records)
        if stats is None:
            continue
        lines.append(f"| `{variable}` | {stats[0]:.3g} | {stats[1]:.3g} | {stats[2]:.3g} |")
    first = records[0] if records else None
    if first is not None:
        lines.extend(
            [
                "",
                f"First timestamp: `{first.timestamp}`",
                f"First time_s: `{first.time_s:.1f}`",
            ]
        )
    warnings = _plausibility_warnings(records)
    if warnings:
        lines.extend(["", "Plausibility warnings:"])
        lines.extend(f"- {warning}" for warning in warnings)
    return "\n".join(lines)


def _stats(values: Iterable[float | None]) -> tuple[float, float, float] | None:
    finite = [value for value in values if value is not None]
    if not finite:
        return None
    return min(finite), mean(finite), max(finite)


def _plausibility_warnings(records: tuple[CalibrationClimateRecord, ...]) -> tuple[str, ...]:
    checks = (
        ("outside_temperature_c", -30.0, 60.0),
        ("outside_relative_humidity_percent", 0.0, 100.0),
        ("global_radiation_w_m2", 0.0, 1300.0),
        ("wind_speed_m_s", 0.0, 40.0),
        ("indoor_temperature_c", 0.0, 60.0),
        ("indoor_relative_humidity_percent", 0.0, 100.0),
        ("indoor_co2_ppm", 250.0, 2000.0),
        ("lighting_percent", 0.0, 100.0),
        ("energy_screen_percent", 0.0, 100.0),
        ("blackout_screen_percent", 0.0, 100.0),
        ("vent_lee_percent", 0.0, 100.0),
        ("vent_wind_percent", 0.0, 100.0),
    )
    warnings: list[str] = []
    for variable, lower, upper in checks:
        values = [getattr(record, variable) for record in records]
        finite = [value for value in values if value is not None]
        bad = [value for value in finite if value < lower or value > upper]
        if bad:
            warnings.append(f"`{variable}` has {len(bad)} values outside [{lower:g}, {upper:g}], range=({min(bad):.3g}, {max(bad):.3g})")
    return tuple(warnings)


if __name__ == "__main__":
    main()
