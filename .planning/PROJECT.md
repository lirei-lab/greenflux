# GreenFlux — Full-Physics Adaptive (IVP) Solver Parity

## What This Is

GreenFlux is a modular Python greenhouse simulator (`greenflux` package, `greenflux` CLI, managed with `uv`) that models greenhouse climate (air temperature, humidity/vapour, CO2) and tomato crop dynamics, validated against the GreenLight HPS/LED Bleiswijk measured-replay dataset. This milestone brings the simulator's full physics — the floor/soil thermal-mass node, the moisture-buffer node, CO2 setpoint-tracking dosing, and dynamic cover-condensation states — into the SciPy adaptive **IVP** (`solve_ivp`) derivative path, which today carries only the canopy + transpiration terms. The goal is to make the adaptive solver a true equal of (and ultimately better than) the explicit fixed-step path, then promote it to the recommended default.

## Core Value

The IVP/ODE path must reproduce the explicit-step physics correctly (parity-verified) so the adaptive solver delivers the **validated** climate accuracy without the fixed-step artifacts — if that one thing fails, the milestone has no value.

## Requirements

### Validated

<!-- Shipped and confirmed valuable — inferred from the existing codebase (see .planning/codebase/). -->

- ✓ Modular flux-returning greenhouse-unit physics (`GreenhouseUnit.step`) — existing
- ✓ GreenLight HPS/LED Bleiswijk measured-replay validation (`simulate_greenlight_open_loop`) — existing
- ✓ Two integration paths: explicit fixed-step Euler and SciPy IVP (`--solver fixed|ivp`) — existing
- ✓ Thermal-mass, moisture-buffer, and canopy structural nodes (explicit-step path only) — existing
- ✓ CO2 setpoint-tracking dosing controller (replay/explicit only) — existing
- ✓ Multi-period staged Optuna calibration (`calibrate_greenlight_multi_period`) — existing
- ✓ Project layer (`projects/*/project.json`, `projects/runs.py`, `store.py`, `schema.py`) — existing
- ✓ Out-of-sample audit + validation-figure tooling (`examples/audit_calibration_out_of_sample.py`, `examples/plot_validation.py`) — existing
- ✓ Conservation/clipping diagnostics on the explicit path (`*_clipping_*` flux fields) — existing
- ✓ Test suite (423 passing, `uv run --extra dev python -m pytest -q tests/`) — existing

### Active

<!-- This milestone. Hypotheses until shipped and validated. -->

- [ ] Thermal-mass node coupled in the ODE derivative (`greenhouse_unit_ode.py`), matching the explicit form
- [ ] Moisture-buffer node coupled in the ODE derivative, matching the explicit form
- [ ] CO2 setpoint-tracking dosing supported in the IVP path (continuous-controller form)
- [ ] Dynamic cover-condensation states brought into the ODE derivative as a baseline
- [ ] IVP wired into the GreenLight replay (`simulate_greenlight_open_loop` gains an IVP option) **and** the project-run path carries full node physics under `--solver ivp`
- [ ] Conservation/clipping diagnostics reported on the IVP path (no silent guards)
- [ ] Explicit-vs-IVP parity test: same forcing → IVP agrees with a fine-step explicit run within tolerance (automated)
- [ ] Recalibrate parameters through the IVP path (multi-period Optuna on the adaptive solver)
- [ ] Measure the adaptive-accuracy gain vs the coarse 300 s explicit (e.g. venting needles, supersaturation), then promote IVP to recommended default with docs/calibration updated

### Out of Scope

<!-- Explicit boundaries with reasoning. -->

- New installations or datasets — this milestone is about solver parity on the existing GreenLight data, not new coverage.
- The lumped heat-balance structural fix (the residual temperature-vs-outside-gradient dependence) — a separate, larger structural milestone; not blocked by IVP parity.
- MPC / optimal-control / RL studies and ML dataset generation — adjacent capabilities, not this milestone.
- Removing the explicit fixed-step path — it must remain for deterministic dataset generation; IVP is added alongside, then promoted to default.
- `vendor/energydatamodel` — unrelated third-party code behind the optional `edm` extra.

## Context

- **Codebase map:** `.planning/codebase/` (STACK, ARCHITECTURE, STRUCTURE, CONVENTIONS, TESTING, INTEGRATIONS, CONCERNS) — generated 2026-06-15. The node-asymmetry is confirmed at code level: `greenhouse_unit_ode.py` references the canopy + transpiration terms but has **zero references** to the thermal-mass/moisture-buffer states, which live only in the fixed-step `greenhouse_unit.py`.
- **Prior session findings** (the immediate lead-in to this milestone):
  - The thermal-mass and moisture-buffer nodes fixed the night-time temperature crash and the day-wet/night-dry humidity swing in the explicit path; they are shipped in `projects/*/project.json`.
  - A saturation cap + integration sub-stepping removed explicit-Euler condensation ringing and fast-venting needles in the replay.
  - CO2 in the GreenLight replay is a **controlled-tracking** state: the dataset carries a binary dosing status, not a flux, so raw binary CO2 is structurally inverted; setpoint dosing (`co2_setpoint_gain_mg_m2_s_per_ppm`) cut OOS CO2 RMSE 688→57 (HPS) / 710→82 (LED). See `docs/uncertainty_and_residual_diagnostics.md`.
  - Current OOS accuracy on the explicit path: HPS T≈2.4 C / RH≈8.5 pp / VP≈305 Pa / CO2≈57 ppm; LED T≈2.0 / RH≈7.4 / VP≈256 / CO2≈82.
- **Tech environment:** Python 3.10–3.13, `uv`, `numpy` is the only hard dependency; the IVP solver lives behind the `simulation` extra (`scipy.integrate.solve_ivp` via `src/greenflux/simulators/scipy.py` + `systems/greenhouse_unit_ode.py`); recalibration uses the `optimization` extra (`optuna`).
- **Repo is public/open-source** (being kept clean, tested, MIT-licensed). The active git directory is `.git-local` (a sandbox artifact); commits use `GIT_DIR=.git-local GIT_WORK_TREE=.`.

## Constraints

- **Tech stack**: Python 3.10+, `uv`; `numpy` core; IVP requires the `simulation` extra (`scipy`), recalibration requires the `optimization` extra (`optuna`) — keep these lazy-imported and feature-gated.
- **Compatibility**: the explicit fixed-step path must remain functional and deterministic (dataset generation depends on it) even after IVP becomes the default.
- **Correctness bar**: IVP must pass an explicit-vs-fine-step parity test before any accuracy or default-promotion claims.
- **Quality**: every change keeps the test suite green (`pytest` via `dev` extra) and follows the repo conventions (frozen dataclasses, kw-only flux fns, `*_clipping_*` conservation diagnostics, no silent `max(0.0, …)` guards).
- **Process**: planning artifacts track to `.git-local`; commits end with the project's `Co-Authored-By` trailer.

## Key Decisions

| Decision | Rationale | Outcome |
|----------|-----------|---------|
| Bring all four physics (thermal-mass, moisture-buffer, CO2 setpoint, dynamic cover-condensation) into the ODE path | The explicit path is the validated one; the IVP path must carry the same physics to be a real equal | — Pending |
| Primary goal = adaptive-accuracy gain (not just parity) | Use IVP's adaptive stepping to beat the fixed-step artifacts (venting needles, condensation ringing) | — Pending |
| Wire IVP into both replay and project-run | Parity must hold on the canonical validation path, not just project runs | — Pending |
| Verify via explicit-vs-IVP parity test | IVP must agree with a fine-step explicit run (proves the derivative is correct) before accuracy claims | — Pending |
| Promote IVP to recommended default after parity | The adaptive path should become canonical once it is correct and demonstrably better | — Pending |
| Recalibrate parameters through the IVP path | Shipped params were fit on the explicit 300 s replay; the adaptive solver warrants its own tuned set | — Pending |

## Evolution

This document evolves at phase transitions and milestone boundaries.

**After each phase transition** (via `/gsd-transition`):
1. Requirements invalidated? → Move to Out of Scope with reason
2. Requirements validated? → Move to Validated with phase reference
3. New requirements emerged? → Add to Active
4. Decisions to log? → Add to Key Decisions
5. "What This Is" still accurate? → Update if drifted

**After each milestone** (via `/gsd-complete-milestone`):
1. Full review of all sections
2. Core Value check — still the right priority?
3. Audit Out of Scope — reasons still valid?
4. Update Context with current state

---
*Last updated: 2026-06-15 after initialization*
