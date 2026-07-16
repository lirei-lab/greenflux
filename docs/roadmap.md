# GreenFlux — Pending Work / Roadmap

Consolidated list of what is intentionally deferred, with the concrete trigger that would
justify doing it. The codebase is healthy (full suite green, clean acyclic layering); these
are structural debt and capability gaps, not bugs.

## Deferred refactors (from the architecture review)

See `docs/architecture_review.md` for the full ranked findings. Open items:

| # | Item | Why deferred | Trigger to do it |
|---|---|---|---|
| 1 | **Physics duplicated** between `GreenhouseUnit.step` and the ODE derivative (`systems/greenhouse_unit.py` ≈ `greenhouse_unit_ode.py`) | Parity is currently verified; a refactor risks the milestone's core parity guarantee | Before any substantive physics change, or when maintaining two copies of a term actually causes a parity miss. Extract a pure flux-assembly both consume; verify byte-for-byte. |
| 3 | **No `Actuator` abstraction** — `simulate_forward` hard-codes three sibling actuators | Works, tested; benefit is future extensibility not yet needed | When adding the **4th actuator** (heat pump / closed-loop dehumidifier). Introduce `Actuator` protocol + `DemandContext`/`ActuatorStep`; iterate a collection; collapses ~5 findings. |
| 4/5 | **God-modules** (`projects/runs.py`, `analysis/greenlight_validation.py`) and `schema.py` doing object construction | Mechanical but wide churn; no pain today | When a module's size blocks a change. Split writers to `outputs/`; move `schema.to_*`/`resolve` construction into `builder`. |
| 6 | `control/` vs `controls/` naming trap (`controls/` is legacy Modelica, still tested + used by `management/`) | Rename is disruptive + debatable | Owner decision — rename `controls/` → `controls_modelica/`, or document and leave. |
| 7 | `runs.py` imports private `_apply_profile_to_project`/`_resolve_calibration_profile` from `builder.py` | Minor encapsulation smell | Fold into a public `prepare_project_for_run(...)` when touching that path. |
| 10 | `_project_run_initial_state` infers "seed from measured" by comparing to magic default literals (20/70/400) | Pre-existing, low harm | When the CLI initial-condition defaults change, or a user needs to pass those exact values. Replace with an explicit flag. |

Resolved: **#2** (shared calibration transform, `fe05535`), **#8** (setpoint-validation LSP, `2258af0`).

## Capability gaps (from the models/equipment overview)

See `docs/models_equipment_controls.md` §6. Open follow-ups:

| Item | State | Trigger |
|---|---|---|
| **Heat-pump actuator** | `consoclim_heat_pump` (COP-vs-temperature) modelled but NOT wired into any run path | A study needing electrified/COP heating or cooling; wire it as the 4th forward actuator (co-driver for refactor #3). |
| **Lighting spectral split** | Runtime uses a single `heat_fraction`; `LampFixture` PAR/NIR/FIR split unused | A study where lighting's radiant/PAR partition matters for photosynthesis or the sensible/latent balance. |
| **Deferred CO2 signal-shaping reconciliation** | Replay's stateful CO2 pulse shaping (`co2_injection_timing_blend`, `co2_pulse_*`) not reproduced by `project-run` | When project-run CO2 fidelity to the replay matters; needs a stateful builder input schedule (the mechanism the forward mode already uses for controller state). |
| **Irrigation / water balance** | Open-loop dosing calculator; not coupled to a root-zone state; forward ledger reports no water | A water-use or drainage study; add a substrate/root-zone state + a closed-loop irrigation actuator. |
| **Gas/fuel in flat resource stats** | `ForwardConsumptionLedger` fuel totals only in `summary.json`, not in `ResourceMacroStatistics` (which has no fuel field) | A consumer needing flat gas totals; add a `fuel_kwh_m2` field to `ResourceMacroStatistics`. |
| **On/off-hysteresis control** | Only modulating PI actuators exist | A study of staged (non-modulating) boilers/fans. |
| **Declarative case-level forward trigger** | Forward mode is triggered by the `--mode forward` CLI flag; the case `model` field is not dispatched | If forward runs should be selectable per simulation case in `project.json`. |

## Studies (delivered)

Both analyses ship as declarative **studies** (`studies/<id>/study.json`, run with
`greenflux study run`) — see [studies.md](studies.md). The reusable logic lives in `analysis/`;
the study layer makes it declarative, parameterized and CLI-runnable.

- **Stochastic optimal planning** (`type: stochastic_planning`, `studies/plan_led_demo/`). A
  two-stage stochastic **convex program** (cvxpy, optional `planning` extra) over a **macro crop
  model**: weekly degree-days (development timing) + daily light integral + CO2 (production)
  drive fixed **delivery-contract** fulfilment at minimum expected cost under weather×gas-price
  scenarios. The forward simulator only **calibrates** the macro coefficients and **validates**
  realizability; the low-level control follows. Modules: `analysis/economics.py`,
  `analysis/scenarios.py`, `analysis/planning_surrogate.py`, `analysis/stochastic_planning.py`.
  Spec/plan: `docs/superpowers/{specs,plans}/2026-07-14-stochastic-optimal-planning*.md`.
- **Anomaly detection** (`type: anomaly_detection`, `studies/anomaly_led_demo/`). Injects sensor
  drift, equipment degradation, and ventilation over-exchange into a forward run; detects via
  residual CUSUM/z-score and **classifies** the subsystem using physics discriminators
  (cross-channel consistency + controller saturation + vent correlation). Subpackage
  `analysis/anomaly/` (faults, detectors, residuals, classify). Ground-truth scored
  (4/4 in the shipped scenario). Spec/plan:
  `docs/superpowers/{specs,plans}/2026-07-14-anomaly-detection*.md`.

The `studies/` layer itself (schema/params/store/paths/runners + `greenflux study run`) is
specced at `docs/superpowers/{specs,plans}/2026-07-15-first-class-studies*.md`.

### Deferred: reconcile `studies/` with the experiment framework

`studies/` overlaps with the existing `Project → Problem → Experiment → Benchmark` layer
(`greenflux.{problems,experiments,benchmarks}`) — both are "a reproducible question over a
project." Studies are the declarative/CLI front; experiments are the programmatic run-record.
A future refactor could have study runners emit `GreenhouseExperiment` provenance so the two
share one run-record shape. Deferred; not urgent. See [experiment_framework.md](experiment_framework.md).

### Follow-ups these studies surfaced (deferred)

- Planning: the macro degree-day model treats the temperature decision as the heating
  setpoint, but solar gain makes realized indoor degree-days exceed the setpoint-basis
  estimate (the validator reports this gap). Activating the CO2 lever needs calibration runs
  that vary interior CO2 (currently `biomass_kg_per_co2_ppm ≈ 0`). A CVaR risk objective and
  time-of-use tariffs are natural extensions.
- Anomaly: a constant ventilation leak is genuinely indistinguishable from under-heating
  (both a persistent cold bias) — the vent discriminator only separates a *modulated* leak.
  Thresholds are tuned to the shipped scenario, not field-calibrated.
