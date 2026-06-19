# Phase 3: Parity Harness - Pattern Map

**Mapped:** 2026-06-19
**Files analyzed:** 3 (1 test module, 1 optional harness helper, 1 config edit)
**Analogs found:** 3 / 3

## File Classification

| New/Modified File | Role | Data Flow | Closest Analog | Match Quality |
|-------------------|------|-----------|----------------|---------------|
| `tests/test_ivp_parity.py` (NEW) | test | transform (compare two trajectories) | `tests/test_greenhouse_unit_ode.py` (esp. `:143`, `:186`) | exact |
| `tests/_parity_harness.py` (OPTIONAL NEW — or inline `_underscore` helpers) | test-helper/utility | transform (record slice → shared closure → dual-path run) | `tests/test_greenhouse_unit_ode.py` factory helpers + `greenlight_validation.py:556-578` substep shape | role-match (mirror shape only, do NOT call `_inputs_from_record` — D-03) |
| `pyproject.toml [tool.pytest.ini_options]` (MODIFIED — first markers block) | config | — | no existing analog (first markers block in repo) | no-analog (see below) |

Per `.planning/codebase/TESTING.md`: repo uses `unittest.TestCase` subclasses named `<Area>Test` with module-level `_underscore` factory helpers (NOT pytest fixtures, NO conftest). Follow that — `class IVPParityTest(unittest.TestCase)` with helpers `_load_unit`, `_window_records`, `_shared_schedule`, `_gold_standard`, `_run_ivp`.

## Pattern Assignments

### `tests/test_ivp_parity.py` (test, transform)

**Analog:** `tests/test_greenhouse_unit_ode.py` — the existing IVP-vs-fixed-step parity precedent. The parity suite is a hardened, real-forcing, 9-state-tolerance-table generalization of `test_adaptive_climate_ivp_tracks_fixed_step_for_smooth_window` (`:143`).

**Imports pattern** (`tests/test_greenhouse_unit_ode.py:1-24`):
```python
import unittest
from dataclasses import replace
from greenflux.constants import kelvin_to_celsius
from greenflux.equations.psychrometrics import saturated_vapour_pressure, saturation_relaxation_flux
from greenflux.simulators import ScipyIVPOptions, simulate_fixed_step
from greenflux.systems import (
    GREENHOUSE_UNIT_CLIMATE_STATE_NAMES,
    GreenhouseUnitInputs,
    simulate_greenhouse_unit_climate_ivp,
    simulate_greenhouse_unit_ivp,
)
```
Add for this phase (verified surfaces): `from greenflux.projects.store import load_project`; `from greenflux.projects.builder import build_greenhouse_unit, initial_greenhouse_unit_state`; `from greenflux.io.calibration_data import load_greenlight_raw_records`; `from greenflux.analysis.clipping_stress import select_high_humidity_windows`. Absolute `greenflux.` imports only (convention). Tests sit OUTSIDE the acyclic layering, so importing `projects`/`analysis`/`io` from a test is fine.

**Core dual-path + comparison pattern** (generalize `tests/test_greenhouse_unit_ode.py:143-184`):
```python
def schedule(_time_s, _state):           # signature (time_s, state) -> GreenhouseUnitInputs
    return GreenhouseUnitInputs(...)

adaptive = simulate_greenhouse_unit_climate_ivp(
    unit, initial_state=initial, input_schedule=schedule,
    start_s=0.0, stop_s=600.0, t_eval_s=(0.0, 300.0, 600.0),
    options=ScipyIVPOptions(method="RK45", relative_tolerance=1e-8, absolute_tolerance=1e-10),
)
fixed = simulate_fixed_step(
    unit, initial_state=initial, input_schedule=schedule,
    start_s=0.0, stop_s=600.0, dt_s=1.0,
)
self.assertTrue(adaptive.ivp_result.success, adaptive.ivp_result.message)
self.assertAlmostEqual(adaptive.final_state.air_temperature_k, fixed.final_state.air_temperature_k, delta=1.0e-3)
```
Generalize to: real Bleiswijk forcing (the SAME `schedule` closure on both sides — D-02), a per-state max-abs-deviation tolerance loop over EVERY `t_eval` point (not just `final_state`), compared **by named field** (`adaptive.states[k].thermal_mass_temperature_k` vs gold state field — never raw vector index, Landmine 3).

**Per-state tolerance loop** (generalized from `:174-184`):
```python
TOL_24H = {"air_temperature_k": 0.05, "vapour_pressure_pa": 5.0, "co2_mg_m3": 5.0,
           "thermal_mass_temperature_k": 0.1, "moisture_buffer_vapour_pressure_pa": 5.0}
for k, t in enumerate(t_eval):
    a, g = ivp.states[k], gold_state_at(t)
    for field, tol in TOL_24H.items():
        self.assertLessEqual(abs(getattr(a, field) - getattr(g, field)), tol, f"{installation} {field} drift at t={t}")
```
72 h test reuses identical machinery with `TOL_72H = {k: 3*v}` and `@pytest.mark.slow`.

**Unit construction (Landmine 1 — do NOT use `build_greenlight_project`):**
```python
project = load_project(f"projects/greenlight_{installation.lower()}_bleiswijk/project.json")
unit = build_greenhouse_unit(project)                              # builder.py:85 — nodes ENABLED via JSON
assert unit.parameters.thermal_mass_node_enabled and unit.parameters.moisture_buffer_node_enabled
initial = initial_greenhouse_unit_state(                          # builder.py:91, kw-only
    project,
    air_temperature_c=records[0].indoor_temperature_c,
    relative_humidity_percent=records[0].indoor_relative_humidity_percent,
    co2_ppm=records[0].indoor_co2_ppm,
)
```

**Data guard** (TESTING.md data-dependent convention): `@unittest.skipUnless(Path("data/raw/greenlight_led_hps").exists(), "Bleiswijk data absent")` — but the gating CI must have the data.

### `tests/_parity_harness.py` (test-helper, transform) — optional; may inline as `_underscore` helpers

**Analog (shape only):** `simulate_greenlight_open_loop` substep loop `greenlight_validation.py:549-578`. **D-03: do NOT modify the replay and do NOT import `_inputs_from_record`** — mirror its *shape* harness-locally.

**Shared closure pattern** (mirrors `:556-570`, signature from `simulators/core.py:14` `InputSchedule = Callable[[float, StateT], InputsT]`):
```python
def _shared_schedule(unit, records, *, installation):
    interval_inputs = _build_interval_inputs(unit, records)   # one GreenhouseUnitInputs per interval
    t0 = records[0].time_s
    interval_s = records[1].time_s - records[0].time_s        # verified == 300.0
    def schedule(time_s, state):                              # (time_s, state) -> GreenhouseUnitInputs
        idx = min(int((time_s - t0) // interval_s), len(interval_inputs) - 1)
        return interval_inputs[idx]                           # forcing constant per interval (D-04)
    return schedule
```
`GreenhouseUnitInputs` is forcing-only; state-driven flows (ventilation, condensation, transpiration) re-evaluate inside the derivative/`step` from `state`, so a forcing-only piecewise-constant closure IS D-04's semantics.

**Gold-standard driver** (reuse `simulate_fixed_step`, `core.py:69`, with `dt_s = interval_s/300 = 1.0`):
```python
gold = simulate_fixed_step(
    unit, initial_state=initial, input_schedule=schedule,     # SAME closure
    start_s=records[0].time_s, stop_s=records[-1].time_s,
    dt_s=(records[1].time_s - records[0].time_s) / 300,       # 300/300 = 1.0 s == integration_substeps=300
)
```
Because the closure already holds forcing piecewise-constant per 300 s interval, a flat `dt_s=1.0` run reproduces the replay's substep semantics WITHOUT calling `simulate_greenlight_open_loop`. `SimulationResult.steps()` (`core.py:55`) yields per-step records (skips index 0); `.states()` / `.final_state` / `.times_s` are the comparison handles. Sample gold at the record grid (Landmine 5: prefer interval-by-interval re-seeding, or match `abs(t_gold - t_eval) < 1e-6`).

**Window discovery / record loading** (reuse, D-06):
```python
records = load_greenlight_raw_records(...)                    # io/calibration_data.py:295
windows = select_high_humidity_windows(records, period_days=1.0, top_n=3)  # clipping_stress.py:45
# HumidityStressWindow exposes .start_s/.stop_s/.initial_indoor_* (clipping_stress.py:11-26)
```
Pin discovered start/duration per installation with a provenance comment; assert each pinned window is still non-clipping at runtime (D-06 smoothness guard).

### `pyproject.toml [tool.pytest.ini_options]` (config) — see "No Analog Found"

## Shared Patterns

### Schedule signature (the integration spine — D-02)
**Source:** `src/greenflux/simulators/core.py:14` — `InputSchedule = Callable[[float, StateT], InputsT]`; consumed identically by `simulate_fixed_step` (`core.py:99,103`) and the IVP derivatives (`greenhouse_unit_ode.py:754,759,796,801`).
**Apply to:** both paths — ONE closure object fed to both. This is the non-negotiable correctness spine.
```python
def schedule(time_s: float, state: GreenhouseUnitState) -> GreenhouseUnitInputs: ...
```

### Clip / conservation zero-count reads (PAR-03)
**Source:** IVP — `GreenhouseUnitClimateIVPResult.{vapour_pressure,co2,local_co2}_clipping_event_count` (`greenhouse_unit_ode.py:774-781`, populated by `_climate_clip_event_counts` at `:724`). Explicit — `GreenhouseUnitFluxes.{vapour_pressure_clipping_pa, vapour_pressure_supersaturation_clipping_pa, co2_clipping_mg_m3}` summed over `gold.steps()`.
**Apply to:** PAR-03 (both smooth windows) and D-06 runtime smoothness guard.
```python
assert ivp.vapour_pressure_clipping_event_count == 0
assert ivp.co2_clipping_event_count == 0
assert ivp.local_co2_clipping_event_count == 0
assert sum(s.fluxes.vapour_pressure_supersaturation_clipping_pa for s in gold.steps()) == 0.0
```
No new diagnostic plumbing — read existing fields.

### PAR-04 saturation-sink integral (unit-critical — Landmine 4)
**Source:** `equations/psychrometrics.py:18-39` `saturation_relaxation_flux` (returns **Pa/s**); `greenhouse_unit.py:485-487` `vapour_pressure_supersaturation_clipping_pa` (already **ΔPa per step**). Same `saturated_vapour_pressure` / `kelvin_to_celsius` primitives both paths use (`tests/test_greenhouse_unit_ode.py:4-6`).
**Apply to:** PAR-04 only, on a high-humidity stress window.
```python
sink_integral_pa = float(np.trapz(sink_rate_pa_s, t_eval))                              # Pa/s integrated -> Pa
clip_integral_pa = sum(s.fluxes.vapour_pressure_supersaturation_clipping_pa for s in gold.steps())  # already Pa, plain SUM
assert clip_integral_pa > 1.0                                                           # window must supersaturate
assert abs(sink_integral_pa - clip_integral_pa) / clip_integral_pa <= 0.05
```
The IVP sink is a rate (×dt via the integral); the explicit clip is already integrated (plain sum, do NOT ×dt). Getting this wrong is the single most likely PAR-04 bug.

### Canonical state ordering (Landmine 3)
**Source:** `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES` (`greenhouse_unit_ode.py:33-43`): `(air_T, vp, co2, local_co2, cover_T, screen_T, floor_T, thermal_mass_T, moisture_buffer_vp)`. Thermal-mass is index **7**, moisture-buffer **8** (not 5/6).
**Apply to:** all per-state comparisons — compare by named field on the unpacked `GreenhouseUnitState`, never by raw vector index.

### Conventions (CLAUDE.md / CONVENTIONS.md)
Frozen dataclasses, kw-only flux/builder fns (note `simulate_*` / `initial_greenhouse_unit_state` use leading `*,`), unit-suffixed names, no silent `max(0.0, …)` guards in new physics (none added here — verification only), absolute `greenflux.` imports, JSON-as-unit-source.

## No Analog Found

| File | Role | Data Flow | Reason |
|------|------|-----------|--------|
| `pyproject.toml [tool.pytest.ini_options]` markers block | config | — | TESTING.md confirms NO `[tool.pytest.ini_options]`, no markers, no conftest exist today. This is the FIRST such block — a deliberate, documented convention addition (register `slow`). No in-repo analog to copy. |

Drop-in (planner): 
```toml
[tool.pytest.ini_options]
markers = ["slow: long-running parity windows (72 h); opt-in via -m slow"]
```

## Metadata

**Analog search scope:** `tests/`, `src/greenflux/simulators/`, `src/greenflux/systems/`, `src/greenflux/analysis/`, `src/greenflux/projects/`, `src/greenflux/io/`, `src/greenflux/equations/`
**Files scanned:** 6 (read) + targeted grep across 5 modules
**Pattern extraction date:** 2026-06-19
