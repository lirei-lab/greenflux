---
phase: 01-solver-api-foundation
plan: 02
subsystem: simulators/ode
tags: [ivp, fail-fast, guard, solv-02]
requires:
  - GreenhouseUnitParameters.thermal_mass_node_enabled / moisture_buffer_node_enabled flags (greenhouse_unit.py)
provides:
  - _reject_unsupported_ivp_nodes guard at both IVP build-time entry points
affects:
  - project-run --solver ivp on node-enabled project.json now raises NotImplementedError (D-07 intended)
tech-stack:
  added: []
  patterns:
    - "Fail-fast precondition guard at build-time entry point (raise before solve_ivp), distinct from per-step closure"
    - "NotImplementedError for deliberately-unsupported path (vs ValueError for malformed argument)"
key-files:
  created: []
  modified:
    - src/greenflux/systems/greenhouse_unit_ode.py
    - tests/test_greenhouse_unit_ode.py
decisions:
  - "Guard placed at top of both simulate_greenhouse_unit_ivp and simulate_greenhouse_unit_climate_ivp (D-04), NOT inside _greenhouse_unit_derivative_context (would surface mid-integration wrapped by scipy)"
  - "Single shared private helper _reject_unsupported_ivp_nodes to avoid message duplication"
  - "No soft warn-and-continue escape hatch (D-07)"
metrics:
  duration: "1m 50s"
  completed: "2026-06-16T19:54:44Z"
  tasks: 2
  files: 2
---

# Phase 01 Plan 02: Fail-Fast NotImplementedError Guard for Unsupported IVP Nodes Summary

Replaced the silent thermal-mass / moisture-buffer physics drop on the adaptive IVP path with a loud, actionable `NotImplementedError` raised before integration, naming the offending node(s) and directing the user to `--solver fixed` (SOLV-02).

## What Was Built

- A private `_reject_unsupported_ivp_nodes(parameters: GreenhouseUnitParameters) -> None` helper placed in the existing private-helper cluster of `greenhouse_unit_ode.py`. It collects the names of any True node flags (`thermal_mass_node_enabled`, `moisture_buffer_node_enabled`) and raises `NotImplementedError` with a message naming them and pointing at `--solver fixed` (D-05, D-06).
- The helper is called as the **first statement** inside both build-time IVP entry points — `simulate_greenhouse_unit_ivp` and `simulate_greenhouse_unit_climate_ivp` — before `pack_*` / `simulate_ivp`, satisfying D-04 (fail-fast before integration, not inside the per-step scipy closure).
- `GreenhouseUnitParameters` added to the existing import group from `greenflux.systems.greenhouse_unit` for the helper annotation.
- Tests in a focused `GreenhouseUnitODENodeGuardTest` case asserting `NotImplementedError` per node for both entry points (via `assertRaisesRegex` naming the flag), a `--solver fixed` message assertion, and a both-flags-False non-raising / successful-run check. All guard tests carry the `notimplemented` keyword.

## How It Works

`GreenhouseUnitParameters` defaults both node flags to `False`, so default IVP runs are unchanged. When a caller (notably `project-run --solver ivp` on the real Bleiswijk `project.json` files) enables either node, the guard raises immediately at the entry point — before any state packing or `solve_ivp` invocation — giving one clean, readable error instead of a scipy-wrapped mid-integration failure or silently wrong physics. The fixed-step replay path (`unit.step`) does not flow through these entry points and is untouched.

## Deviations from Plan

### Scoping (test baseline)

- **Full-suite regression scoped per the executor's test_baseline_note.** `uv run pytest tests/ -q --continue-on-collection-errors` reports `429 passed, 1 skipped, 2 errors`. The 2 errors are PRE-EXISTING, unrelated collection failures in `tests/test_download_calibration_data_script.py` and `tests/test_greenlight_project_export.py` (they import top-level `scripts`/`examples` packages; pyproject has no `[tool.pytest.ini_options] pythonpath`). These are out of scope, not caused by this plan, and were not modified. No other failures or errors exist. The plan's authoritative per-file gate (`tests/test_greenhouse_unit_ode.py`) passes 12/12, and `-k notimplemented` passes 6/6.

### Auto-fixed Issues

None — plan executed as written.

## Pre-Existing Uncommitted Work (NOT touched)

The main working tree carried unrelated user modifications (docs/, projects/*/project.json, greenhouse_unit.py, greenlight_validation.py, runs.py, test_greenlight_validation.py, README.md, examples/audit_calibration_out_of_sample.py, config.json, and untracked CLAUDE.md / examples/plot_validation.py). These were neither staged, committed, reverted, nor stashed. Only this plan's two files were committed, via explicit file-scoped `git add`.

## Commits

- `7d0a8b0` feat(01-02): fail-fast NotImplementedError guard for unsupported IVP nodes
- `b387d3b` test(01-02): assert NotImplementedError per node for both IVP entry points

## Verification

- `uv run pytest tests/test_greenhouse_unit_ode.py -k notimplemented -q` → 6 passed, 6 deselected
- `uv run pytest tests/test_greenhouse_unit_ode.py -q` → 12 passed
- `uv run pytest tests/ -q --continue-on-collection-errors` → 429 passed, 1 skipped, 2 errors (the 2 known pre-existing out-of-scope collection errors only)
- grep: `_reject_unsupported_ivp_nodes` → 1 def + exactly 2 call sites; `NotImplementedError` raise present in helper; `--solver fixed` present in message
- Import smoke test: helper present on module, `simulate_greenhouse_unit_ivp` imports cleanly

## Known Stubs

None.

## Self-Check: PASSED
- src/greenflux/systems/greenhouse_unit_ode.py — FOUND (modified)
- tests/test_greenhouse_unit_ode.py — FOUND (modified)
- Commit 7d0a8b0 — FOUND
- Commit b387d3b — FOUND
