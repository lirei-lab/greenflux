"""Run the traceable Python version of ``Greenhouses.Examples.Greenhouse_1``."""

from __future__ import annotations

from pathlib import Path

from greenflux.systems.greenhouse_1 import (
    simulate_greenhouse_1_full,
    write_greenhouse_1_full_csv,
    write_greenhouse_1_full_report,
)


OUTPUT_DIR = Path("outputs/greenhouse_1_full")


def main() -> None:
    result = simulate_greenhouse_1_full()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    csv_path = write_greenhouse_1_full_csv(result, OUTPUT_DIR / "timeseries.csv")
    report_path = write_greenhouse_1_full_report(result, OUTPUT_DIR / "report.md")
    final = result.final_record
    print(f"records={len(result.records)}")
    print(f"components={len(result.components)}")
    print(f"final_lai={final.lai:.3f}")
    print(f"heating_kwh_m2={final.e_th_tot_kwh_m2:.2f}")
    print(f"lighting_kwh_m2={final.e_el_tot_kwh_m2:.2f}")
    print(f"harvested_kg_dm_m2={final.dm_harvest_mg_m2 / 1e6:.3f}")
    print(f"issues={len(result.validation_issues)}")
    print(f"csv={csv_path.resolve()}")
    print(f"report={report_path.resolve()}")


if __name__ == "__main__":
    main()
