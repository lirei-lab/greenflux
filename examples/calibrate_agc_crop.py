"""Calibrate tomato crop parameters against AGC production records."""

from __future__ import annotations

import argparse
from pathlib import Path

from greenflux.analysis.crop_calibration import calibrate_agc_tomato_crop, write_crop_calibration_outputs
from greenflux.io.calibration_data import (
    load_agc_climate_records,
    load_agc_crop_observation_records,
    load_agc_production_records,
    load_agc_tom_quality_records,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--team", default="Reference")
    parser.add_argument("--data-root", default="data/raw/agc_2019")
    parser.add_argument("--days", type=float, default=100.0)
    parser.add_argument("--crop-dt-s", type=float, default=3600.0)
    parser.add_argument("--output-dir", default=None)
    args = parser.parse_args()

    climate = load_agc_climate_records(args.data_root, team=args.team)
    climate = tuple(record for record in climate if record.time_s <= args.days * 86400.0)
    if not climate or climate[0].timestamp is None:
        raise ValueError("AGC climate records need timestamps for production alignment")
    production = load_agc_production_records(args.data_root, team=args.team, reference_time=climate[0].timestamp)
    crop_observations = load_agc_crop_observation_records(args.data_root, team=args.team, reference_time=climate[0].timestamp)
    quality = load_agc_tom_quality_records(args.data_root, team=args.team, reference_time=climate[0].timestamp)
    result = calibrate_agc_tomato_crop(
        climate,
        production,
        crop_observation_records=crop_observations,
        quality_records=quality,
        climate_step_s=args.crop_dt_s,
        candidate_lai_max=(2.7, 3.0),
        candidate_photosynthesis_multipliers=(0.2, 0.3, 0.4, 0.5, 0.6),
        candidate_fruit_growth_multipliers=(0.5, 0.75, 1.0),
        candidate_harvest_time_constant_days=(14.0, 21.0, 28.0),
    )
    output_dir = Path(args.output_dir or f"outputs/calibration/agc_{args.team.lower()}_crop")
    parameters_path, report_path, csv_path = write_crop_calibration_outputs(result, output_dir)

    print(f"team={args.team}")
    print(f"score_rmse_fresh_yield_kg_m2={result.score:.4g}")
    print(f"valid_climate_record_count={result.valid_climate_record_count}")
    print(f"production_record_count={result.production_record_count}")
    print(f"crop_observation_record_count={result.crop_observation_record_count}")
    print(f"quality_record_count={result.quality_record_count}")
    print(f"lai_max={result.parameters.lai_max:.3g}")
    print(f"photosynthesis_multiplier={result.parameters.photosynthesis_multiplier:.3g}")
    print(f"fruit_growth_multiplier={result.parameters.fruit_growth_multiplier:.3g}")
    print(f"harvest_time_constant_days={result.parameters.harvest_time_constant_days:.3g}")
    print(f"dry_matter_fraction={result.parameters.dry_matter_fraction:.3g}")
    print(f"parameters_json={parameters_path}")
    print(f"report={report_path}")
    print(f"timeseries_csv={csv_path}")


if __name__ == "__main__":
    main()
