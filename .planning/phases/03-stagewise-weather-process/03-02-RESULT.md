# Plan 03-02 Result

**Status**: Complete

## Files

- `examples/calibrate_weather_process.py` — exact-instance calibration and spread report.
- `outputs/planning/weather_process.json` — deterministic tracked calibration artifact.
- `.gitignore` — append-only allow-list entry for the artifact.

## Verification

- Declared checks run/passed/failed: 29/29/0.
- Coordinator rerun: 31 tests and 8 subtests passed.
- Consecutive artifact generations were byte-identical.
- SHA-256: `4a9996b6e8f6f72c681d510b0dd6e3aa680d07fb700a3b55e6f107d60510fe04`.
- No changes under `src/`, `tests/`, `studies/`, or `docs/`.

## Results

- Stagewise-only HDD CV floor: 0.050855236765493333 versus target 0.047; exceeds target.
- Calibrated season sigma: 0.3509521484375 C; achieved season-only CV 0.04696815585421061.
- Season shares at days 0/14/28/56: 0.453890, 0.405572, 0.335378, 0.201916.
- All four additivity controls passed.

## Decisions

- Calibrated the season component, because the declared target is interannual dispersion.
- Preserved the stagewise-floor finding and reported a Phase 5 sensitivity range.
- Used the complete study sampler configuration, including solar parameters that affect fixed-seed RNG consumption.

## Issues

- A final lineage audit found neutral solar parameters in an early draft. Corrected before acceptance and all checks rerun.

## Errors

None.
