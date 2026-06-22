# Phase 5: Recalibration and Promotion - Pattern Map

**Mapped:** 2026-06-22
**Files analyzed:** 8 (5 modified, 3 new test/helper)
**Analogs found:** 8 / 8 (every file has an in-repo analog; this is a wiring phase)

## File Classification

| New/Modified File | Role | Data Flow | Closest Analog | Match Quality |
|-------------------|------|-----------|----------------|---------------|
| `src/greenflux/analysis/greenlight_periods.py` (MODIFY `validate_greenlight_periods`) | analysis/service | request-response (replay-per-period) | itself + IVP seam `greenlight_validation.py:629` | exact (passthrough of an existing param) |
| `src/greenflux/analysis/multiperiod_calibration.py` (MODIFY `_evaluate_parameters`, `_optuna_objective`, staged loop) | analysis/service | batch (Optuna trials) | itself (`:306-373` `_evaluate_parameters`/`_optuna_objective`) | exact |
| `src/greenflux/analysis/greenlight_validation.py` (drift comparator — NEW thin helper) | analysis/utility | transform (RMSE comparator) | `simulate_greenlight_open_loop` `:479` + audit `_summarize` `:62` | role-match |
| `examples/audit_calibration_out_of_sample.py` (MODIFY: add IVP arm + delta) | example/diagnostic | batch (14-window OOS) | itself (`_audit_arm`/`_evaluate_period` `:39-96`) | exact |
| `src/greenflux/cli.py` (MODIFY `--solver` default) | config/CLI | request-response | `cli.py:32` (the arg itself) | exact |
| `docs/numerical_solvers.md` (MODIFY benchmark table) | docs | — | `:119-128` | exact |
| `tests/test_multiperiod_calibration.py` + new drift/CLI tests | test | — | `test_staged_optuna_backend_runs_when_installed` `:165-191` | exact |
| `tests/test_ivp_parity.py` (GATE — keep green, no edit) | test | — | itself | exact |

## Shared Seam (the one knob)

Every CAL-01/02/03 change threads a single `ivp_options: ScipyIVPOptions | None = None` (default `None` = explicit, byte-stable). `ScipyIVPOptions` is a frozen dataclass — `src/greenflux/simulators/scipy.py:19-44`:

```python
@dataclass(frozen=True)
class ScipyIVPOptions:
    method: str = "RK45"                 # one of SCIPY_IVP_METHODS, validated in __post_init__
    relative_tolerance: float = 1e-6
    absolute_tolerance: float | NDArray[np.float64] = 1e-9   # per-state atol vector supported
    dense_output: bool = False
    max_step_s: float = np.inf           # the replay seam overrides this to dt_s via replace()
    first_step_s: float | None = None
    vectorized: bool = False
```
Recommended calibration/audit value (RESEARCH Q2): `ScipyIVPOptions(method="RK45", relative_tolerance=1e-6, absolute_tolerance=1e-9)`.

The seam already consumes it — `analysis/greenlight_validation.py:629-649`:
```python
if ivp_options is not None:
    prev_state = state
    ivp = simulate_greenhouse_unit_ivp(
        unit, initial_state=state, input_schedule=_interval_inputs,
        start_s=record.time_s, stop_s=next_record.time_s,
        t_eval_s=(next_record.time_s,),
        options=replace(ivp_options, max_step_s=dt_s),   # per-interval step bound
    )
    state = ivp.final_state
    ivp_vapour_clips += ivp.vapour_pressure_clipping_event_count   # diagnostics, not silent guards
    ivp_co2_clips += ivp.co2_clipping_event_count
```
Signature already accepts it — `greenlight_validation.py:514`: `ivp_options: ScipyIVPOptions | None = None`.

## Pattern Assignments

### `validate_greenlight_periods` (analysis/service, replay-per-period) — CAL-01

**Analog:** itself, `analysis/greenlight_periods.py:203-257`.

**Change:** add `ivp_options: ScipyIVPOptions | None = None` to the kw-only signature (after `project`, line 214) and pass it verbatim into the existing replay call. The full param list is already spelled out at `:228-257`; insert one line:

```python
def validate_greenlight_periods(records, parameters, *, installation, period_days,
    stride_days=None, max_periods=None, ..., project=None,
    ivp_options: ScipyIVPOptions | None = None) -> GreenLightPeriodValidationSummary:
    ...
    result = simulate_greenlight_open_loop(
        period_records, installation=installation, project=project,
        ivp_options=ivp_options,              # <-- ONLY new line in the call
        pipe_heat_transfer_multiplier=parameters.pipe_heat_transfer_multiplier,
        ... (existing 25 param= lines, unchanged) ...
    )
```
Import `ScipyIVPOptions` from `greenflux.simulators.scipy` at module top (type-only; `simulate_greenhouse_unit_ivp` stays lazy inside the seam — do NOT import scipy here).

### `multiperiod_calibration.py` staged Optuna (analysis/service, batch) — CAL-01

**Analog:** itself, `_evaluate_parameters` (`:306-326`), `_optuna_objective` (`:347-373`), staged loop (`:204-246`).

Add `ivp_options: ScipyIVPOptions | None = None` to BOTH helper signatures and thread it through, mirroring how `project` is already threaded:

```python
def _evaluate_parameters(records, parameters, *, installation, period_days, stride_days,
    max_periods, required_regime_samples, project=None,
    ivp_options: ScipyIVPOptions | None = None) -> GreenLightPeriodValidationSummary:
    return validate_greenlight_periods(records, parameters, installation=installation,
        period_days=period_days, stride_days=stride_days, max_periods=max_periods,
        required_regime_samples=required_regime_samples, project=project,
        ivp_options=ivp_options)          # <-- new
```
`_optuna_objective` (`:347-373`) closes over the same args and calls `_evaluate_parameters` at `:361-370` — add `ivp_options=ivp_options` there. The staged loop builds the objective at `:216-226` and re-evaluates the winner at `:235-243`; pass `ivp_options=ivp_options` at both call sites. The top-level `calibrate_greenlight_multi_period` signature gains the same param and forwards it.

**Lazy-import gate to preserve** — `analysis/optimization.py:141-144` (do NOT hoist):
```python
try:
    import optuna
except ModuleNotFoundError as exc:
    raise ModuleNotFoundError("Install greenflux[optimization] to use Optuna calibration") from exc
```
Set `max_periods >= 12` and `OptunaOptimizationOptions(trials=N, sampler_seed=7)` for the inner loop (RESEARCH Q3 / Pitfall 1: measure trial cost first).

### Drift comparator (analysis/utility, transform) — CAL-02 (NEW thin helper)

**Analog:** `simulate_greenlight_open_loop` `:479` + audit `_summarize` `:62-78` (in-sample = period[0], OOS = period[1:]).

Compute OOS mean RMSE twice over the same periods (one `ivp_options=None`, one set), gate `ivp <= 1.15 * explicit` for HPS+LED. RMSE source is `result.metrics[var].rmse` (see audit `:59`: `result.metrics[name].rmse`). VARIABLES tuple to mirror: `("air_temperature_c", "relative_humidity_percent", "vapour_pressure_pa", "co2_ppm")` (audit `:29`). Use `dataclasses.replace`-style immutability; no `max(0.0, …)`.

### `audit_calibration_out_of_sample.py` (example/diagnostic, batch) — CAL-03

**Analog:** itself. `_evaluate_period` (`:39-59`) and `_audit_arm` (`:81-96`) already take `parameters`/`project`; the script already defaults `--max-periods 14`, `--stride-days 8.0`, `--period-days 1.0` (`:169-171`).

**Change:** add an IVP arm. Pass `ivp_options` into `_evaluate_period`'s `simulate_greenlight_open_loop(...)` call and compute fixed-vs-IVP deltas. Coarse-explicit baseline = `integration_substeps=1` (seam default is 4, `greenlight_validation.py:510`). Venting-needle = `dynamic_metrics()[var].increments.rmse` (`greenlight_validation.py:250` returns `dict[str, DynamicRegressionMetrics]`; `.increments.rmse` per `:2452`); ringing = `vapour_pressure_supersaturation_clipping_pa` count. Report delta keys via the existing `_write_report` markdown-table pattern (`:142-159`) and JSON payload (`:200-202`):
```python
fixed_coarse = simulate_greenlight_open_loop(period, integration_substeps=1, ivp_options=None, ...)
ivp_run      = simulate_greenlight_open_loop(period, ivp_options=ScipyIVPOptions(...), ...)
needle_reduction = (fixed_coarse.dynamic_metrics()["vapour_pressure_pa"].increments.rmse
                    - ivp_run.dynamic_metrics()["vapour_pressure_pa"].increments.rmse)
```
JSON written with `json.dumps(..., indent=2, sort_keys=True)` (`:202`), per repo example convention.

### `cli.py` `--solver` default (config/CLI) — CAL-04

**Analog:** the line itself, `cli.py:32`:
```python
project_run.add_argument("--solver", choices=("fixed", "ivp"), default="fixed",
    help="integration solver for greenhouse unit runs")
```
Flip `default="fixed"` → `default="ivp"` and update help text (`"...runs (ivp recommended)"`). `--ivp-method`/`--ivp-rtol`/`--ivp-atol` (`:33-35`) already default RK45/1e-6/1e-9. `--solver fixed` must stay functional (dataset generation); `run_project_greenhouse_unit_case` takes `solver` explicitly (`projects/runs.py:117`).

### `docs/numerical_solvers.md` (docs) — CAL-04

**Analog:** the fixed-vs-IVP table at `:119-128` and "Project Runner Path" `:13-17`. Replace (not append) the stale pre-recalibration table with the IVP-specific recalibrated benchmark; update the recommended-default language. `integration_substeps=1` = "original single-step" per `:240`.

## Test Patterns

### Staged-Optuna test (CAL-01) — `tests/test_multiperiod_calibration.py:165-191`

```python
def test_staged_optuna_backend_runs_when_installed(self):
    if importlib.util.find_spec("optuna") is None:
        self.skipTest("Optuna is not installed")
    records = tuple(_record(index) for index in range(7))
    parameters = GreenLightCalibrationParameters(...)
    result = calibrate_greenlight_multi_period(records, parameters, installation="HPS",
        period_days=900.0/86400.0, stride_days=900.0/86400.0, max_periods=2, rounds=0,
        backend="optuna-staged", optuna_options=OptunaOptimizationOptions(trials=1, sampler_seed=11),
        required_regime_samples={"co2_injection_on": 1})
    self.assertEqual(result.optimizer_evaluations, 3)
    self.assertTrue(result.optimizer_backend.startswith("optuna_staged"))
```
**Copy for CAL-01:** same body, add `ivp_options=ScipyIVPOptions(...)`; gate on optuna AND scipy `find_spec`. Use short synthetic records (`_record(index)`) — keep IVP cost low.

### Parity gate (GATE — keep green) — `tests/test_ivp_parity.py:90-110`

```python
def _run_parity(self, installation, kind, tol):
    ...
    self.assertTrue(ivp.ivp_result.success, ivp.ivp_result.message)
    self.assertLessEqual(worst, tol[field], ...)   # per named field
```
Must stay green before any accuracy/promotion claim. Run: `uv run --extra dev --extra simulation --extra data python -m pytest tests/test_ivp_parity.py -m "not slow"`.

### CLI-default test (CAL-04) — NEW

No test asserts the default today. Add one parsing `["project-run", "p.json"]` and asserting `args.solver == "ivp"`, plus a `--solver fixed` determinism check.

### Drift comparator test (CAL-02) — NEW

Mirror the audit `_summarize` in-sample/OOS split on a short synthetic fixture; assert the 115% gate boolean.

## No Analog Found

None. Every file has a direct in-repo analog; this is a wiring/measurement/promotion phase with no new physics or external packages.

## Metadata

**Analog search scope:** `src/greenflux/analysis/`, `src/greenflux/simulators/`, `src/greenflux/cli.py`, `examples/`, `tests/`, `docs/`.
**Files scanned:** greenlight_periods.py, multiperiod_calibration.py, greenlight_validation.py, optimization.py, scipy.py, cli.py, audit_calibration_out_of_sample.py, test_multiperiod_calibration.py, test_ivp_parity.py.
**Pattern extraction date:** 2026-06-22

**Convention reminders (CLAUDE.md / RESEARCH):** new IVP knobs default `None`/`False` (numpy-only core must import); keep `import optuna`/`import scipy` lazy; `ivp_options=None` byte-for-byte unchanged; frozen dataclasses + `dataclasses.replace`; `*_clipping_*` counts are reported diagnostics, never silent `max(0.0, …)` guards.
