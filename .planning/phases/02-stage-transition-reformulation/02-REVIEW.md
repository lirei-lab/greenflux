# Phase 2: Stage transition reformulation — Review Summary

## Result: PASSED

- **Completion date:** 2026-08-06
- **Cycles used:** 2 of 3
- **Reviewers:** `engineering-senior-developer`, `testing-qa-verification-specialist`, `testing-test-results-analyzer`

## Scope reviewed

- `examples/measure_yield_trajectories.py`
- `outputs/planning/yield_trajectories.json`
- `tests/test_yield_trajectories_artifact.py`
- `.gitignore`
- `src/greenflux/analysis/yield_response.py`
- `tests/test_yield_response.py`
- `examples/run_reformulation_gate.py`
- `outputs/planning/reformulation_gate.json`
- `docs/internal/reformulation_gate.md`

## Findings

| Severity | Issue | Resolution | Cycle |
|---|---|---|---:|
| WARNING | The verdict could trust stale daily-form concavity metadata rather than block on disagreement with a fresh computation. | The gate now recomputes its deciding facts, validates all recorded concavity fields, and returns `BLOCKED` on mismatch; a regression test covers stale metadata. | 1 |
| SUGGESTION | CVXPY emits a bounds-propagation runtime warning during the otherwise optimal LP smoke test. | Not required for review passage; retained as a follow-up investigation because the solve and control arms remain consistent. | 1 |

## Final reviewer verdicts

| Reviewer | Verdict | Key observation |
|---|---|---|
| `engineering-senior-developer` | PASS | The shared response abstractions and gate boundaries remain maintainable after the integrity fix. |
| `testing-qa-verification-specialist` | PASS | A stale summary can no longer decide the gate; mismatch handling is explicit and tested. |
| `testing-test-results-analyzer` | PASS | The decisive magnitude and day are independently recomputed and asserted, with a stale-metadata regression proof. |

## Verification

```text
.venv/bin/python -m pytest tests/test_yield_response.py tests/test_yield_trajectories_artifact.py tests/test_examples.py -q
67 passed, 6 subtests passed

.venv/bin/python -m unittest tests.test_yield_trajectories_artifact
7 tests — OK

git diff --check
passed
```

The gate continued to derive `AFFINE_ONLY` from freshly computed facts: 19 of 112 daily curves are non-concave; the worst relative slope increase is `35.27263008432988` on day 97; the cumulative control remains clean.

## Suggestion retained

Investigate the CVXPY `invalid value encountered in matmul` bounds-propagation warning emitted by the LP smoke test. It did not prevent an optimal solve or invalidate the review evidence, so it is not a release blocker.
