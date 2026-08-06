# Plan 03-02 Summary: Weather-process calibration and spread attribution

## Result

**Status**: Complete  
**Wave**: 2  
**Agent**: data-analytics-engineer  
**Completed**: 2026-08-06

## Agent Selection Rationale

| Candidate | Semantic | Heuristic | Memory | Total | Source |
|-----------|----------|-----------|--------|-------|--------|
| data-analytics-engineer | strong | statistical lineage and reproducibility | 0 | high | plan assignment |
| testing-qa-verification-specialist | strong | release-control role | 0 | high | mandatory QA role |

- **Task type detected**: statistical analysis, calibration, quality testing
- **Confidence**: HIGH
- **Adapter**: codex-cli
- **Model tier**: execution

## Completed Tasks

- Built the exact 112-day study instance and a seven-point season-sigma spread table.
- Calibrated the season component to the declared interannual HDD-CV target.
- Measured season share at four replan dates with an additivity control.
- Persisted a deterministic JSON artifact with seven caveats and the complete Phase 5 handoff.
- Added the artifact to the existing outputs allow-list without exposing sibling scratch files.

## Files Modified

- `examples/calibrate_weather_process.py` — calibration/report script with measured RESULT docstring.
- `outputs/planning/weather_process.json` — tracked calibrated artifact.
- `.gitignore` — append-only negation for the artifact.

## Verification Results

- Agent: 29/29 declared checks passed.
- Coordinator: deterministic regeneration preserved SHA-256 `4a9996b6e8f6f72c681d510b0dd6e3aa680d07fb700a3b55e6f107d60510fe04`.
- Coordinator: 31 tests and 8 subtests passed.
- Artifact status `CALIBRATED`; seven caveats; all four attribution controls passed.
- No changes under `src/`, `tests/`, `studies/`, or `docs/`.

## Verification Commands

| Command | Exit Code | Result |
|---------|-----------|--------|
| `.venv/bin/python examples/calibrate_weather_process.py` | 0 | CALIBRATED |
| deterministic second generation | 0 | Byte-identical; SHA-256 `4a9996b6…` |
| `.venv/bin/python -m pytest tests/test_weather_process.py tests/test_planning_scenarios.py tests/test_examples.py -q` | 0 | 31 passed, 8 subtests passed |
| artifact schema/control assertions | 0 | PASS |
| `git check-ignore` selective allow-list checks | 0 | PASS |

## Spread Table

| Season sigma C | Mean HDD | CV total | CV season-only | CV stagewise-only |
|---:|---:|---:|---:|---:|
| 0.00 | 627.860 | 0.050855 | 0.000000 | 0.050855 |
| 0.10 | 627.891 | 0.052517 | 0.013405 | 0.050855 |
| 0.25 | 628.020 | 0.060476 | 0.033395 | 0.050855 |
| 0.35 | 628.159 | 0.068438 | 0.046724 | 0.050855 |
| 0.50 | 628.447 | 0.082833 | 0.066705 | 0.050855 |
| 1.00 | 630.105 | 0.139900 | 0.132728 | 0.050855 |
| 2.00 | 636.579 | 0.261939 | 0.261139 | 0.050855 |

## Headline Results

- The within-season stagewise-only floor is 0.050855236765493333, already above the declared 0.047 interannual target.
- Season-component sigma 0.3509521484375 C achieves season-only CV 0.04696815585421061.
- Correcting the estimated daily sigma to the AR(1) marginal raises the stagewise floor to 0.0892072275026482.

## Season Share Over the Season

| Replan day | Season share | Control residual | Passed |
|---:|---:|---:|:---:|
| 0 | 0.4538900495 | 0.0076818905 | yes |
| 14 | 0.4055720733 | 0.0030285565 | yes |
| 28 | 0.3353775072 | 0.0069579798 | yes |
| 56 | 0.2019160411 | 0.0144113014 | yes |

## Key Decisions

- Interannual dispersion was calibrated against the season component, not total spread.
- The stagewise floor remains a finding rather than being tuned away.
- The exact study sampler configuration includes measured solar variability and configured solar-season spread because those draws affect fixed-seed RNG lineage.
- Phase 5 receives sigma sensitivity `[0.0, 0.3509521484375, 1.0, 2.0]`.

## Issues Encountered

- A final lineage audit found neutral solar parameters in the initial script draft. Although solar does not enter HDD directly, it changes fixed-seed RNG consumption. The script was corrected to the exact study configuration and every acceptance check was rerun.

## Escalations

None.

## Handoff Context

- **Key outputs**: calibrated sigma, spread table, season-share curve, deterministic artifact, and sensitivity range.
- **Decisions made**: both R6 arms must use the same sampler; the target is external and unverified from repository data.
- **Open questions**: Phase 4 must resolve forecast-center double counting and `path=None` call sites.
- **Conventions established**: calibration claims carry explicit provenance; fixed-seed statistics use the complete sampler configuration.

## Phase 5 Handoff

- Sensitivity sigmas: `[0.0, 0.3509521484375, 1.0, 2.0]`.
- Both comparison arms must use the same sampler, or R6 measures sampler-plus-planner.
- `blend_forecast_center` and `sample_forward` must not both re-centre on one observation.
- `make_plan_remaining(stochastic)` call sites at `runners.py:411` and `runners.py:647` lack a path and must be handled explicitly.

## Requirements Covered

- R2: calibrated, forward-samplable weather-process distribution.
- R3: component split and across-season attribution with controls.
