# Codebase Concerns

**Analysis Date:** 2026-06-15

> Scope note: this audit covers `src/greenflux/**`, `docs/`, and `examples/`.
> `vendor/` is third-party and out of scope except for the broken test-collection
> note below. Concerns are tagged **[modeling-limitation]** (an inherent limit of
> the physics/data, documented and accepted) or **[code-debt]** (a code-structure
> issue that could be fixed). Primary source docs:
> `docs/uncertainty_and_residual_diagnostics.md` and `docs/numerical_solvers.md`.

## Tech Debt

**Thermal-mass / moisture-buffer node path asymmetry [code-debt]:**
- Issue: The floor/soil thermal-mass node (`thermal_mass_node_enabled`) and the
  moisture-buffer node (`moisture_buffer_node_enabled`) couple **only** in the
  explicit fixed-step path. The ODE/IVP derivative path does not implement them.
- Files:
  - Explicit step (has the nodes): `src/greenflux/systems/greenhouse_unit.py`
    (params defined L121-L127; thermal-mass coupling L360-L374; moisture-buffer
    coupling L445+). Node states `thermal_mass_temperature_k` /
    `moisture_buffer_vapour_pressure_pa` are optional fields on the state
    (`greenhouse_unit.py:151-152`).
  - ODE path (missing the nodes): `src/greenflux/systems/greenhouse_unit_ode.py`
    handles `canopy_node_enabled` (L414) and `transpiration_sensible_fraction`
    (L439) but contains **no reference** to `thermal_mass` or `moisture_buffer`.
    The climate ODE state vector is the 7 states documented in
    `docs/numerical_solvers.md` (air T, vapour, co2, local co2, cover, screen,
    floor) and does not include the two buffer-node states.
- Impact: A project that enables either node and is run with `--solver ivp`
  silently drops the node physics — the adaptive path produces different (and
  less accurate) trajectories than the documented fixed-step replay. Both nodes
  are **adopted into the shipped GreenLight artifacts** and materially improve
  out-of-sample accuracy (thermal mass: OOS night Temp RMSE roughly halves,
  e.g. HPS 6.26 → 3.44; moisture buffer: RH RMSE HPS 15.5 → 9.0), so the IVP
  path is not equivalent to the production fixed-step path for these projects.
- Reference: `docs/uncertainty_and_residual_diagnostics.md` ("Thermal Mass and
  the Night-Time Divergence" and "Moisture Buffer ..." sections) both end with
  "The node couples in the explicit-step path ...; ODE-path support is a
  follow-up." This is the explicit, known follow-up.
- Fix approach: Extend the climate ODE state vector and
  `greenhouse_unit_climate_derivatives` in `greenhouse_unit_ode.py` to integrate
  `thermal_mass_temperature_k` and `moisture_buffer_vapour_pressure_pa`,
  reproducing the explicit-step exchange terms as continuous tendencies, then add
  parity tests against the fixed-step result on a smooth window (mirror the
  existing canopy-node parity treatment).

**Fixed-step is the default solver despite known stiffness gaps [code-debt / modeling-limitation]:**
- Issue: Project runs, greenhouse problems, and GreenLight replay default to
  `simulate_fixed_step` (explicit Euler inside `GreenhouseUnit.step`), which
  `docs/numerical_solvers.md` states is "not yet the best path for" stiff
  humidity/condensation dynamics, fast local CO2 mixing, and short-time-constant
  surface states.
- Files: `src/greenflux/systems/greenhouse_unit.py` (`step`),
  `src/greenflux/systems/greenhouse_unit_ode.py`, runner in
  `src/greenflux/projects/runs.py` (843 lines), `docs/numerical_solvers.md`.
- Impact: Explicit Euler at the 300 s replay step previously rang the vapour
  state across the saturation line (RH swinging 0%→>300%); mitigated by a
  saturation cap and by interval sub-stepping (`integration_substeps`, default 4
  → 75 s) in `simulate_greenlight_open_loop`. The IVP/fixed comparison shows only
  small RMSE differences, so this is low-urgency, but stiff-method/event-aware
  validation remains an open "Remaining Gap" in `docs/numerical_solvers.md`.
- Fix approach: Per the doc's "required refactor" — compare fixed/RK/stiff on
  CO2-dosing and condensation-onset windows, register condensation/saturation/
  actuator-switching events, keep fixed-step only for deterministic dataset gen.

**Large multi-responsibility modules [code-debt]:**
- Issue: Several modules are very large and concentrate many responsibilities,
  raising change-risk.
- Files (line counts): `src/greenflux/analysis/greenlight_validation.py`
  (**2511 lines** — replay, calibration, validation, CO2 setpoint dosing all in
  one module), `src/greenflux/projects/schema.py` (1016),
  `src/greenflux/systems/greenhouse_1.py` (919),
  `src/greenflux/projects/runs.py` (843),
  `src/greenflux/systems/greenhouse_unit_ode.py` (738).
- Impact: `greenlight_validation.py` is the hub for the most concern-laden
  behaviour (CO2 setpoint tracking, multi-period replay) and is hard to review.
- Fix approach: Split replay/dosing from validation/metrics; extract the CO2
  setpoint controller into a small dedicated module.

## Known Bugs

No active functional bugs were found via marker scan — there are **zero**
`TODO`/`FIXME`/`HACK`/`XXX` markers anywhere in `src/greenflux/**`. The concerns
below are structural/modeling, not crashes.

**Vendor test collection broken [code-debt — third-party, out of scope]:**
- Symptoms: `pytest` over the repo root attempts to collect third-party tests
  under `vendor/` (e.g. `vendor/energydatamodel/tests/test_*.py`), which are
  unrelated to GreenFlux and fail/error on collection.
- Files: `vendor/energydatamodel/tests/`, `vendor/Greenhouses-Library/`.
- Trigger: Running bare `pytest` without restricting to `tests/`. There is no
  `[tool.pytest.ini_options]` in `pyproject.toml` (no `testpaths`/
  `norecursedirs`), so collection is not scoped. `vendor/` is gitignored.
- Workaround: Run `pytest tests/` (the first-party suite, ~60 test modules).
- Fix approach: Add `[tool.pytest.ini_options]` with `testpaths = ["tests"]` and
  `norecursedirs = ["vendor"]` to `pyproject.toml` so bare `pytest` is clean.

## Security Considerations

No application-security surface was identified — GreenFlux is an offline
scientific simulator with no network server, auth, or user-input execution path.
- Secrets hygiene is correct: `.gitignore` excludes `.env` and `.env.*`; no
  credential files were found in scope.
- `.git-local/` is the real working git dir (a sandbox artifact) and is
  gitignored; `.git/` at the repo root is an empty placeholder. Do not run `git`
  commands expecting `.git/` to be the live repo — inspect the filesystem
  directly instead.

## Performance Bottlenecks

**Stiff-solver evaluation cost [modeling-limitation]:**
- Problem: Stiff methods are expensive on 24 h replay windows.
- Files: `src/greenflux/simulators/scipy.py`,
  `src/greenflux/systems/greenhouse_unit_ode.py`; benchmarked in
  `docs/numerical_solvers.md`.
- Cause: Per `docs/numerical_solvers.md`, BDF uses 6.3k–8.3k function
  evaluations per 24 h window; Radau uses 20.8k–29.1k — and they do **not**
  materially improve metrics over RK45 / fixed-step.
- Improvement path: Keep RK45 as the IVP default; reserve stiff methods for
  condensation-onset / sharp-actuator-switching windows only (event-gated).

## Fragile Areas

**`max(0.0, ...)` state-clamping guards [modeling-limitation, instrumented]:**
- Files: 149 occurrences across `src/greenflux`, concentrated in
  `src/greenflux/systems/greenhouse_unit.py` (vapour floor L476/L483, CO2 floor
  L496-497), `src/greenflux/systems/greenhouse_unit_ode.py` (state unpack floors
  L236-239, crop-state floors L315-330), `src/greenflux/equipment/co2.py`
  (L72, L128, L152), `src/greenflux/fluid/storage.py:76`,
  `src/greenflux/problems/greenhouse.py:230`.
- Why fragile: Clamps hide non-physical excursions (negative vapour / CO2 /
  temperature) that explicit Euler can produce. Per
  `docs/numerical_solvers.md` "Conservation Policy", a silent clamp must not be
  counted as a clean reliability claim.
- Mitigation in place (good): Clamping is **instrumented**, not silent.
  `GreenhouseUnitFluxes` reports `vapour_pressure_clipping_pa`,
  `vapour_pressure_supersaturation_clipping_pa`, and `co2_clipping_mg_m3`; these
  flow into timeseries CSV columns and a `numerical_diagnostics` summary block so
  reliability reports can warn/fail on non-zero corrections. The high-humidity
  stress audit (`docs/numerical_solvers.md`) recorded **0 vapour clips / 0 CO2
  clips** on measured calibrated windows.
- Safe modification: Never remove a clip without checking the corresponding
  clipping-diagnostic field stays zero on the stress windows
  (`examples/diagnose_project_clipping_stress.py`).
- Test coverage: `tests/test_clipping_stress.py`.

**CO2 setpoint-tracking dosing [modeling-limitation, must not be misread]:**
- Files: `src/greenflux/analysis/greenlight_validation.py`
  (`simulate_greenlight_open_loop` L447; param
  `co2_setpoint_gain_mg_m2_s_per_ppm` L480, validated non-negative L487-488,
  cap logic L531, proportional dose toward measured CO2 L577-578).
- Why fragile / easy to misread: CO2 from the **raw binary** GreenLight dosing
  signal is structurally invalid — measured vs simulated CO2 is *inverted*
  (Pearson r = -0.24 HPS / -0.21 LED; diurnal profile correlation -0.93 / -0.81)
  because the dataset encodes dosing as a coarse status (1.0/2.0), not a flux.
  The setpoint controller doses toward measured CO2 bounded by equipment
  capacity, cutting OOS RMSE 688→57 ppm (HPS) / 710→82 ppm (LED). It is
  **off by default in the function** (`gain = 0.0`) and the docs note it defaults
  on (0.03) in audit/figure tools.
- Safe modification: Treat setpoint-tracking CO2 as a **controlled-tracking
  diagnostic, not an independent prediction**. Never quote it as a predictive
  CO2 accuracy figure. Reference:
  `docs/uncertainty_and_residual_diagnostics.md` "CO2 Is a Forcing Problem, Not
  a Parameter Problem".

**Calibration overfitting trap [modeling-limitation, must not be misread]:**
- Files: `projects/*/project.json` (regenerated artifacts),
  `examples/audit_calibration_out_of_sample.py`,
  `src/greenflux/analysis/multiperiod_calibration.py` (589 lines).
- Why fragile: A single-24 h-window calibration is **severely overfit**
  (Temp RMSE in-sample 2.2 → OOS 15.0 HPS; 1.5 → 22.4 LED). The shipped
  artifacts were regenerated from the 12-period staged Optuna calibration,
  which generalizes 3–4x better (OOS ~5 C). Honest accuracy is ~2 C OOS only
  after the thermal-mass + moisture-buffer nodes.
- Safe modification: Any quoted "~2 C" figure must be checked for whether it is
  in-sample on one day. Validate every calibration change out-of-sample.

## Scaling Limits

Not applicable in the operational sense — GreenFlux is a batch simulator. The
practical limit is solver evaluation cost on long horizons (see Performance).

## Dependencies at Risk

**`vendor/` reference repos [code-debt — contained]:**
- Risk: `vendor/energydatamodel` and `vendor/Greenhouses-Library` are cloned
  reference repos, gitignored and not part of the public package. They pollute
  bare-`pytest` collection (see Known Bugs).
- Impact: CI/local test noise only; no runtime dependency on `vendor/` was found
  in `src/greenflux/**`.
- Migration plan: Scope pytest to `tests/`; keep `vendor/` purely as
  reference material.

## Missing Critical Features

**ODE-path parity for buffer nodes [code-debt]:**
- Problem: As above — `thermal_mass` and `moisture_buffer` nodes have no IVP
  implementation, so the two solver paths are not feature-equivalent for the
  shipped projects.
- Blocks: Trustworthy adaptive-solver replay of the production GreenLight
  projects; clean fixed-vs-IVP parity claims.

**Residual structure remains after calibration [modeling-limitation]:**
- Problem: Post-calibration residuals are not random. CO2 residual correlates
  with the CO2 injection signal at 5 min lag (r=0.395 HPS / 0.485 LED); heat
  residual correlates with heating power at 0 lag (r=-0.290 HPS / -0.239 LED).
- Files: `src/greenflux/analysis/residual_diagnostics.py` (405 lines),
  `examples/diagnose_greenlight_residual_correlations.py`.
- Blocks: Further accuracy gains; points at CO2 dosing-timing/observation lag
  and pipe-heat-transfer splitting as the next structural work.

**Residual temperature-vs-outside-gradient dependence [modeling-limitation, inherent]:**
- Problem: A residual dependence of temperature error on the indoor-vs-outside
  gradient is an inherent limit of the **lumped single-air-node envelope/heating
  model** (one air node, scalar effective U-value hiding roof/wall/neighbour
  boundaries, simplified surface thermal mass).
- Files: lumped envelope/heating in `src/greenflux/flows/heat_and_vapour.py`
  (476 lines), `src/greenflux/systems/greenhouse_unit.py`.
- Reference: `docs/uncertainty_and_residual_diagnostics.md` "Parameters And
  Structure" (effective U-value hides boundaries; persistent night/day bias
  after replay). This is an accepted modeling limitation, not code debt — the
  documented resolution path is splitting slow boundary states (cover/screen/
  floor already split) before broadening scalar-U calibration.

## Test Coverage Gaps

**No ODE buffer-node tests (because the feature is absent) [code-debt]:**
- What's not tested: Thermal-mass / moisture-buffer behaviour under the IVP
  path — there is nothing to test because the ODE derivatives omit them.
- Files: `src/greenflux/systems/greenhouse_unit_ode.py`,
  `tests/test_greenhouse_unit_ode.py`.
- Risk: A future ODE implementation could silently diverge from the fixed-step
  nodes with no parity guard.
- Priority: Medium (couples to the headline asymmetry concern).

**Stiff/event-aware replay validation incomplete [modeling-limitation]:**
- What's not tested: BDF/Radau and event detection against measured replay on
  CO2-dosing and condensation-onset windows.
- Files: `docs/numerical_solvers.md` "Remaining Gap",
  `tests/test_scipy_simulator.py`, `tests/test_clipping_stress.py`.
- Risk: Stiff-path claims unverified on the regimes that most need them.
- Priority: Low (RK45/fixed currently adequate per benchmarks).

**Generated artifacts are gitignored (reproducibility dependency) [note]:**
- What this means: `outputs/` (~11 MB), `projects/*/results/`, and
  `projects/*/calibration/` are gitignored generated artifacts. Validation
  numbers depend on regenerating them; they are not version-controlled evidence.
- Files: `.gitignore` (`outputs/`, `projects/*/calibration/`,
  `projects/*/results/`), `projects/{greenlight_hps_bleiswijk,
  greenlight_led_bleiswijk,bleiswijk_tomato}/results`.
- Risk: Reproducibility relies on re-running the example/audit scripts; the
  committed `projects/*/project.json` artifacts are the source of truth for
  calibration, not the gitignored results.
- Priority: Low (intentional design).

---

*Concerns audit: 2026-06-15*
