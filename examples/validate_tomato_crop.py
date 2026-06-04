"""Validate tomato crop biomass outputs from the greenhouse example."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from tomato_plots import OUTPUT_DIR, simulate_tomato


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    detail: str


def _strictly_increasing(values: Iterable[float]) -> bool:
    iterator = iter(values)
    try:
        previous = next(iterator)
    except StopIteration:
        return True
    for value in iterator:
        if value <= previous:
            return False
        previous = value
    return True


def _non_decreasing(values: Iterable[float]) -> bool:
    iterator = iter(values)
    try:
        previous = next(iterator)
    except StopIteration:
        return True
    for value in iterator:
        if value < previous - 1e-9:
            return False
        previous = value
    return True


def _metric_range(values: list[float]) -> tuple[float, float]:
    return min(values), max(values)


def validate(output_dir: Path = OUTPUT_DIR) -> tuple[list[Check], dict[str, float]]:
    records = simulate_tomato()
    if not records:
        return [Check("records", False, "simulation returned no records")], {}

    days = [record.time_s / 86400.0 for record in records]
    lai = [record.lai for record in records]
    buffer_g_m2 = [record.buffer_mg_m2 / 1000.0 for record in records]
    leaf_g_m2 = [record.leaf_mg_m2 / 1000.0 for record in records]
    stem_g_m2 = [record.stem_mg_m2 / 1000.0 for record in records]
    fruit_g_m2 = [record.fruit_mg_m2 / 1000.0 for record in records]
    harvested_kg_m2 = [record.harvested_mg_m2 / 1e6 for record in records]
    harvested_fresh_kg_m2 = [value / 0.06 for value in harvested_kg_m2]
    photo = [record.net_photosynthesis_mg_m2_s for record in records]
    harvest_rate = [record.harvest_mg_m2_s for record in records]
    co2_exchange = [record.co2_exchange_mg_m2_s for record in records]
    all_pools = buffer_g_m2 + leaf_g_m2 + stem_g_m2 + fruit_g_m2 + harvested_kg_m2

    metrics = {
        "records": float(len(records)),
        "duration_days": days[-1] - days[0],
        "lai_min": min(lai),
        "lai_max": max(lai),
        "buffer_min_g_m2": min(buffer_g_m2),
        "buffer_max_g_m2": max(buffer_g_m2),
        "leaf_final_g_m2": leaf_g_m2[-1],
        "stem_final_g_m2": stem_g_m2[-1],
        "fruit_max_g_m2": max(fruit_g_m2),
        "fruit_final_g_m2": fruit_g_m2[-1],
        "harvested_final_kg_dm_m2": harvested_kg_m2[-1],
        "harvested_final_kg_fresh_m2": harvested_fresh_kg_m2[-1],
        "photo_min_mg_m2_s": min(photo),
        "photo_max_mg_m2_s": max(photo),
        "harvest_rate_max_mg_m2_s": max(harvest_rate),
        "co2_exchange_min_mg_m2_s": min(co2_exchange),
        "co2_exchange_max_mg_m2_s": max(co2_exchange),
    }

    checks = [
        Check("record count", len(records) > 8000, f"{len(records)} rows"),
        Check("time axis", _strictly_increasing(days), f"{days[0]:.2f} to {days[-1]:.2f} d"),
        Check("non-negative biomass pools", min(all_pools) >= -1e-9, f"minimum={min(all_pools):.6g}"),
        Check("LAI bounded", 0.0 <= min(lai) and max(lai) <= 2.700001, f"{_metric_range(lai)}"),
        Check("harvest monotonic", _non_decreasing(harvested_kg_m2), f"final={harvested_kg_m2[-1]:.3f} kg DM/m2"),
        Check("active photosynthesis", max(photo) > 0.5, f"max={max(photo):.3f} mg/m2/s"),
        Check("night respiration visible", min(co2_exchange) < 0.0, f"min={min(co2_exchange):.3f} mg CO2/m2/s"),
        Check("day uptake visible", max(co2_exchange) > 0.0, f"max={max(co2_exchange):.3f} mg CO2/m2/s"),
        Check("harvest starts", max(harvest_rate) > 0.0, f"max={max(harvest_rate):.6f} mg/m2/s"),
        Check(
            "dry matter yield plausible",
            1.0 <= harvested_kg_m2[-1] <= 15.0,
            f"{harvested_kg_m2[-1]:.3f} kg DM/m2",
        ),
        Check(
            "fresh yield plausible",
            20.0 <= harvested_fresh_kg_m2[-1] <= 250.0,
            f"{harvested_fresh_kg_m2[-1]:.1f} kg fresh/m2 at 6% DM",
        ),
        Check("fruit pool bounded", 0.0 <= max(fruit_g_m2) <= 2000.0, f"max={max(fruit_g_m2):.1f} g/m2"),
    ]

    output_dir.mkdir(parents=True, exist_ok=True)
    report = output_dir / "tomato_crop_validation.md"
    with report.open("w", encoding="utf-8") as handle:
        handle.write("# Tomato crop validation\n\n")
        handle.write("## Checks\n\n")
        for check in checks:
            status = "PASS" if check.passed else "FAIL"
            handle.write(f"- {status}: {check.name} ({check.detail})\n")
        handle.write("\n## Metrics\n\n")
        for name, value in metrics.items():
            handle.write(f"- {name}: {value:.6g}\n")

    return checks, metrics


def main() -> None:
    checks, metrics = validate()
    failed = [check for check in checks if not check.passed]
    print(f"checks={len(checks)}")
    print(f"failed={len(failed)}")
    if metrics:
        print(f"harvested_kg_dm_m2={metrics['harvested_final_kg_dm_m2']:.3f}")
        print(f"harvested_kg_fresh_m2={metrics['harvested_final_kg_fresh_m2']:.1f}")
        print(f"lai_range={metrics['lai_min']:.3f}-{metrics['lai_max']:.3f}")
        print(f"fruit_max_g_m2={metrics['fruit_max_g_m2']:.1f}")
    print(f"report={(OUTPUT_DIR / 'tomato_crop_validation.md').resolve()}")
    if failed:
        for check in failed:
            print(f"FAIL {check.name}: {check.detail}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
