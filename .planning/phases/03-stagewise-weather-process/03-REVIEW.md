# Phase 3: Stagewise weather process — Review Summary

## Result: PASSED

- **Completion date:** 2026-08-07
- **Cycles used:** 2 of 3
- **Reviewers:** `testing-qa-verification-specialist`, `testing-test-results-analyzer`, `engineering-senior-developer`

## Scope reviewed

- `src/greenflux/analysis/weather_process.py`
- `tests/test_weather_process.py`
- `examples/calibrate_weather_process.py`
- `outputs/planning/weather_process.json`
- `.gitignore`

The review evaluated the current working-tree state, which included uncommitted manual edits to
`weather_process.py` and `test_weather_process.py` (forecast-skill ramp now preserves the learned
season offset; solar shrinkage uses the iid raw count; finite-value validation). These were treated
as part of the deliverable and verified to preserve the fresh-state special case.

## Findings

| Severity | Issue | Resolution | Cycle |
|---|---|---|---:|
| WARNING | Out-of-scope `uv.lock` churn (CVXPY dependency stack) in the working tree. | Reverted via `git checkout -- uv.lock`; the working tree now carries only the phase files. | 1 |
| WARNING | `advance` accepted non-finite observations, silently poisoning the carried state and every downstream scenario with NaN. | `advance` now validates observed temperature/solar and base fields are finite (`ValueError` naming the value); regression test covers all four fields. | 1 |
| WARNING | `cv_season_only` defined inconsistently: the calibration's season-only CV kept the day-1 forecast error while the spread table's ablation zeroed it. | `_calibrate_season.evaluate` now zeroes `forecast_day1_sigma_c` to match `_ablation_ensembles`; artifact regenerated deterministically (calibrated sigma 0.352173, achieved CV 0.047014). | 1 |
| WARNING | Carried-state day-0 forecast had zero cross-scenario variance, untested and undocumented. | `sample_forward` docstring now declares the persistence-point behaviour as a lower bound for Phase 4/5; test pins `std == 0.0`, `mean == 11.5`; `day0_persistence_point_risk` added to the Phase 5 handoff. | 1 |
| WARNING | `forecast_day1_sigma_c` set-branch (the production study configuration) had no unit test. | New test asserts fresh-state day-0 sd equals `forecast_day1_sigma_c` (1.5) when set and the `0.5 * daily` fallback (0.5) when unset. | 1 |
| WARNING | The `n_eff` 2.29x over-confidence magnitude claim shipped untested in docstrings. | New simulation test reproduces the claim from 20 000 simulated AR(1) series (corrected/raw ≈ 2.316 within the 2.29 ± 0.15 assertion). | 1 |
| WARNING | (Cycle 2) RESULT docstring in `calibrate_weather_process.py` retained pre-fix numbers after the calibration-definition change. | Docstring updated to the regenerated values; a programmatic docstring↔artifact consistency check confirms they match. | 2 |
| SUGGESTION | `_process` gas/spot params diverge from the study configuration. | Deferred with rationale (gas/spot draws follow solar and do not enter HDD); documented as non-blocking. | 1 |
| SUGGESTION | Handoff text described the skill-ramped learned offset; the manual edit made it full-strength. | `forecast_center_double_count_reason` updated to state the learned offset applies at full strength at every lead. | 1 |
| SUGGESTION | `advance`'s `tiny` floor lets a single 0-solar realized day contribute a log-ratio near -710. | Documented as artifact caveat 8 (no behaviour change, preserving special-case parity); terminology corrected to "smallest positive float (2^-1022)". | 1 |
| SUGGESTION | `_remaining_sigma` effective-count override is misuse-prone. | Retained as a design note; both current call sites are pinned by tests. | 1 |

## Final reviewer verdicts

| Reviewer | Verdict | Key observation |
|---|---|---|
| `testing-qa-verification-specialist` | PASS | All six success criteria met with reproducible evidence; artifact deterministic and correctly tracked; every fix verified in code with a regression test that fails without it. |
| `testing-test-results-analyzer` | PASS | Distributional special-case tolerances statistically justified; `n_eff` simulation test reproduces the 2.29x claim; artifact internally consistent after the calibration-definition change. |
| `engineering-senior-developer` | PASS | `advance` validation, `_calibrate_season.evaluate` consistency fix, and the manual skill-ramp refactor are correct; `scenarios.py` byte-identical; docstring↔artifact equality restored. |

## Verification

```text
.venv/bin/python -m pytest tests/test_weather_process.py tests/test_planning_scenarios.py tests/test_architecture.py tests/test_examples.py tests/test_weather.py tests/test_weather_paths.py -q
50 passed, 44 subtests passed

.venv/bin/python examples/calibrate_weather_process.py   # run twice
status: CALIBRATED; byte-identical across runs (SHA-256 5b39831089b823a629a3ef334441f150396d31bd3f38f5d47c8bd9940d28bc8f)

git diff --quiet -- src/greenflux/analysis/scenarios.py  # exit 0 — protected baseline untouched

git check-ignore -q outputs/planning/weather_process.json  # non-zero — artifact tracked
git check-ignore -q outputs/planning/scratch_probe.json    # zero — sibling scratch ignored

grep -qi ceiling examples/calibrate_weather_process.py  # absent

uvx ruff check --select F src/greenflux/analysis/weather_process.py tests/test_weather_process.py examples/calibrate_weather_process.py
All checks passed
```

Phase 5 receives: sensitivity sigmas `[0.0, 0.3521728515625, 1.0, 2.0]`; both R6 arms must use the
same sampler; `forecast_center` double-count and `path=None` call sites at `runners.py:411`/`:647`
named; `day0_persistence_point_risk` flagged as a declared lower bound.

## Suggestions retained (non-blocking)

- Add a docstring↔artifact drift guard in Phase 4 so the stale-RESULT regression (caught by manual
  review) cannot recur silently.
- Add unit coverage for the calibration script's numerics (`_calibrate_season`, `_variance_split`)
  in Phase 4, where `tests/` is not forbidden.
- Ensure Phase 5 actually consumes `day0_persistence_point_risk` when interpreting R6 near-term
  hedging rather than treating it as a passive flag.
