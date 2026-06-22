# Phase 5: Recalibration and Promotion - Research

**Researched:** 2026-06-22
**Domain:** GreenLight measured-replay recalibration through the IVP path; Optuna staged calibration; OOS-RMSE / drift-check harness; solver-default promotion; docs.
**Confidence:** HIGH (codebase is fully readable and was read directly; no external dependency questions remain — optuna 4.9.0, scipy 1.17.1, numpy 2.4.6 are all installed)

## Summary

This is a **wiring + measurement + promotion** phase, not a new-physics phase. Phase 4 already added an `ivp_options: ScipyIVPOptions | None` parameter to `simulate_greenlight_open_loop` (`src/greenflux/analysis/greenlight_validation.py:514`), which runs one `solve_ivp` per record interval with the full nine-state derivative (`:629-643`). Every calibration and audit entry point in the codebase calls `simulate_greenlight_open_loop` **without** that argument, so they all integrate through the explicit fixed-step path today. The core of Phase 5 is threading a single optional `ivp_options` (or an `ivp: bool` toggle that constructs `ScipyIVPOptions`) down through the existing call chain so the same verified replay path drives the objective, the drift check, and the audit.

The four requirements map to four existing, reusable pieces of machinery: (CAL-01) `calibrate_greenlight_multi_period(..., backend="optuna-staged")` already exists with three physically staged search groups and ≥12-period support via `period_days`/`stride_days`/`max_periods`; it only lacks an IVP toggle on its inner `validate_greenlight_periods` → `simulate_greenlight_open_loop` chain. (CAL-02) the drift check reuses `simulate_greenlight_open_loop` + `result.metrics[var].rmse` to compute OOS RMSE for explicit-vs-IVP-with-existing-params; the 115% gate is a new thin comparator. (CAL-03) `examples/audit_calibration_out_of_sample.py` already does a 14-window (`--max-periods 14`) strided OOS audit, and the docs already describe a "14-window strided audit" that "removes the venting needles" — the venting-needle / ringing metrics are the existing `dynamic_metrics(...).increments.rmse` and the `*_clipping_*` counts; this becomes a fixed-vs-IVP delta report. (CAL-04) the CLI default at `src/greenflux/cli.py:32` (`default="fixed"`) flips to `"ivp"`, and `docs/numerical_solvers.md` gets the final benchmark table (it already has a fixed-vs-IVP table at lines 119-128 to update).

**Primary recommendation:** Add one optional IVP knob (`ivp_options: ScipyIVPOptions | None = None`) to `validate_greenlight_periods`, `calibrate_greenlight_multi_period`, and the two audit/holdout helpers, threading it verbatim into the existing `simulate_greenlight_open_loop(..., ivp_options=...)` call sites. Build thin new comparator/report helpers for the drift gate (CAL-02) and the fixed-vs-IVP audit delta (CAL-03). Flip the CLI default and update the docs table last. Do NOT reimplement any simulation, objective, or metric — every primitive already exists.

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Recalibrate params through IVP replay (CAL-01) | Analysis (`multiperiod_calibration.py` + `optimization.py`) | Systems IVP (`greenhouse_unit_ode.py`, `simulators/scipy.py`) | Optuna objective lives in analysis; it calls the systems IVP integrator via `simulate_greenlight_open_loop` |
| Pre-recalibration drift check (CAL-02) | Analysis (`greenlight_validation` / new comparator) | Analysis metrics (`metrics.py`) | OOS RMSE is computed from `GreenLightValidationResult.metrics`; the 115% gate is a pure comparator |
| 14-window adaptive-accuracy audit (CAL-03) | Analysis + examples (`audit_calibration_out_of_sample.py`) | Analysis (`dynamic_metrics`, `*_clipping_*`) | Audit is an example/diagnostic script orchestrating the analysis replay |
| CLI `--solver` default promotion (CAL-04) | CLI (`cli.py`) | Projects runner (`projects/runs.py`) | Default lives in argparse; runner already accepts `solver="ivp"` |
| Docs benchmark update (CAL-04) | Docs (`docs/numerical_solvers.md`) | — | Documentation only |

## Standard Stack

This phase adds **no new packages**. It uses extras already declared in `pyproject.toml` and confirmed installed.

### Core
| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| `optuna` | 4.9.0 [VERIFIED: `uv run python -c "import optuna"`] | TPE staged calibration sampler | Already the project's calibration backend (`optimization.py:127` `optimize_bounded_parameters_optuna`), gated behind `optimization` extra |
| `scipy` | 1.17.1 [VERIFIED: `uv run python -c "import scipy"`] | `solve_ivp` adaptive integration | Already the IVP backend (`simulators/scipy.py`), gated behind `simulation` extra |
| `numpy` | 2.4.6 [VERIFIED: `uv run python -c "import numpy"`] | Core numerics / per-state atol vectors | Sole hard dependency |

### Supporting
| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| `pytest` | >=7 (`dev` extra) | Keep `pytest tests/` green, including the Phase 3 parity gate | Every change |

**Installation:** (already present) `uv pip install -e ".[all]"` or `uv sync`. No new install step required for the recalibration code path; the `optimization` and `simulation` extras must be present where Optuna-through-IVP runs.

**Lazy-import / feature-gating rule (from CLAUDE.md, must preserve):** `import optuna` stays inside `optimize_bounded_parameters_optuna` (`optimization.py:141-144`) with the `ModuleNotFoundError("Install greenflux[optimization] ...")` message; `import scipy` stays inside the IVP simulator. Do NOT hoist either import to module top level. New IVP-toggling parameters must default to `None`/`False` so the numpy-only core and explicit dataset generator import and run unchanged.

## Package Legitimacy Audit

No new external packages are introduced in this phase. All dependencies (`optuna`, `scipy`, `numpy`, `pytest`) are pre-existing, declared in `pyproject.toml` extras, and verified installed in the active environment.

| Package | Registry | Age | Downloads | Source Repo | Verdict | Disposition |
|---------|----------|-----|-----------|-------------|---------|-------------|
| optuna | PyPI (pre-existing) | mature | high | github.com/optuna/optuna | OK | Already in `[optimization]` extra |
| scipy | PyPI (pre-existing) | mature | high | github.com/scipy/scipy | OK | Already in `[simulation]` extra |
| numpy | PyPI (pre-existing) | mature | high | github.com/numpy/numpy | OK | Sole hard dependency |

**Packages removed due to [SLOP] verdict:** none
**Packages flagged as suspicious [SUS]:** none

## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| CAL-01 | Parameters recalibrated through the IVP replay path via multi-period staged Optuna (≥12 periods), gated on parity test passing | `calibrate_greenlight_multi_period(..., backend="optuna-staged")` (`multiperiod_calibration.py:204-246`) + `_optuna_parameter_groups` 3-stage spaces (`:380-530`). EXACT change: thread `ivp_options` into the inner `validate_greenlight_periods` (`greenlight_periods.py:228`) → `simulate_greenlight_open_loop(..., ivp_options=...)` (already accepts it, `:514`). Set `max_periods>=12` (default example uses 8; bump). Gate: run `tests/test_ivp_parity.py` green before Optuna. |
| CAL-02 | Pre-recalibration drift check: IVP-with-existing-params tracks explicit OOS within a documented threshold before Optuna | Reuse `simulate_greenlight_open_loop` twice (no `ivp_options` vs with `ivp_options`) over the same OOS periods (`split_greenlight_records_into_periods`), compare `result.metrics[var].rmse`. New thin comparator gates `ivp_oos_rmse <= 1.15 * explicit_oos_rmse` for HPS+LED. Precedent OOS pattern: `audit_calibration_out_of_sample.py:62-78` `_summarize` (in-sample = period[0], OOS = period[1:]). |
| CAL-03 | Adaptive-accuracy gain vs coarse 300 s explicit measured/documented (venting-needle / supersaturation reduction on 14-window audit) | `audit_calibration_out_of_sample.py` (`--max-periods 14`, `--stride-days 8`) is the existing 14-window harness. "Venting needle" = `dynamic_metrics(...).increments.rmse` (`greenlight_validation.py:250`); "condensation ringing / supersaturation" = `vapour_pressure_supersaturation_clipping_pa` count + RH-excess. Coarse 300 s explicit = `integration_substeps=1` (docs: "substeps=1 reproduces the original single-step behaviour exactly", `numerical_solvers.md:240`). Report = fixed(substeps=1) vs IVP delta of those metrics. |
| CAL-04 | IVP promoted to recommended default (CLI default + docs) once recalibration completes and OOS RMSE documented for both paths | `cli.py:32` `--solver ... default="fixed"` → `"ivp"`. `docs/numerical_solvers.md` "Project Runner Path" (`:13-17`) + the fixed-vs-IVP benchmark table (`:119-128`) updated. No test asserts the argparse default (verified) — explicit fixed path stays functional via `--solver fixed`. |

## Architecture Patterns

### System Architecture Diagram (Phase 5 calibration/audit data flow)

```text
                 measured GreenLight HPS/LED records (load_greenlight_raw_records)
                                   │
                                   ▼
              split_greenlight_records_into_periods  (period_days, stride_days, max_periods>=12)
                                   │
            ┌──────────────────────┼───────────────────────────────┐
            ▼                      ▼                                 ▼
   [CAL-02 drift check]   [CAL-01 Optuna objective]        [CAL-03 14-window audit]
   explicit vs IVP-with-  calibrate_greenlight_multi_      audit_calibration_out_of_
   existing-params over   period(backend="optuna-staged")  sample (max_periods=14)
   OOS periods            │  per trial:                     │ fixed(substeps=1) vs IVP
            │             │  _optuna_objective →            │
            │             │  validate_greenlight_periods →  │
            │             ▼                                 ▼
            └────► simulate_greenlight_open_loop(records, ..., ivp_options=ScipyIVPOptions|None)
                                   │            (THE single shared seam — one knob)
                       ┌───────────┴───────────┐
              ivp_options=None          ivp_options set
              explicit fixed-step       per-interval solve_ivp (full 9-state)
              (integration_substeps)    (greenhouse_unit_ode.simulate_greenhouse_unit_ivp)
                                   │
                                   ▼
                   GreenLightValidationResult
                   .metrics[var].rmse  (OOS RMSE)
                   .dynamic_metrics().increments.rmse  (venting-needle proxy)
                   .vapour_pressure_supersaturation_clipping_pa  (ringing proxy)
                                   │
            ┌──────────────────────┼───────────────────────────────┐
            ▼                      ▼                                 ▼
   115% gate (HPS+LED)    IVP-specific params.json +        fixed-vs-IVP delta report
   pass/fail              explicit-degradation<=15% check    (audit md/json)
                                   │
                                   ▼
        [CAL-04] flip cli.py --solver default → "ivp"; update docs/numerical_solvers.md
```

### Component Responsibilities (existing code to wire)

| Component | Responsibility | File:Line |
|-----------|----------------|-----------|
| `simulate_greenlight_open_loop` | THE shared replay seam; already accepts `ivp_options` (Phase 4) | `analysis/greenlight_validation.py:479`, IVP branch `:629-643` |
| `validate_greenlight_periods` | Splits into periods, calls replay per period | `analysis/greenlight_periods.py:203-277` (replay call `:228`) — **needs `ivp_options` passthrough** |
| `calibrate_greenlight_multi_period` | Staged Optuna driver; `backend="optuna-staged"` | `analysis/multiperiod_calibration.py:127-288` (staged loop `:204-246`) — **needs `ivp_options` passthrough into `_evaluate_parameters`/`_optuna_objective`** |
| `_optuna_parameter_groups` | 3 physically staged search spaces (thermal_ventilation / co2_distribution / vapour_condensation) | `multiperiod_calibration.py:380-530` |
| `optimize_bounded_parameters_optuna` | TPESampler study runner, lazy optuna import | `analysis/optimization.py:127-182` |
| `calibrate_and_validate_greenlight` / `split_calibration_records` | Train/holdout OOS split harness | `greenlight_validation.py:1515-1556` |
| `audit_calibration_out_of_sample.py` | 14-window strided OOS audit (`max_periods=14`) | `examples/audit_calibration_out_of_sample.py` (replay call `:41-56`) — **needs `ivp_options` + fixed-vs-IVP arm** |
| `dynamic_metrics(...).increments.rmse` | Venting-needle / increment-error metric | `greenlight_validation.py:250` |
| `select_high_humidity_windows` | Picks high-RH stress windows (ringing context) | `analysis/clipping_stress.py:45` |
| CLI `--solver` | argparse default to flip | `cli.py:32` |
| `run_project_greenhouse_unit_case(..., solver=...)` | Runner already accepts `"ivp"`/`"fixed"` | `projects/runs.py:117, 271, 350` |
| `docs/numerical_solvers.md` | Benchmark + recommended-path docs | `docs/numerical_solvers.md:13-17, 119-128` |

### Pattern 1: Single optional IVP knob threaded verbatim (don't fork the loop)
**What:** Add `ivp_options: ScipyIVPOptions | None = None` (default `None` = explicit, unchanged) to each intermediate function and pass it straight through to the existing `simulate_greenlight_open_loop(..., ivp_options=ivp_options)` call. The IVP branch already exists in the replay function.
**When to use:** CAL-01 (calibration objective), CAL-02 (drift check), CAL-03 (audit).
**Example:**
```python
# Source: existing seam, analysis/greenlight_validation.py:629-643 (Phase 4)
if ivp_options is not None:
    ivp = simulate_greenhouse_unit_ivp(
        ..., input_schedule=_interval_inputs, options=replace(ivp_options, max_step_s=dt_s),
    )
# pattern to replicate in greenlight_periods.validate_greenlight_periods:
result = simulate_greenlight_open_loop(period_records, installation=installation,
    project=project, ivp_options=ivp_options, ...existing params...)
```

### Pattern 2: Reuse `replace()` for immutable parameter promotion
The recalibrated IVP params land as a frozen `GreenLightCalibrationParameters` and are persisted via `write_greenlight_multi_period_calibration_outputs` (`multiperiod_calibration.py:291`). Promotion into a project profile reuses `dataclasses.replace` on `GreenhouseCalibrationProfile` (`schema.py:750`), exactly like `examples/export_greenlight_calibrated_projects.py`. No mutation.

### Anti-Patterns to Avoid
- **Diverging fixed-step and IVP physics** (CLAUDE.md): never reimplement the replay/objective for IVP — only toggle `ivp_options`. The CO2 setpoint dose law is a single shared helper `_co2_setpoint_dose_mg_m2_s` (STATE.md Phase 4 / 04-01); never re-derive it.
- **Hoisting `import optuna` / `import scipy`** to module top: breaks the numpy-only core and the deterministic dataset generator.
- **Silent `max(0.0, …)` in any new derivative/metric path** (CLAUDE.md): clip counts are reported diagnostics, not silent guards. The audit reads existing `*_clipping_*` counts; it must not introduce new clamps.
- **Changing the explicit dataset generator's bytes:** `ivp_options=None` must remain byte-for-byte identical (STATE.md Phase 4 / 04-03: "`ivp_options=None` keeps the explicit dataset generator byte-for-byte unchanged").

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Per-interval IVP replay of measured records | A new IVP calibration loop | `simulate_greenlight_open_loop(..., ivp_options=...)` (`:629`) | Phase 4 already built and parity-verified it |
| Staged Optuna search over calibration params | New Optuna wiring | `calibrate_greenlight_multi_period(backend="optuna-staged")` + `_optuna_parameter_groups` | 3 physical stages + lazy-import already done |
| OOS RMSE computation | Custom RMSE loop | `GreenLightValidationResult.metrics[var].rmse` + `_summarize` pattern (`audit_...:62`) | Existing metric containers |
| 14-window strided OOS audit | New audit script | `examples/audit_calibration_out_of_sample.py` (`--max-periods 14`) | Already exists; add IVP arm |
| Venting-needle / ringing quantification | New increment math | `dynamic_metrics().increments.rmse` + `vapour_pressure_supersaturation_clipping_pa` | Docs already call these the needle/ringing signals |
| Coarse 300 s explicit baseline | New coarse integrator | `integration_substeps=1` on `simulate_greenlight_open_loop` | Docs: substeps=1 = original single-step (`numerical_solvers.md:240`) |
| Promoting params into a project | Manual JSON edits | `replace(GreenhouseCalibrationProfile, ...)` like `export_greenlight_calibrated_projects.py` | Frozen-dataclass convention |

**Key insight:** Phase 5 is ~90% threading one optional argument through three already-built chains and ~10% new thin comparator/report code. The riskiest work is empirical (does the drift check pass at 115%? does IVP-fit explicit degrade ≤15%?), not architectural.

## Runtime State Inventory

> This phase is partly a "promotion / default-flip" change with a config-like surface (CLI default + docs + persisted params), so the inventory is included.

| Category | Items Found | Action Required |
|----------|-------------|------------------|
| Stored data | Recalibrated IVP params persisted to `outputs/calibration/.../parameters.json` (via `write_greenlight_multi_period_calibration_outputs`, `multiperiod_calibration.py:291`); project calibration profiles in `projects/greenlight_{hps,led}_bleiswijk/project.json` (`measured_replay` profile, `schema.py:751`) | Decide whether IVP-specific params overwrite the baked project profiles or are stored separately. New params are a data artifact, not a code rename. |
| Live service config | None — offline simulator, no external services | None — verified: no web/service framework (CLAUDE.md) |
| OS-registered state | None | None — verified: distributed as a wheel/CLI, no scheduled tasks |
| Secrets/env vars | None | None |
| Build artifacts | CLI default string baked into `cli.py:32`; docs benchmark numbers in `docs/numerical_solvers.md:119-128` (stale fixed-vs-IVP table from a *pre-recalibration* run) | Flip default; regenerate and replace the docs table after recalibration. The existing table predates IVP-specific params and must be re-measured. |

**Nothing found in categories** Live service config / OS-registered state / Secrets: confirmed by CLAUDE.md (offline scientific simulator, no service framework, no global mutable state).

## Common Pitfalls

### Pitfall 1: IVP trial cost blows the Optuna budget
**What goes wrong:** Each Optuna trial replays ≥12 periods, and each period under IVP runs one `solve_ivp` per 300 s record interval. STATE.md (Blockers): "Phase 5 IVP trial cost: estimated 5–15 s/trial; confirm before setting Optuna trial budget." With staged `trials=80` × 3 stages × 2 installations, runtime can reach hours.
**Why it happens:** Per-interval `solve_ivp(max_step_s=dt_s)` (`greenlight_validation.py:643`) is far heavier than explicit Euler.
**How to avoid:** Measure one IVP trial cost first (timed `validate_greenlight_periods(..., ivp_options=ScipyIVPOptions(...))`). Size `trials`, `max_periods`, and `--ivp-method` (RK45 is the documented reasonable default; BDF/Radau are 3–30× costlier per docs `:182-186`) to a tractable budget. Consider `max_periods` exactly =12 (minimum) for the Optuna inner loop and a wider 14-window only for the final audit.

### Pitfall 2: Crop drift contaminates the climate parity assumption
**What goes wrong:** STATE.md Phase 3: the parity gold standard must hold the crop FIXED (climate-only); full `unit.step` evolves the crop and diverges CO2/vapour over 24 h. The replay path is full-state, so multi-day calibration windows accumulate crop-coupled drift in CO2/vapour.
**Why it happens:** Full nine-state IVP vs climate-only parity scope mismatch.
**How to avoid:** Keep calibration/audit period length modest (the example default `period_days=1.0`), and interpret the 115% drift gate as a *path-difference* check, not a parity claim. The parity gate (`tests/test_ivp_parity.py`) remains the climate-only correctness gate and must stay green independently.

### Pitfall 3: PAR-04 sink-vs-clip mismatch is known and may surface in ringing metrics
**What goes wrong:** STATE.md Phase 3 / PAR-04 (user decision): the smooth saturation sink (`tau_sat_s=60`) differs ~20–30% from the hard clip; the locked 5% match was deemed not physically achievable, relaxed to RH≤1.02 + integral within 35%. The CAL-03 "condensation-ringing reduction" claim should quantify the *reduction vs coarse explicit*, not assert exact sink/clip equivalence.
**How to avoid:** Report supersaturation-clip counts and RH-excess as *relative reduction* (IVP vs 300 s explicit), which is the genuine adaptive gain, and avoid re-litigating the sink/clip integral. Note that tightening `tau_sat_s` is explicitly a Phase 5 calibration lever (STATE.md PAR-04 note).

### Pitfall 4: Explicit-path regression after IVP-specific fit (SC-2 / CAL-02 bound)
**What goes wrong:** Params fit through IVP may degrade the explicit path. SC-2 requires explicit-path OOS RMSE to degrade ≤15% vs the pre-IVP baseline.
**How to avoid:** After Optuna produces IVP params, re-run the explicit path (`ivp_options=None`) on OOS with the new params and compare to the baked baseline. Build this as an explicit regression check before declaring success. The explicit dataset generator must stay deterministic (CLAUDE.md).

### Pitfall 5: Flipping the CLI default could surprise dataset generation
**What goes wrong:** Dataset generation depends on the deterministic explicit path; a global default flip could route a generation call through IVP.
**Why it happens:** Implicit reliance on the argparse default.
**How to avoid:** Verified no test asserts the `"fixed"` default, and `run_project_greenhouse_unit_case` takes `solver` explicitly. Flip only the *CLI argparse default* (user-facing recommendation), and confirm any dataset-generation entry points pass `solver="fixed"` explicitly (or `ivp_options=None` on the replay path). Add a test asserting `--solver fixed` still works and is byte-stable.

## Code Examples

### CAL-01: thread IVP into the staged Optuna objective (minimal change)
```python
# Source: analysis/greenlight_periods.py:203-257 (add ivp_options param + passthrough)
def validate_greenlight_periods(records, parameters, *, installation, period_days,
    stride_days=None, max_periods=None, ..., project=None,
    ivp_options: ScipyIVPOptions | None = None) -> GreenLightPeriodValidationSummary:
    ...
    result = simulate_greenlight_open_loop(
        period_records, installation=installation, project=project,
        ivp_options=ivp_options,            # <-- the only new line in the call
        pipe_heat_transfer_multiplier=parameters.pipe_heat_transfer_multiplier, ...)
```
```python
# Source: analysis/multiperiod_calibration.py:306-371 (_evaluate_parameters + _optuna_objective)
# add ivp_options to _evaluate_parameters and _optuna_objective signatures and pass through;
# call calibrate_greenlight_multi_period(..., backend="optuna-staged", max_periods=12,
#   optuna_options=OptunaOptimizationOptions(trials=N, sampler_seed=7), ivp_options=ScipyIVPOptions(...))
```

### CAL-02: drift check comparator (new thin helper)
```python
# Reuses existing metrics; pattern from examples/audit_calibration_out_of_sample.py:62-78
def _oos_rmse(records, parameters, *, installation, ivp_options):
    periods = split_greenlight_records_into_periods(records, period_days=1.0,
        stride_days=8.0, max_periods=14)
    rmses = []
    for period in periods[1:]:                      # period[0] = in-sample, [1:] = OOS
        r = simulate_greenlight_open_loop(period, installation=installation,
            ivp_options=ivp_options, **param_kwargs(parameters))
        rmses.append(r.metrics["air_temperature_c"].rmse)   # + RH/vapour/CO2
    return statistics.mean(rmses)
# gate: _oos_rmse(..., ivp_options=ScipyIVPOptions(...)) <= 1.15 * _oos_rmse(..., ivp_options=None)
#       for BOTH HPS and LED
```

### CAL-03: coarse-explicit vs IVP audit delta
```python
# fixed coarse 300 s baseline: integration_substeps=1 (docs/numerical_solvers.md:240)
fixed_coarse = simulate_greenlight_open_loop(period, integration_substeps=1, ivp_options=None, ...)
ivp_run      = simulate_greenlight_open_loop(period, ivp_options=ScipyIVPOptions(...), ...)
needle_reduction = (fixed_coarse.dynamic_metrics()["vapour_pressure_pa"].increments.rmse
                    - ivp_run.dynamic_metrics()["vapour_pressure_pa"].increments.rmse)
ringing_reduction = (fixed_coarse.vapour_pressure_supersaturation_clipping_pa
                     - ivp_run.vapour_pressure_supersaturation_clipping_pa)  # via result fields
```

### CAL-04: CLI default flip
```python
# Source: src/greenflux/cli.py:32
project_run.add_argument("--solver", choices=("fixed", "ivp"), default="ivp",  # was "fixed"
    help="integration solver for greenhouse unit runs (ivp recommended)")
```

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|--------------|--------|
| Calibration objective integrates explicit fixed-step only | Objective can integrate verified IVP replay via one `ivp_options` knob | This phase | IVP-specific parameter set |
| `simulate_greenlight_open_loop` explicit-only | Accepts `ivp_options` for per-interval `solve_ivp` | Phase 4 (done) | Seam already exists |
| CLI `--solver` defaults to `fixed` | Defaults to `ivp` (explicit still available via `--solver fixed`) | This phase (CAL-04) | Recommended-default promotion |
| Docs fixed-vs-IVP table from pre-recalibration run (`numerical_solvers.md:119-128`) | Final IVP-specific recalibrated benchmark | This phase (CAL-04) | Docs reflect promoted default |

**Deprecated/outdated:**
- The docs benchmark table (`numerical_solvers.md:119-128`) and "Acceptance Rule" / "Remaining Gap" sections describe IVP as *not yet* the default and pre-date recalibration; they must be updated, not appended to.

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | The 115% drift gate (CAL-02) passes with current explicit-calibrated params under IVP on both HPS and LED | Pitfall 2/4, CAL-02 | If IVP shows systematic bias >15%, Optuna can't start; may need to re-examine derivative or threshold — this is an empirical unknown, not knowable until run |
| A2 | IVP-fit params degrade the explicit path by ≤15% (SC-2) | Pitfall 4, CAL-01 | If exceeded, calibration must be re-scoped (e.g. joint objective) |
| A3 | Per-IVP-trial cost (~5–15 s) keeps a staged-Optuna budget tractable | Pitfall 1 | If far higher, `trials`/`max_periods`/method must shrink; could threaten ≥12-period convergence quality |
| A4 | The recalibrated params should be persisted as artifacts and (optionally) promoted into the project `measured_replay` profiles | Runtime State Inventory | Wrong target file would mis-promote; needs a planning decision on overwrite-vs-separate |
| A5 | "Venting-needle" = `dynamic_metrics().increments.rmse` and "condensation-ringing" = `vapour_pressure_supersaturation_clipping_pa`/RH-excess | CAL-03 | If the intended audit metric differs, the audit report measures the wrong quantity (mitigated: docs `:237-240` explicitly tie "venting needles" to the strided audit and increment behaviour) |

## Open Questions

1. **Should IVP-specific params overwrite the baked project `measured_replay` profiles, or be stored as a separate IVP profile?**
   - What we know: params persist to `outputs/.../parameters.json`; profiles live in `projects/*/project.json` (`schema.py:751`); `export_greenlight_calibrated_projects.py` shows the promotion mechanism.
   - What's unclear: whether CAL-04 "promotion" includes re-baking project profiles or only the CLI/docs default.
   - Recommendation: keep explicit-calibrated profiles intact; store IVP params as a labelled artifact and reference them in docs. Promote the *solver default*, not necessarily the *params in the project file*, unless the planner/user decides otherwise (A4).

2. **What exact `ScipyIVPOptions` (method, rtol, atol vector) should calibration/audit use?**
   - What we know: project IVP defaults are RK45, rtol 1e-6, atol 1e-9 (`cli.py:33-35`); parity uses rtol 1e-8/atol 1e-10 (tighter). SOLV-01 supports a per-state atol vector.
   - What's unclear: calibration wants speed (looser) vs the audit wants accuracy.
   - Recommendation: RK45 + project defaults (1e-6/1e-9) for the Optuna inner loop (speed), and document them; use the same for the audit for comparability. Confirm against the trial-cost measurement (Pitfall 1).

3. **Does the ≥12-period requirement apply to the Optuna inner loop, the audit, or both?**
   - What we know: CAL-01 says ≥12 periods for staged Optuna; CAL-03 uses a 14-window audit.
   - Recommendation: use `max_periods>=12` in the calibration objective and the existing `max_periods=14` for the audit; both already supported by `split_greenlight_records_into_periods`.

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| optuna | CAL-01 staged calibration | ✓ | 4.9.0 | none (required for Optuna; `coordinate` backend exists but doesn't satisfy "staged Optuna") |
| scipy | IVP replay path | ✓ | 1.17.1 | none (IVP requires it) |
| numpy | core | ✓ | 2.4.6 | — |
| pytest | keep suite green | ✓ (`dev` extra) | >=7 | — |
| measured GreenLight HPS/LED dataset | all CAL reqs | assumed present at `data/raw/greenlight_led_hps` | — | runs require the dataset; `load_greenlight_raw_records` reads it |

**Missing dependencies with no fallback:** none confirmed missing (all importable via `uv run`).
**Caveat:** the measured dataset path (`data/raw/greenlight_led_hps`) availability was not re-verified on disk in this session; the planner should confirm it before scheduling long calibration runs.

## Validation Architecture

### Test Framework
| Property | Value |
|----------|-------|
| Framework | `pytest` (>=7, `dev` extra); tests under `tests/`; some marked `slow` (Phase 3 72 h parity) |
| Config file | none committed (`pytest` defaults; `.pytest_cache/` present) |
| Quick run command | `uv run pytest tests/test_ivp_parity.py tests/test_multiperiod_calibration.py -x` |
| Full suite command | `uv run pytest tests/` |
| Parity gate (must stay green) | `uv run pytest tests/test_ivp_parity.py` (excludes `slow` by default unless registered marker runs) |

### Phase Requirements → Test Map
| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| Gate | Phase 3 parity remains green | unit | `uv run pytest tests/test_ivp_parity.py -x` | ✅ existing |
| CAL-01 | Staged Optuna runs through IVP and produces params | unit/integration | `uv run pytest tests/test_multiperiod_calibration.py -x` (extend with `ivp_options` case) | ✅ exists; ❌ needs IVP-path case (Wave 0) |
| CAL-01 | `validate_greenlight_periods` passes `ivp_options` to replay | unit | new assertion in `tests/test_greenlight_validation.py` or periods test | ❌ Wave 0 |
| CAL-02 | Drift gate: IVP OOS RMSE ≤ 115% explicit on HPS+LED | integration (may be `slow`) | new `tests/test_*` drift comparator with small fixture | ❌ Wave 0 (use synthetic/short records like existing tests) |
| CAL-02 | Threshold documented | doc check | manual / docstring | ❌ Wave 0 |
| CAL-03 | Audit emits venting-needle + ringing fixed-vs-IVP deltas | unit | assert audit payload has the delta keys (mirror `test_examples.py` smoke style) | ❌ Wave 0 |
| CAL-04 | CLI default is `ivp`; `--solver fixed` still works | unit | new test asserting argparse default + explicit fixed path determinism | ❌ Wave 0 (no current test asserts default) |
| CAL-04 | `pytest tests/` green | suite | `uv run pytest tests/` | ✅ |

### Sampling Rate
- **Per task commit:** `uv run pytest tests/test_ivp_parity.py tests/test_multiperiod_calibration.py -x`
- **Per wave merge:** `uv run pytest tests/` (fast subset; `slow` parity opt-in)
- **Phase gate:** Full suite green + Phase 3 parity green before `/gsd-verify-work`

### Wave 0 Gaps
- [ ] `tests/test_multiperiod_calibration.py` — add a case exercising `ivp_options` through the staged objective (covers CAL-01)
- [ ] `tests/test_greenlight_periods.py` (or extend validation test) — assert `ivp_options` passthrough (CAL-01)
- [ ] `tests/test_*_drift.py` — drift comparator + 115% gate on a short fixture (CAL-02)
- [ ] audit delta-key smoke test in `tests/test_examples.py` style (CAL-03)
- [ ] `tests/test_cli*.py` — assert `--solver` default `ivp` and explicit `fixed` determinism (CAL-04)
- [ ] Trial-cost micro-benchmark (not a unit test; a timed script) before sizing Optuna budget (Pitfall 1)

## Project Constraints (from CLAUDE.md)

- **Lazy / feature-gated extras:** `optuna` (`optimization`) and `scipy` (`simulation`) stay lazy-imported and feature-gated; numpy-only core must import without them. New IVP knobs default to `None`/`False`.
- **Explicit path stays deterministic:** `ivp_options=None` and `--solver fixed` must remain byte-for-byte unchanged (dataset generation depends on it). Do not regress the explicit dataset generator.
- **Parity gate is the hard correctness bar:** `tests/test_ivp_parity.py` must stay green before any accuracy or default-promotion claim.
- **Conventions:** frozen dataclasses + `dataclasses.replace` (no mutation); kw-only flux/param fns; `*_clipping_*` reported as diagnostics; **no silent `max(0.0, …)` guards** in new derivative/metric paths.
- **Imports:** absolute `greenflux.` imports; acyclic layering (`systems` must not import `projects`/`analysis`).
- **Process:** planning artifacts track to standard `.git`; commits end with the project `Co-Authored-By` trailer.

## Sources

### Primary (HIGH confidence)
- `src/greenflux/analysis/multiperiod_calibration.py` (read fully) — staged Optuna driver, parameter groups, objective
- `src/greenflux/analysis/greenlight_periods.py` (read fully) — `validate_greenlight_periods`, period splitting; the missing `ivp_options` passthrough
- `src/greenflux/analysis/optimization.py` (read fully) — `optimize_bounded_parameters_optuna`, lazy optuna import
- `src/greenflux/analysis/greenlight_validation.py` (read: signature `:479-514`, IVP branch `:629-643`, metrics/dynamic_metrics `:90-260`, split harness `:1515-1556`)
- `examples/audit_calibration_out_of_sample.py` (read fully) — 14-window OOS audit
- `examples/calibrate_greenlight_multi_period.py`, `examples/calibrate_greenlight_real_data.py`, `examples/compare_project_solvers.py` (read fully)
- `src/greenflux/cli.py` (read solver args `:32-35`), `src/greenflux/projects/runs.py` (solver wiring grep)
- `docs/numerical_solvers.md` (read fully) — benchmark table, "14-window strided audit", venting-needle language, substeps=1 baseline
- `.planning/REQUIREMENTS.md`, `.planning/STATE.md`, `.planning/ROADMAP.md`, `CLAUDE.md` (read)
- `tests/test_multiperiod_calibration.py`, `tests/test_projects.py` (read relevant sections) — no CLI default assertion found
- `uv run python -c "import optuna,scipy,numpy"` → optuna 4.9.0, scipy 1.17.1, numpy 2.4.6 [VERIFIED]

### Secondary (MEDIUM confidence)
- `src/greenflux/analysis/clipping_stress.py` (read fully) — high-humidity window selection
- `src/greenflux/projects/schema.py` (grep: `GreenhouseCalibrationProfile` `:750`), `examples/export_greenlight_calibrated_projects.py` (read head) — promotion mechanism

### Tertiary (LOW confidence)
- Empirical thresholds (115% drift, ≤15% degradation, trial cost) — knowable only by running; captured as A1–A3.

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH — no new packages; versions verified installed.
- Architecture / wiring points: HIGH — every call site read directly; the IVP seam already exists from Phase 4.
- Pitfalls: HIGH — drawn from STATE.md decisions and docs; empirical gate outcomes (A1–A3) are genuinely unknown until run.

**Research date:** 2026-06-22
**Valid until:** 2026-07-22 (stable; internal codebase, no fast-moving external deps)
