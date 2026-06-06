"""Generate macro crop statistics and driver-contribution outputs."""

from __future__ import annotations

import math
from pathlib import Path

from greenflux.analysis import (
    CropDriverSample,
    analyze_crop_driver_variation,
    assess_crop_macro_statistics,
    write_crop_statistics_outputs,
)


OUTPUT_DIR = Path("outputs/crop_macro_statistics")


def tomato_driver_samples(*, days: int = 60, step_minutes: float = 30.0) -> tuple[CropDriverSample, ...]:
    samples: list[CropDriverSample] = []
    step_s = step_minutes * 60.0
    count = int(days * 24 * 60 / step_minutes) + 1
    for index in range(count):
        time_s = index * step_s
        hour = (time_s / 3600.0) % 24.0
        day = time_s / 86400.0
        daylight = max(0.0, math.sin(math.pi * (hour - 6.0) / 12.0))
        cloudy_wave = 0.82 + 0.18 * math.sin(2.0 * math.pi * day / 5.0)
        par = 900.0 * daylight * cloudy_wave
        lighting = 150.0 if hour < 5.0 or hour > 20.0 else 0.0
        co2 = 680.0 + 180.0 * daylight + (80.0 if lighting else 0.0)
        temperature = 19.0 + 4.0 * daylight + (0.8 if lighting else 0.0)
        water_stress = 1.0 if day < 9.0 else 0.78
        samples.append(
            CropDriverSample(
                time_s=time_s,
                par_umol_m2_s=par + lighting,
                co2_umol_mol=co2,
                temperature_c=temperature,
                water_stress=water_stress,
            )
        )
    return tuple(samples)


def main() -> None:
    analysis = analyze_crop_driver_variation(
        tomato_driver_samples(),
        target="harvested_fresh_kg_m2",
    )
    assessment = assess_crop_macro_statistics(analysis.baseline.statistics)
    json_path, report_path, csv_path = write_crop_statistics_outputs(analysis, OUTPUT_DIR)
    print(f"accepted={assessment.accepted}")
    print(f"target={analysis.target}")
    print(f"net_photosynthesis_kg_m2={analysis.baseline.statistics.net_photosynthesis_kg_m2:.4g}")
    print(f"harvested_fresh_kg_m2={analysis.baseline.statistics.harvested_fresh_kg_m2:.4g}")
    print(f"top_driver={analysis.ranked_variations[0].driver}")
    print(f"json={json_path}")
    print(f"report={report_path}")
    print(f"csv={csv_path}")


if __name__ == "__main__":
    main()
