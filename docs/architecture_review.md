# GreenFlux — Architecture Review

An honest review of modularity, structure, duplication, and SOLID adherence, from an
independent multi-dimension pass (layering/cohesion, DRY, SOLID/coupling). Findings are
ranked by severity × leverage. The test suite is green (591 passed) — these are **structural
debt**, not runtime bugs.

## Verdict

Solid foundations with real growing pains. The layering is genuinely clean (no import cycles,
no upward edges from `equations/flows/equipment/control` into `systems/projects/analysis`),
and several abstractions are right. Three things degraded as the code grew: **god-modules**,
a **missing actuator abstraction**, and **duplicated calibration logic that has already
diverged**.

## What is genuinely good

- **Generic PI controller** (`control/pi_controller.py::pi_control_step`, conditional-integration
  anti-windup) reused by all three actuators, output unit left actuator-specific — the right
  abstraction, SRP-clean.
- **Actuator + ledger + `*Step` result pattern** that surfaces `saturated` honestly rather
  than hiding under-capacity.
- **`CO2Source` protocol** (`control/co2_actuator.py`) — proper DIP; the template the heating
  actuator should follow.
- **Control (PI integral) state kept out of the frozen ODE state vector** — correct for
  fixed-vs-IVP parity, composes with both integrators.
- Acyclic layering; schema `from_mapping` boilerplate already DRY via `_dataclass_from_mapping`.

## Findings (ranked)

| # | Severity | Problem | Location |
|---|---|---|---|
| 1 | High (correctness) | **Physics duplicated** between `GreenhouseUnit.step` and the ODE derivative — the "fixed vs IVP diverge" anti-pattern CLAUDE.md warns about. Every term is typed twice; edit one and parity breaks silently. | `systems/greenhouse_unit.py:386-420` ≈ `systems/greenhouse_unit_ode.py:498-523` |
| 2 | ~~High~~ **RESOLVED** (fe05535) | Two calibration transforms were ~90% copy-paste. Extracted `apply_greenlight_calibration_to_project` (`projects/builder.py`) as the single source of truth; both replay and project-run delegate. Replay byte-identical; project-run gained the validation guards. (The "dehumidifier/fogging omission" was a scope difference, not a bug — those are not profile fields.) | done |
| 3 | High (scalability) | **No `Actuator` abstraction.** `simulate_forward` hard-codes three sibling actuators; adding a 4th edits 6+ sites (signature, guard, states, loop, ledger, result). Root of several findings (per-actuator ledger fields, `ResolvedForwardControl` typed `object`, `ForwardRecord` only stores the heating step). Will not scale to 5-6 actuators. | `simulators/forward.py:112-287` |
| 4 | Medium | **God-modules**: `analysis/greenlight_validation.py` (2746 lines: data models + project builder + simulation driver + calibration optimizer + IO writers), `projects/runs.py` (1112: run orchestration + forward adapter + resource-stats + CSV + figures + quality + summary), `projects/schema.py` (1334). | — |
| 5 | Medium | **`schema.py` constructs runtime objects** (`to_actuator`/`to_source`/`resolve` build control/equipment objects) — the declarative-data layer acts as a hidden DI container; the lazy `control` imports are the tell. Construction belongs in `builder`. | `projects/schema.py:608,746,872` |
| 6 | Low (correction) | **`control/` vs `controls/`** naming is an import trap. NOTE: on investigation `controls/` is NOT dead — it has three test files (`test_controls`, `test_climate_controls`, `test_hvac_controls`) and is used by `management/policies.py` (itself tested). So this is a rename-for-clarity decision (`controls/` → e.g. `controls_modelica/`), disruptive + debatable, not a deletion — deferred to an owner decision. | `controls/` |
| 7 | Medium | **Cross-module private access**: `runs.py` imports `_apply_profile_to_project` / `_resolve_calibration_profile` from `builder.py` (breaks the underscore encapsulation). | `projects/runs.py:28-29` |
| 8 | ~~Low~~ **RESOLVED** (2258af0) | `SetpointDefinition` humidity `day_night` passed `validate()` but threw at `resolve()`; `ForwardControlDefinition.validate` now rejects it up front. | done |
| 9 | Low | Minor duplication: forward vs IVP flux-recovery adapter (`runs.py:357` ≈ `builder.py:295`); pipe-heating helper (`builder.py:617` ≈ `greenlight_validation.py:1804`); `_fraction` exact clone; day/night setpoint switch ×3 (one pair byte-identical); `HeatingActuator` re-instantiates `Boiler` each step + depends on the concrete type (vs the good CO2 protocol pattern). | various |
| 10 | Low | `_project_run_initial_state` infers intent by comparing to magic default literals (20/70/400) duplicated with the CLI. | `projects/runs.py:236` |

## Cross-cutting theme

Findings #3, #5, #8 and several minor ones share one root cause: the **controller** (PI) was
generalized but the **actuator** was not. An `Actuator` protocol + a shared
`DemandContext`/`ActuatorStep` contract collapses ~5 findings and answers "how does this scale
to more actuators." #1 and #2 are independent and carry the higher correctness risk (parity
and calibration fidelity).

## Recommended order

1. **#2** — reconcile the two calibration transforms into one shared helper (closes an
   existing divergence; bounded). Byte-stability-critical (touches the replay path) — verify
   with the pinned trajectory guard.
2. **#1** — extract a pure flux-assembly that both `step` and the ODE derivative consume;
   verify byte-for-byte parity.
3. **#3** — introduce an `Actuator` protocol + `DemandContext`; the highest-leverage
   structural refactor.
4. **#6** — clean up / rename the dead `controls/` package.
5. Then **#4/#5** (split writers into `outputs/`, move construction to `builder`), **#7**,
   **#8-#10**.

Each refactor should go through the same spec → plan → execution flow with byte-stability
verification (`tests/test_replay_byte_stability.py` + `tests/test_ivp_parity.py`).
