# Phase 3: Parity Harness - Research

**Researched:** 2026-06-19
**Domain:** Numerical ODE parity verification (SciPy `solve_ivp` vs fine-step explicit Euler) for a 9-state greenhouse climate model
**Confidence:** HIGH (all code surfaces verified against live source; tolerances/semantics locked by ROADMAP/CONTEXT)

<user_constraints>
## User Constraints (from CONTEXT.md)

### Locked Decisions
- **D-01: Real Bleiswijk measured forcing, not synthetic.** Smooth 24 h/72 h parity windows are sliced from the actual GreenLight measured records via the existing clipping/stress tooling.
- **D-02: One shared forcing closure feeds BOTH paths.** Build a single per-interval forcing/input closure from the record slice and feed the *identical* closure to the explicit fine-step gold standard AND the IVP derivative. A parity test is only valid if forcing is shared, not independently reconstructed.
- **D-03: New harness helper — do NOT modify `simulate_greenlight_open_loop`.** Shared closure + dual-path driver live in a new harness module/helper (test-scoped or a small `analysis`-level helper). Reuse the *shape* of `_inputs_from_record` (do NOT modify it; do NOT pull it into a shared production helper now — that is WIRE-01).
- **D-04: Gold-standard semantics match SC-1.** Shared closure holds forcing constant over each record interval; the explicit side sub-steps **state** at `sub_dt = dt / 300`. Mirror `greenlight_validation.py:551-559` WITHOUT calling `simulate_greenlight_open_loop`.
- **D-05: Both HPS and LED Bleiswijk.** 24 h + 72 h windows on both installations = 4 parity runs for the hard gate. Different calibration regimes can have different stiffness.
- **D-06: Pinned start times + runtime smoothness guard.** Discover smooth non-clipping windows offline via `diagnose_project_clipping_stress.py` / `select_high_humidity_windows`, hardcode start/duration per installation with a provenance comment, and assert at runtime that each pinned window is still non-clipping so silent drift fails loudly.

### Claude's Discretion (resolved in this research — see § "Discretion Resolutions")
- Gold-standard convergence proof (150/300/600 substep refinement).
- Test-cost & determinism strategy (frozen fixture vs live double-run; default suite vs slow marker).
- PAR-04 audit form (hard pytest assertion vs example) and exact 5% metric definition.

### Deferred Ideas (OUT OF SCOPE)
- Phase 4 (WIRE-01..04): wiring IVP into `simulate_greenlight_open_loop` / `project-run`, CO2 setpoint dosing in the input schedule, `numerical_diagnostics` reporting. Do NOT pull forward (D-03 keeps the replay untouched).
- Phase 5 (CAL-01..04): recalibration through IVP, default promotion. Gated on this suite passing.
- No accuracy or default-promotion claims in this phase. This is verification, not wiring.
</user_constraints>

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| PAR-01 | Automated test: IVP agrees with a fine-step (≤1 s effective) explicit gold standard on a 24 h smooth window across all nine states within tight per-state tolerances | `simulate_greenhouse_unit_ivp` (already built, 9-state) + a new fine-step gold-standard driver mirroring `greenlight_validation.py:556-559`; per-state tolerance table below; `t_eval_s` aligned to the 300 s record grid |
| PAR-02 | 72 h multi-day window, tolerances relaxed ×3, catches slow drift | Same machinery, longer slice; ×3 tolerance table; recommend slow/opt-in marker |
| PAR-03 | Clip/conservation counts zero on both paths for both smooth windows | IVP: `GreenhouseUnitIVPResult.{vapour_pressure,co2,local_co2}_clipping_event_count`. Explicit: sum `GreenhouseUnitFluxes.vapour_pressure_clipping_pa` / `vapour_pressure_supersaturation_clipping_pa` / `co2_clipping_mg_m3` over the run; assert all == 0 |
| PAR-04 | Saturation-sink audit on a high-humidity stress window: RH ≤ ~100%, smooth-sink integral matches explicit supersaturation-clip integral within 5% | `select_high_humidity_windows` for window; smooth-sink integral = ∫`saturation_relaxation_flux` dt (Pa); explicit integral = Σ`vapour_pressure_supersaturation_clipping_pa` (Pa, per record-step); compare within 5% |
</phase_requirements>

## Summary

This phase is a **pure verification harness** built on machinery that **already exists** in the repo. Phase 2 shipped the nine-state IVP derivative *and* two ready-to-use entry points — `simulate_greenhouse_unit_ivp` and `simulate_greenhouse_unit_climate_ivp` (`greenhouse_unit_ode.py:742-824`) — each of which already accepts an `input_schedule` closure, returns per-state climate trajectories at `t_eval_s`, and surfaces non-negativity clip-event counts (`vapour_pressure_clipping_event_count`, `co2_clipping_event_count`, `local_co2_clipping_event_count`). The explicit fixed-step driver `simulate_fixed_step` (`core.py:69`) consumes the *same* `input_schedule` signature `(time_s, state) -> GreenhouseUnitInputs`. The two paths are therefore structurally pre-wired to share one closure (D-02). There are even two existing precedent tests (`tests/test_greenhouse_unit_ode.py:143,186`) that compare IVP vs `simulate_fixed_step` on a smooth window with exactly the locked `rtol=1e-8, atol=1e-10` — the parity suite is a hardened, real-forcing, 9-state-tolerance-table generalization of that pattern.

The **only genuinely new code** is: (1) a shared per-interval forcing closure built from a sliced Bleiswijk record window, (2) a fine-step explicit *gold-standard driver* that holds forcing constant per 300 s record interval but sub-steps **state** at `dt/300` (mirroring `greenlight_validation.py:556-559` without calling the replay — D-03/D-04), (3) the comparison + clip/conservation assertions, and (4) the PAR-04 saturation-sink integral audit. The record interval is verified at **300 s** (so `dt/300 = 1 s`, satisfying PAR-01's "≤1 s"), and the real data is present under `data/raw/greenlight_led_hps`.

**Primary recommendation:** Add a small test-scoped harness module (`tests/_parity_harness.py` or helpers in a new `tests/test_ivp_parity.py`) that: builds the unit from the **committed `projects/greenlight_{hps,led}_bleiswijk/project.json`** (NOT `build_greenlight_project`, which leaves the two new nodes disabled — see Landmine 1), loads records via `load_greenlight_raw_records`, slices a pinned window, constructs one shared per-interval closure, runs `simulate_greenhouse_unit_ivp` with `t_eval_s` = the record grid, runs the fine-step gold standard over the same closure, and asserts the per-state tolerance table + zero clip counts. Keep the 24 h windows in the default suite; gate the 72 h windows behind a `@pytest.mark.slow` opt-in marker (documented so the gate is never silently skipped). Make PAR-04 a hard pytest assertion.

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Shared per-interval forcing closure | Test harness (`tests/`) | `analysis` (optional small helper) | D-03 forbids touching the replay; closure mirrors the *shape* of `_inputs_from_record` but is harness-local |
| Fine-step explicit gold standard | Test harness | `simulators.core` (reuses `simulate_fixed_step` OR a manual sub-step loop) | Gold standard is a verification artifact, not production physics |
| Adaptive IVP integration | `simulators.scipy` + `systems.greenhouse_unit_ode` (existing) | — | `simulate_greenhouse_unit_ivp` already does pack/unpack + `solve_ivp` + clip counts |
| Window discovery | `analysis.clipping_stress` + `examples/diagnose_project_clipping_stress.py` (existing) | Test harness (pins results) | Offline discovery (D-06); test only re-asserts non-clipping |
| Per-state comparison + tolerance gate | Test harness | — | Pure verification logic |
| Clip/conservation zero-count assertion | Test harness reads existing diagnostics | `systems.greenhouse_unit` (flux fields), `greenhouse_unit_ode` (event counts) | No new diagnostic plumbing needed |
| PAR-04 saturation-sink integral audit | Test harness | `equations.psychrometrics.saturation_relaxation_flux`, `GreenhouseUnitFluxes.vapour_pressure_supersaturation_clipping_pa` | Both quantities already exist; harness integrates them |

## Standard Stack

This is an internal-physics phase. No new third-party packages are introduced. The relevant stack is the existing repo dependency set.

### Core
| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| `scipy` | 1.17.1 (verified installed; `simulation` extra) | `solve_ivp` adaptive integration | Already the IVP backend (`simulators/scipy.py`) |
| `numpy` | ≥1.24 (sole hard dep) | State vectors, per-state tolerance comparison, integral accumulation | Project core |
| `pytest` | ≥7 (`dev` extra) | Test runner; discovers `unittest.TestCase` natively | Canonical test command per TESTING.md |
| `pandas`/`xarray` | `data` extra | `load_greenlight_raw_records` CSV joining | Already required to load Bleiswijk records |

**Installation / run command (verified against TESTING.md):**
```bash
# Parity suite needs simulation (scipy) + data (record loading) extras:
uv run --extra dev --extra simulation --extra data python -m pytest -q tests/test_ivp_parity.py
# Default fast subset (24 h only):
uv run --extra dev --extra simulation --extra data python -m pytest -q tests/test_ivp_parity.py -m "not slow"
# Full gate incl. 72 h:
uv run --extra dev --extra simulation --extra data python -m pytest -q tests/test_ivp_parity.py
```

### Alternatives Considered
| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| `simulate_fixed_step` with a wrapped sub-stepping schedule | A hand-rolled `for sub in range(300)` loop calling `unit.step(dt_s=dt/300)` | Hand-rolled loop is the *exact* mirror of `greenlight_validation.py:556-559`; `simulate_fixed_step` with `dt_s=dt/300` over the full window also works because the shared closure already holds forcing constant per interval. **Recommendation: drive the explicit gold standard with `simulate_fixed_step(unit, ..., dt_s=interval_s/300)` because the shared closure makes forcing piecewise-constant per interval automatically — this is simplest and avoids re-implementing the sub-step loop.** See Pattern 2. |
| Loading via `build_greenlight_project` | Loading committed `project.json` via `load_project` | `build_greenlight_project` leaves `thermal_mass_node_enabled`/`moisture_buffer_node_enabled` **False** → only 7 states move → parity would be vacuous. Use `load_project` (Landmine 1). |

## Architecture Patterns

### System Architecture Diagram

```
                        projects/greenlight_{hps,led}_bleiswijk/project.json
                                          |  load_project + build_greenhouse_unit
                                          v
   load_greenlight_raw_records  -->  GreenhouseUnit (9-state, nodes ENABLED, dynamic condensation ON)
   (Bleiswijk records, dt=300s)        |
            |                           |
   slice pinned window (D-06)          initial_greenhouse_unit_state(record[0])
            |                           |
            v                           v
   ┌─────────────────────────────────────────────────────────────────┐
   │ SHARED per-interval forcing closure  schedule(time_s, state)      │  <-- ONE object, D-02
   │   forcing held constant within each 300 s record interval;        │
   │   state-driven flows re-evaluate per call (mirrors :556-559)      │
   └───────────────┬───────────────────────────────┬──────────────────┘
                   |                                |
        EXPLICIT GOLD STANDARD              ADAPTIVE IVP
   simulate_fixed_step(dt=300/300=1s)   simulate_greenhouse_unit_ivp(
   over the window                         rtol=1e-8, atol=1e-10 (9-vec),
   (== integration_substeps=300)           t_eval_s = record grid)
                   |                                |
          states @ record grid              states @ t_eval (same grid)
                   |                                |
                   └────────────► COMPARE ◄─────────┘
                        per-state |IVP - explicit| ≤ tolerance table
                        clip counts == 0 on BOTH paths (PAR-03)
                        PAR-04: ∫sink ≈ Σsupersat-clip within 5%
```

File-to-responsibility mapping is in the Architectural Responsibility Map above; the diagram shows data flow only.

### Recommended Project Structure
```
tests/
├── test_ivp_parity.py        # NEW: the parity gate (PAR-01..04). unittest.TestCase style.
└── _parity_harness.py        # OPTIONAL NEW: shared-closure builder + gold-standard driver +
                              #   per-state comparison helpers (keep test-scoped, D-03).
                              #   Alternatively inline as module-level _underscore helpers in
                              #   test_ivp_parity.py per the repo's factory-helper convention.
```
Per TESTING.md the repo uses **module-level underscore factory helpers**, not pytest fixtures, and `unittest.TestCase` classes named `<Area>Test`. Follow that: `class IVPParityTest(unittest.TestCase)`, helpers `_load_unit(installation)`, `_window_records(...)`, `_shared_schedule(...)`, `_gold_standard(...)`, `_run_ivp(...)`.

### Pattern 1: Shared per-interval forcing closure (D-02/D-04)
**What:** One closure fed to both paths. Forcing (weather, actuator positions) is constant within a record interval; only state-driven flows move per evaluation.
**When to use:** Always — this is the non-negotiable correctness spine.
**Example (shape mirrors `_inputs_from_record`, does NOT call it on the IVP side):**
```python
# Source: shape derived from greenlight_validation.py:556-570 (verified) and
#         simulators/core.py:14 InputSchedule signature (verified).
def _shared_schedule(unit, records, *, installation):
    # Precompute one GreenhouseUnitInputs per record interval ("forcing constant per interval").
    # Reuse the SHAPE of _inputs_from_record but build harness-locally (D-03: do not import/modify it).
    interval_inputs = _build_interval_inputs(unit, records)   # list aligned to records[:-1]
    t0 = records[0].time_s
    interval_s = records[1].time_s - records[0].time_s        # verified == 300.0
    def schedule(time_s, state):                              # signature (time_s, state) -> GreenhouseUnitInputs
        idx = min(int((time_s - t0) // interval_s), len(interval_inputs) - 1)
        return interval_inputs[idx]                           # forcing constant per interval; state unused here
    return schedule
```
Note: `GreenhouseUnitInputs` is *forcing only* (outside weather, actuator positions, injection rates). State-driven flows (ventilation driven by inside-vs-outside, condensation driven by surface temps, transpiration) re-evaluate inside the derivative/`step` from `state`, so a forcing-only piecewise-constant closure is exactly D-04's semantics.

### Pattern 2: Fine-step explicit gold standard (D-04)
**What:** The explicit path integrated at `sub_dt = interval / 300 = 1 s`, equivalent to the replay's `integration_substeps=300`.
**When to use:** As the reference trajectory the IVP is gated against.
**Example:**
```python
# Source: simulators/core.py:69 simulate_fixed_step (verified) + greenlight_validation.py:556 sub_dt_s
gold = simulate_fixed_step(
    unit,
    initial_state=initial,
    input_schedule=schedule,          # the SAME shared closure
    start_s=records[0].time_s,
    stop_s=records[-1].time_s,
    dt_s=(records[1].time_s - records[0].time_s) / 300,   # 300 s / 300 = 1.0 s
)
```
Because the shared closure already holds forcing piecewise-constant per 300 s interval, a flat `dt_s=1.0` run over the whole window reproduces the replay's "forcing fixed per interval, state sub-stepped at dt/300" semantics without re-implementing the nested loop. **Sample the gold trajectory at the record grid** (`SimulationResult` records every step; pick the records whose `time_s` lands on the 300 s grid) so it aligns with the IVP `t_eval`.

### Pattern 3: t_eval alignment for state-by-state comparison
**What:** Pass `t_eval_s` = the record-grid timestamps so `solve_ivp` reports IVP states at exactly the points the explicit gold standard is sampled.
**Why:** `simulate_ivp` validates `t_eval` is within `[start, stop]` and strictly increasing (`scipy.py:148-153`). Without `t_eval`, `solve_ivp` returns solver-chosen step points that won't line up with the explicit grid; with `dense_output` you'd interpolate (extra error source). **Use `t_eval`, not `dense_output`**, for a clean per-state comparison.
```python
t_eval = tuple(r.time_s for r in records)   # strictly increasing 300 s grid
ivp = simulate_greenhouse_unit_ivp(unit, initial_state=initial, input_schedule=schedule,
        start_s=t_eval[0], stop_s=t_eval[-1], t_eval_s=t_eval,
        options=ScipyIVPOptions(method="RK45", relative_tolerance=1e-8,
                                absolute_tolerance=_atol_vector_9()))
# ivp.states is a tuple[GreenhouseUnitState, ...] aligned to t_eval (unpacked per column).
```

### Anti-Patterns to Avoid
- **Two independently constructed forcings.** Reconstructing forcing separately for each path defeats the test (CONTEXT § Specific Ideas). One closure only.
- **Using `build_greenlight_project`.** It does not enable the two new nodes → 7-state vacuous parity (Landmine 1).
- **Comparing at solver-chosen IVP points.** Misaligned grids; always pin `t_eval` to the record grid.
- **Scalar `atol`.** `atol=1e-10` as a scalar is *accepted* but does not exercise SOLV-01's per-state-vector path and gives the same loose tolerance to a ~290 K temperature and a ~5 mg/m³ CO2 increment. Pass a **9-vector** atol sized to the climate state magnitudes (Landmine 2). (Note: `simulate_greenhouse_unit_ivp` integrates the *full* state incl. crop; the atol-vector length must match the *full* vector, not 9 — see Landmine 2.)

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Pack/unpack state ↔ flat vector | A new 9-vector serializer | `pack_greenhouse_unit_state` / `unpack_greenhouse_unit_state` (existing) | Already the agreed ordering both paths use; re-implementing risks ordering drift (Landmine 3) |
| Adaptive integration wrapper | A direct `solve_ivp` call | `simulate_greenhouse_unit_ivp` (existing) | Already does atol-length validation, clip-count accumulation, unpack-to-states |
| Clip-count reading on IVP | Re-deriving from raw states | `result.{vapour_pressure,co2,local_co2}_clipping_event_count` (existing) | Phase 2 already surfaces these (`_climate_clip_event_counts`) |
| Explicit supersaturation clip integral | Recomputing saturation crossings | Sum `step.fluxes.vapour_pressure_supersaturation_clipping_pa` over `SimulationResult.steps()` | The fixed-step path already records this per step (`greenhouse_unit.py:485-487`) |
| Smooth-sink flux | Re-deriving `(vp-svp)/tau` | `saturation_relaxation_flux(vp, svp, tau_sat_s)` (existing) | Same primitive the derivative uses (parity by construction, D-03) |
| Window discovery | A new smoothness scanner | `select_high_humidity_windows` / `diagnose_project_clipping_stress.py` (existing) | D-06 mandates reusing these |

**Key insight:** ~90% of this phase is *wiring existing, verified components together in a test*. The risk is not missing libraries — it's the four landmines below (node enablement, atol sizing, vector ordering, integral units).

## Discretion Resolutions

### 1. Gold-standard convergence proof (recommended, cheap)
**Recommendation: add ONE lightweight convergence test, separate from the parity gate, that proves `integration_substeps=300` is converged.** Run the explicit gold standard at `dt = interval/150`, `interval/300`, `interval/600` on the **24 h HPS window only** (cheapest), and assert the 300 vs 600 trajectory difference is **well within** (recommend ≤ 1/5 of) the per-state 24 h tolerances, and that 150→300 and 300→600 differences shrink (Richardson-style monotone convergence). 

**Shape / location:** a dedicated `test_gold_standard_is_converged` in `test_ivp_parity.py`, marked `@pytest.mark.slow` if it adds meaningful cost (3 explicit runs). **Pass criterion:** `max_state |traj_600 - traj_300| ≤ 0.2 × tolerance_24h[state]` for every state, AND `|traj_300 - traj_150| > |traj_600 - traj_300|` (error decreasing). This proves the reference is on the converged plateau, so a parity failure indicts the IVP derivative — not an under-resolved gold standard. **Run on one window/installation** (the derivative is shared; only stiffness differs, and the 24 h HPS window is representative); full 4-way convergence is unnecessary cost. [CITED: greenlight_validation.py:556 sub-step semantics; ASSUMED for the 1/5 factor — a conservative engineering margin, planner may tune]

### 2. Test cost & determinism strategy
**Investigated repo conventions (verified):** TESTING.md states there is **no `conftest.py`, no `[tool.pytest.ini_options]`, and no committed pytest markers** — discovery is default and tests are `unittest.TestCase` subclasses. There is **no existing `slow`/opt-in marker convention** to match; this phase would introduce the first one.

**Recommendation: live double-run, not a frozen fixture; 24 h in default suite, 72 h behind an opt-in marker.**
- **Live double-run (not a golden fixture).** A frozen golden-trajectory fixture would be fast but carries staleness risk: any legitimate physics change (or a Phase-5 recalibration) silently invalidates it, and the fixture cannot detect IVP-vs-explicit *divergence* — only IVP-vs-frozen. For a **correctness gate**, faithfulness beats speed. Re-running both paths every time is the whole point of the gate.
- **Cost estimate:** 24 h = 288 record intervals × 300 sub-steps = ~86k explicit `step` calls per window per installation; the IVP side is adaptive (typically far fewer). 24 h × (HPS+LED) is acceptable for the default suite. 72 h triples this (~260k explicit steps × 2) — the expensive part.
- **Marker:** introduce `@pytest.mark.slow`. Register it to avoid `PytestUnknownMarkWarning` by adding to `pyproject.toml`:
  ```toml
  [tool.pytest.ini_options]
  markers = ["slow: long-running parity windows (72 h); opt-in via -m slow"]
  ```
  This is the **first** `[tool.pytest.ini_options]` block (TESTING.md confirms none exists) — flag it for the planner as a deliberate, documented addition. Default `pytest tests/` then runs 24 h windows + the lightweight convergence check; `pytest -m slow` (or full run without `-m "not slow"`) adds the 72 h gate.
- **Never silently skip the gate.** Document in the test module docstring and in the phase VERIFICATION that the 72 h gate must be run in CI / before any Phase 4 work; the marker is for local dev speed, not for excusing the gate. The 24 h windows alone already exercise all nine states on both installations.

[VERIFIED: codebase — TESTING.md, pyproject.toml grep confirmed no markers/ini_options/conftest]

### 3. PAR-04 audit form & exact metric
**Recommendation: a hard pytest assertion** (not a diagnostic-only script) so the 5% bound actually gates — matching the CONTEXT recommended default. Run it on a high-humidity stress window discovered via `select_high_humidity_windows`.

**Two assertions:**
1. **RH guard:** on the IVP trajectory, `RH = vapour_pressure_pa / saturated_vapour_pressure(air_temperature_c)` never materially exceeds 1.0. Recommend `assert max_RH ≤ 1.0 + epsilon` with `epsilon ≈ 0.02` (2% — "materially"). RH computed from the unpacked `GreenhouseUnitState` via `saturated_vapour_pressure(kelvin_to_celsius(air_temperature_k))` (same primitive both paths use).
2. **Integral match within 5%:**
   - **Smooth-sink integral (IVP side):** time-integral of the relaxation sink the derivative applies. Units: the sink rate is **Pa/s** (`saturation_relaxation_flux` returns Pa/s); integrated over the window gives **Pa** (cumulative vapour-pressure removed). Accumulate as `∫ saturation_relaxation_flux(vp(t), svp(T(t)), tau_sat_s) dt` evaluated on the IVP trajectory. Practically, evaluate the flux at each `t_eval` point on the IVP states and integrate with the trapezoidal rule over the record grid (`numpy.trapz(flux_pa_s, t_eval_s)` → Pa).
   - **Explicit supersaturation-clip integral (gold side):** the fixed-step path records `vapour_pressure_supersaturation_clipping_pa` **per record step** — this is already a Δ(vapour pressure) removed *that step* (Pa, not Pa/s; `greenhouse_unit.py:485-487` computes `floored_next_vapour_pressure - saturation_vapour_pressure_pa`). The window total is the **plain sum** `Σ step.fluxes.vapour_pressure_supersaturation_clipping_pa` over `gold.steps()` (Pa). Do NOT multiply by dt — it is already an integrated per-step removal.
   - **Comparison:** `abs(sink_integral_pa - clip_integral_pa) / max(clip_integral_pa, eps) ≤ 0.05`. Guard against a degenerate window where both integrals are ~0 (then the test is vacuous) — assert the explicit clip integral is non-trivially positive first (e.g. `> some_floor_pa`), so PAR-04 actually exercises the saturation regime. Pick a window where the explicit path *does* supersaturate (that is the point of a high-humidity stress window).

**Unit landmine:** the IVP sink is a **rate (Pa/s)** integrated over time → Pa; the explicit clip is **already a per-step ΔPa** summed → Pa. Both end in Pa and are comparable, but the IVP side needs `× dt` (via the integral) and the explicit side does **not**. Getting this wrong is the single most likely PAR-04 bug. [VERIFIED: psychrometrics.py:18-39 returns Pa/s; greenhouse_unit.py:485-487 returns ΔPa]

## Per-State Tolerance Table (drop-in)

24 h tolerances are locked by ROADMAP SC-1. 72 h = ×3 (SC-2). Only five states have explicit tolerances in the SCs; the other four climate states (`local_co2`, cover/screen/floor temperatures) and the crop states are not individually toleranced by the SCs — recommend toleranced sensibly (see notes) so a regression there still fails, but the **gate** is the five locked states.

| State (index) | Field | 24 h tolerance | 72 h tolerance (×3) | Source |
|---------------|-------|----------------|---------------------|--------|
| 0 | `air_temperature_k` | 0.05 K | 0.15 K | SC-1 (locked) |
| 1 | `vapour_pressure_pa` | 5 Pa | 15 Pa | SC-1 (locked) |
| 2 | `co2_mg_m3` | 5 mg/m³ | 15 mg/m³ | SC-1 (locked) |
| 7 | `thermal_mass_temperature_k` | 0.1 K | 0.3 K | SC-1 (locked) |
| 8 | `moisture_buffer_vapour_pressure_pa` | 5 Pa | 15 Pa | SC-1 (locked) |
| 3 | `local_co2_mg_m3` | (recommend 5 mg/m³) | (15) | ASSUMED — mirror global CO2; planner may relax |
| 4–6 | cover/screen/floor `*_temperature_k` | (recommend 0.1 K) | (0.3) | ASSUMED — same scale as thermal mass; relaxation states |

**Comparison form:** `assert abs(ivp_state[i] - gold_state[i]) <= tol[i]` for every `t_eval` point (not just the final point — drift can appear mid-window), for every state, on both installations. Use the **max absolute deviation over the whole trajectory** per state for a clear failure message.

## Runtime State Inventory

Not a rename/refactor/migration phase — greenfield test code only. No stored data, live-service config, OS-registered state, secrets/env vars, or build artifacts are mutated. **None — verified: this phase adds test modules and (optionally) a `[tool.pytest.ini_options]` markers block; it changes no runtime/persisted state.**

## Common Pitfalls

### Landmine 1: `build_greenlight_project` leaves the two new nodes DISABLED
**What goes wrong:** Building the unit with `build_greenlight_project("HPS")` (used inside `simulate_greenlight_open_loop`) does **not** set `thermal_mass_node_enabled` or `moisture_buffer_node_enabled` (both default `False` in `GreenhouseUnitParameters`). States 7–8 then stay pinned to air values, condensation states 4–6 don't move (dynamic condensation off), and the "9-state parity" is a vacuous 7-state (really ~3 moving) check.
**Why:** `build_greenlight_project` constructs a bare `CropDefinition(crop_type="tomato")` with no node flags; the node flags + dynamic-condensation calibration live **only** in the committed `projects/greenlight_{hps,led}_bleiswijk/project.json` (verified: `thermal_mass_node_enabled: true`, `moisture_buffer_node_enabled: true`, `dynamic_condensation_enabled: true`).
**How to avoid:** Build the unit from the committed JSON:
```python
from greenflux.projects.store import load_project
from greenflux.projects.builder import build_greenhouse_unit, initial_greenhouse_unit_state
project = load_project(f"projects/greenlight_{inst.lower()}_bleiswijk/project.json")
unit = build_greenhouse_unit(project)          # nodes + dynamic condensation ENABLED
initial = initial_greenhouse_unit_state(project,
            air_temperature_c=records[0].indoor_temperature_c,
            relative_humidity_percent=records[0].indoor_relative_humidity_percent,
            co2_ppm=records[0].indoor_co2_ppm)
```
**Warning signs:** thermal-mass / moisture-buffer deviations are *exactly* zero across the window (states never leave their seed), or `unit.parameters.thermal_mass_node_enabled is False`. Add an explicit `assert unit.parameters.thermal_mass_node_enabled and unit.parameters.moisture_buffer_node_enabled` at the top of the harness.

### Landmine 2: atol vector length must match the FULL state vector, not 9
**What goes wrong:** `simulate_greenhouse_unit_ivp` packs the **full** state (9 climate + 7 crop scalars + 2×`n_dev` fruit arrays) via `pack_greenhouse_unit_state`. `simulate_ivp` validates `atol.ndim == 1 and atol.size != y0.size → ValueError` (`scipy.py:144-147`). A 9-length atol vector will **raise**.
**How to avoid:** Either (a) use `simulate_greenhouse_unit_climate_ivp` (9-state only, crop treated as frozen template — cheaper and matches the SC framing of "nine states"), passing a true 9-vector atol; or (b) use the full `simulate_greenhouse_unit_ivp` and size atol to `len(greenhouse_unit_state_names(unit))`, or simply pass a **scalar** `atol=1e-10` (accepted, applies to all). **Recommendation: use `simulate_greenhouse_unit_climate_ivp` with a 9-vector atol** — the SCs are about the nine climate states, crop drift is not toleranced, and it directly exercises SOLV-01's per-state vector. Compare its `.states` (9-state `GreenhouseUnitState` with the crop template) against the gold standard's climate fields.
**Recommended 9-vector atol** (matched to state magnitudes, all ≤ the locked atol where it matters; planner may tune):
```python
# air T~290K, vp~1000-2500Pa, co2~700-1200 mg/m3, local_co2 ~same, cover/screen/floor T~285-295K,
# thermal_mass T~290K, moisture_buffer vp~1000-2500Pa
atol9 = np.array([1e-10, 1e-10, 1e-10, 1e-10, 1e-10, 1e-10, 1e-10, 1e-10, 1e-10])
```
The locked `atol=1e-10` is uniform; a uniform 9-vector is the faithful drop-in. (A magnitude-scaled vector is an optional refinement, not required by the SCs.)
**Note:** `simulate_greenhouse_unit_climate_ivp`'s clip-count fields are the same three (`vapour/co2/local_co2`) needed for PAR-03.

### Landmine 3: pack/unpack vector ordering for comparison
**What goes wrong:** Comparing the IVP `result.states[:, i]` *raw vector* against an explicit-state field by guessed index → silent off-by-one (e.g. comparing CO2 against local-CO2).
**Why:** The canonical order is `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES = (air_T, vp, co2, local_co2, cover_T, screen_T, floor_T, thermal_mass_T, moisture_buffer_vp)` (verified `greenhouse_unit_ode.py:33-43`). Thermal-mass is index **7**, moisture-buffer is **8** — NOT 5/6.
**How to avoid:** Both paths return rich `GreenhouseUnitState` dataclasses — **compare by named field, never by raw vector index.** `ivp.states[k].thermal_mass_temperature_k` vs `gold_state_at(t_k).thermal_mass_temperature_k`. The unpack already maps indices to names correctly; lean on it.

### Landmine 4: explicit clip integral is already integrated (PAR-04)
Covered in Discretion Resolution 3. `vapour_pressure_supersaturation_clipping_pa` is a per-step ΔPa already — **sum it, don't multiply by dt**; the IVP sink rate (Pa/s) **must** be integrated over time. Mixing these scales the comparison by ~dt and the 5% bound becomes meaningless.

### Landmine 5: gold-standard sampling must land on the record grid
**What goes wrong:** `simulate_fixed_step(dt_s=1.0)` records every 1 s step; comparing against the IVP `t_eval` (300 s grid) requires picking the gold records at multiples of 300 s. Floating accumulation of `time_s += 1.0` over 86k steps can drift the matched timestamp slightly.
**How to avoid:** Match gold records to `t_eval` by nearest-time (or assert exact equality with a small `abs(t_gold - t_eval) < 1e-6`). Cleaner: integrate the gold standard **interval-by-interval** (re-seed each 300 s interval from the previous interval's end state, 300 sub-steps each) so the interval boundary states are exact — this is the literal `greenlight_validation.py:556-559` loop. Either is fine; the interval-by-interval loop is the most faithful to D-04 and avoids the sampling question entirely.

## Code Examples

### Reading clip/conservation counts on both paths (PAR-03)
```python
# IVP side (existing fields) — Source: greenhouse_unit_ode.py:86-88, 119-122 (verified)
assert ivp.vapour_pressure_clipping_event_count == 0
assert ivp.co2_clipping_event_count == 0
assert ivp.local_co2_clipping_event_count == 0

# Explicit side — Source: greenhouse_unit.py:206,232,242,484-498 + core.py:55 steps() (verified)
total_vp_clip   = sum(s.fluxes.vapour_pressure_clipping_pa for s in gold.steps())
total_sat_clip  = sum(s.fluxes.vapour_pressure_supersaturation_clipping_pa for s in gold.steps())
total_co2_clip  = sum(s.fluxes.co2_clipping_mg_m3 for s in gold.steps())
assert total_vp_clip == 0.0 and total_sat_clip == 0.0 and total_co2_clip == 0.0
# (On a SMOOTH window all are zero — PAR-03. On the PAR-04 stress window, total_sat_clip > 0 by design.)
```

### Per-state comparison over the trajectory (PAR-01/02)
```python
# Source: existing precedent tests/test_greenhouse_unit_ode.py:174-184 (verified), generalized.
TOL_24H = {"air_temperature_k": 0.05, "vapour_pressure_pa": 5.0, "co2_mg_m3": 5.0,
           "thermal_mass_temperature_k": 0.1, "moisture_buffer_vapour_pressure_pa": 5.0}
for k, t in enumerate(t_eval):
    g = gold_state_at(t)             # explicit gold standard state at this grid point
    a = ivp.states[k]                # IVP state at this grid point
    for field, tol in TOL_24H.items():
        self.assertLessEqual(abs(getattr(a, field) - getattr(g, field)), tol,
                             f"{installation} {field} drift at t={t}")
```

### PAR-04 saturation-sink integral (verified units)
```python
import numpy as np
from greenflux.constants import kelvin_to_celsius
from greenflux.equations.psychrometrics import saturated_vapour_pressure, saturation_relaxation_flux
# IVP sink rate (Pa/s) on the IVP trajectory, integrated over time -> Pa
sink_rate_pa_s = np.array([
    saturation_relaxation_flux(s.vapour_pressure_pa,
        saturated_vapour_pressure(kelvin_to_celsius(s.air_temperature_k)),
        unit.parameters.tau_sat_s)
    for s in ivp.states])
sink_integral_pa = float(np.trapz(sink_rate_pa_s, t_eval))           # Pa
# Explicit per-step supersaturation removal (already Pa) -> plain sum
clip_integral_pa = sum(s.fluxes.vapour_pressure_supersaturation_clipping_pa for s in gold.steps())  # Pa
assert clip_integral_pa > 1.0   # window must actually supersaturate (else vacuous)
assert abs(sink_integral_pa - clip_integral_pa) / clip_integral_pa <= 0.05
```

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|--------------|--------|
| Hard `min(vp, svp)` saturation cap on explicit path | Smooth `saturation_relaxation_flux` `(vp-svp)/tau` sink in IVP derivative (DERIV-03) | Phase 2 | PAR-04 audits that the *integral* of the smooth sink matches the explicit hard-clip integral within 5% — the two are different mechanisms reconciled by integral equivalence |
| 7-state climate IVP (canopy + transpiration only) | 9-state (adds thermal-mass node + moisture-buffer node) (DERIV-04) | Phase 2 | The two new states are the *primary* thing PAR-01/02 must verify; they only move when the project JSON enables the nodes |
| Clip clamps inside the step | `unpack_*` floors only at output points + clip-count accumulator (DERIV-05) | Phase 2 | PAR-03 reads the accumulator directly; no new plumbing |

**Deprecated/outdated for this phase:**
- `build_greenlight_project` as the unit source for parity — does not enable nodes; use `load_project` on the committed JSON.

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | Tolerances for the 4 non-locked climate states (local_co2 5/15, cover/screen/floor T 0.1/0.3 K) | Tolerance table | Low — these are not gate states per the SCs; if too tight, relax. Planner should confirm with user whether to gate on them at all. |
| A2 | Convergence-proof margin factor 1/5 of tolerance, single window | Discretion 1 | Low — a conservative engineering margin; could be 1/3 or 1/10. Does not affect the gate, only the convergence sanity check. |
| A3 | `epsilon=0.02` (2%) for "RH never materially exceeds 100%" | Discretion 3 / PAR-04 | Medium — "materially" is a judgment call; user may want exactly ≤1.0 or a different slack. Confirm during planning. |
| A4 | `simulate_greenhouse_unit_climate_ivp` (9-state) is preferred over full `simulate_greenhouse_unit_ivp` for the gate | Landmine 2 | Low — both work; climate-only is cheaper and matches the "nine states" SC framing. If the planner wants crop coupling in the gate, use the full entry with a full-length atol. |
| A5 | Introducing the first `[tool.pytest.ini_options]` block + `slow` marker is acceptable repo evolution | Discretion 2 | Low — TESTING.md confirms none exists; this is a documented, minimal addition. Planner should note it as a deliberate convention change. |

## Open Questions

1. **Which exact smooth windows (pinned start/duration per installation)?**
   - What we know: record interval is 300 s; data present under `data/raw/greenlight_led_hps`; `select_high_humidity_windows` + `diagnose_project_clipping_stress.py` find candidate windows.
   - What's unclear: the concrete pinned start times — these are produced by the **offline discovery step** (D-06), which is a planned task, not a research artifact. The runtime smoothness guard (assert non-clipping) protects against bad pins.
   - Recommendation: make "run offline discovery and record provenance" an explicit early task in the plan; pin the results with a comment. The 24 h smooth window and the 72 h smooth window may differ from the PAR-04 high-humidity (deliberately *non*-smooth) window — discover all three.

2. **Should the gate include crop-state parity, or climate-only?**
   - What we know: SCs tolerance only the five climate states; `simulate_greenhouse_unit_climate_ivp` treats crop as a frozen template.
   - Recommendation: climate-only for the gate (matches SCs, cheaper). If desired, add a *non-gating* informational crop-drift check using the full entry point.

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| scipy (`simulation` extra) | IVP integration | ✓ | 1.17.1 | none (required) |
| numpy | comparison/integrals | ✓ | ≥1.24 | none |
| pandas/xarray (`data` extra) | `load_greenlight_raw_records` | ✓ (declared) | data extra | none |
| pytest (`dev` extra) | test runner | ✓ | ≥7 | unittest |
| Bleiswijk raw data | window slicing / forcing | ✓ | `data/raw/greenlight_led_hps` present | If absent on a runner, skip with explicit message per TESTING.md "Data-dependent tests" |

**Missing dependencies with no fallback:** none — all present and verified.
**Data note:** real data confirmed loadable (verified: HPS records, dt=300 s, t0=0). If a CI runner lacks `data/raw/`, the parity tests must `skipUnless` the data directory exists (TESTING.md convention for data-dependent tests) — but then the gate is not actually exercised there; ensure the gating CI has the data.

## Validation Architecture

> nyquist_validation is enabled (config.json `workflow.nyquist_validation: true`).

### Test Framework
| Property | Value |
|----------|-------|
| Framework | pytest ≥7 running `unittest.TestCase` subclasses (TESTING.md) |
| Config file | none today; this phase ADDS first `[tool.pytest.ini_options]` (markers) — Wave 0 |
| Quick run command | `uv run --extra dev --extra simulation --extra data python -m pytest -q tests/test_ivp_parity.py -m "not slow"` |
| Full suite command | `uv run --extra dev --extra simulation --extra data python -m pytest -q tests/` |

### Phase Requirements → Test Map
| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| PAR-01 | 24 h IVP vs fine-step explicit within per-state tolerances (HPS + LED) | integration/parity | `pytest tests/test_ivp_parity.py -k "parity_24h"` | ❌ Wave 0 |
| PAR-02 | 72 h IVP vs explicit, ×3 tolerances (HPS + LED) | integration/parity (slow) | `pytest tests/test_ivp_parity.py -k "parity_72h" -m slow` | ❌ Wave 0 |
| PAR-03 | clip + conservation counts zero on both paths, both smooth windows | integration | `pytest tests/test_ivp_parity.py -k "zero_clip"` | ❌ Wave 0 |
| PAR-04 | RH ≤ ~100% and ∫sink ≈ Σsupersat-clip within 5% on high-humidity window | integration | `pytest tests/test_ivp_parity.py -k "saturation_sink"` | ❌ Wave 0 |
| (extra) | gold standard converged (150/300/600) | sanity | `pytest tests/test_ivp_parity.py -k "gold_standard_converged"` | ❌ Wave 0 |

### Success-Criterion → Concrete Assertion Map
- **SC-1 (24 h):** for every `t_eval` point and every locked state, `assertLessEqual(abs(ivp_field - gold_field), TOL_24H[field])` on HPS and LED. Reported as max-abs-deviation per state.
- **SC-2 (72 h):** identical with `TOL_72H = {k: 3*v}`.
- **SC-3 (zero clip):** IVP `*_clipping_event_count == 0` (3 fields) AND `sum(...clipping_pa/mg_m3) == 0.0` over `gold.steps()` (3 fields), both windows, both installations. Plus D-06 runtime smoothness guard: assert each pinned window's explicit `vapour_pressure_supersaturation_clipping_pa` sum is 0 (it *is* a smooth window).
- **SC-4 (PAR-04):** `max_RH ≤ 1.02`; `clip_integral_pa > floor`; `abs(sink_integral_pa - clip_integral_pa)/clip_integral_pa ≤ 0.05`.

### Sampling Rate
- **Per task commit:** `pytest -q tests/test_ivp_parity.py -m "not slow"` (24 h windows + PAR-03 + PAR-04 + convergence; fast).
- **Per wave merge:** full `pytest -q tests/test_ivp_parity.py` (adds 72 h).
- **Phase gate:** full `pytest -q tests/` green (entire 423+ suite stays green per CLAUDE.md) AND the 72 h `slow` gate run explicitly before `/gsd-verify-work`.

### Wave 0 Gaps
- [ ] `tests/test_ivp_parity.py` — covers PAR-01..04 + convergence sanity.
- [ ] `tests/_parity_harness.py` *(optional)* — shared-closure builder + gold-standard driver + comparison helpers (or inline as underscore helpers per repo convention).
- [ ] `pyproject.toml [tool.pytest.ini_options] markers = ["slow: ..."]` — first markers block (register `slow`).
- [ ] Offline window-discovery task: run `diagnose_project_clipping_stress.py` / `select_high_humidity_windows`, record pinned start/duration per installation with provenance comments (D-06).
- [ ] Data guard: `skipUnless(Path("data/raw/greenlight_led_hps").exists())` so the suite degrades gracefully where data is absent — but the gating CI must have the data.

## Security Domain

`security_enforcement` is enabled (config) but this phase is an **offline scientific test harness** with no external input, no auth, no network, no persistence, no user-supplied data — it reads committed project JSON and local research datasets only.

| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | no | n/a (no auth surface) |
| V3 Session Management | no | n/a |
| V4 Access Control | no | n/a |
| V5 Input Validation | partial | `ScipyIVPOptions.__post_init__` and `simulate_ivp` already validate tolerances, state finiteness, `t_eval` bounds/monotonicity (verified `scipy.py:33-44,134-153`); the harness inherits these guards |
| V6 Cryptography | no | n/a (no secrets/crypto) |

No threat patterns apply to a deterministic offline numeric test. No security work required for this phase.

## Sources

### Primary (HIGH confidence — verified against live source this session)
- `src/greenflux/simulators/scipy.py:111-188` — `simulate_ivp`, `ScipyIVPOptions` (field names `relative_tolerance`/`absolute_tolerance`), atol-vector-length validation, `t_eval` validation.
- `src/greenflux/systems/greenhouse_unit_ode.py` — 9-state names (`:33-43`), `pack_*`/`unpack_*`, `simulate_greenhouse_unit_climate_ivp` (`:742`), `simulate_greenhouse_unit_ivp` (`:784`), clip-count accumulator (`:86-88,119-122,724-739`), smooth sink in derivative (`:592-593`).
- `src/greenflux/systems/greenhouse_unit.py:460-498` — explicit supersaturation clip (`vapour_pressure_supersaturation_clipping_pa`), vapour/co2 clip fields.
- `src/greenflux/analysis/greenlight_validation.py:447-579` — `simulate_greenlight_open_loop`, sub-step loop `:556-559` (gold-standard semantics), `_inputs_from_record` `:1487` (shape to mirror, not modify), `build_greenlight_project:384` (does NOT enable nodes).
- `src/greenflux/simulators/core.py:14-109` — `simulate_fixed_step`, `InputSchedule` signature, `SimulationResult.steps()`.
- `src/greenflux/equations/psychrometrics.py:18-39` — `saturation_relaxation_flux` returns Pa/s.
- `src/greenflux/projects/{store.py:48,builder.py:85-105}` — `load_project`, `build_greenhouse_unit`, `initial_greenhouse_unit_state`.
- `projects/greenlight_{hps,led}_bleiswijk/project.json` — node flags + dynamic condensation = true (the unit source).
- `tests/test_greenhouse_unit_ode.py:143-232` — existing IVP-vs-fixed-step parity precedent.
- `.planning/codebase/TESTING.md` — no markers/conftest/ini_options today; unittest style; `--extra` layering; data-dependent skip convention.
- Live data probe: HPS records load, `dt=300.0 s`, `t0=0`; scipy 1.17.1 installed.

### Secondary (MEDIUM)
- `.planning/ROADMAP.md` / `REQUIREMENTS.md` / `03-CONTEXT.md` — locked tolerances, semantics, decisions.

### Tertiary (LOW)
- none required; no external/web sources needed for this internal phase.

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH — no new deps; all entry points verified in source.
- Architecture / patterns: HIGH — shared-closure + gold-standard semantics verified against `greenlight_validation.py:556-559`; existing precedent test confirms the shape.
- Pitfalls: HIGH — Landmines 1–5 each verified against live source (node flags, atol validation, state ordering, clip units, sampling).
- Discretion resolutions: HIGH for the mechanics; assumptions (A1–A5) flagged where a number is an engineering choice rather than a locked value.

**Research date:** 2026-06-19
**Valid until:** 2026-07-19 (stable internal code; re-verify line numbers if Phase 2 code is touched, but signatures are stable).
