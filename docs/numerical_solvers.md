# Numerical Solvers

GreenFlux currently has two solver layers:

- `simulate_fixed_step`: deterministic fixed-step integration for dataclass
  models that expose `step(state, inputs, dt_s, time_s)`.
- `simulate_ivp`: SciPy `solve_ivp` adapter for vector ODE models.
- `simulate_greenhouse_unit_climate_ivp`: adaptive SciPy integration for the
  fast `GreenhouseUnit` climate state vector.
- `simulate_greenhouse_unit_ivp`: adaptive SciPy integration for climate plus
  staged tomato crop states.

## Project Runner Path

Project runs, greenhouse problems and GreenLight project replay default to
`simulate_fixed_step`. For `GreenhouseUnit`, this means the default state update
is explicit Euler inside `GreenhouseUnit.step`.

Project users can now select adaptive full-state integration with:

```bash
uv run greenflux project-run projects/greenlight_hps_bleiswijk/project.json --solver ivp
```

Project scripts expose the same option:

```bash
uv run python projects/greenlight_hps_bleiswijk/scripts/run_simulation.py --solver ivp
```

The fixed-step path remains useful for:

- deterministic dataset generation
- reproducible project runs
- low-overhead smoke tests
- state/flux reporting at declared project timesteps

But it is not yet the best path for:

- stiff humidity and condensation dynamics
- fast local CO2 mixing
- surface thermal states with short time constants
- event detection
- solver-level stability diagnostics

## SciPy Adapter

`greenflux.simulators.scipy.simulate_ivp` wraps `scipy.integrate.solve_ivp`.
It now validates:

- allowed methods: `RK23`, `RK45`, `DOP853`, `Radau`, `BDF`, `LSODA`
- positive tolerances and step sizes
- one-dimensional, finite initial states
- derivative output shape and finite values
- strictly increasing `t_eval_s`

The result exposes solver diagnostics:

- `evaluation_count`
- `jacobian_evaluation_count`
- `lu_decomposition_count`
- `status`
- `event_times`

Recommended methods:

- `RK45` or `DOP853` for smooth non-stiff studies.
- `BDF` or `Radau` for condensation, humidity-control or local-mixing studies
  once `GreenhouseUnit` exposes vector derivatives.
- `LSODA` when automatic stiffness switching is useful and SciPy support is
  available in the environment.

## Greenhouse Unit ODE Contracts

`GreenhouseUnit` now exposes two vector derivative contracts.

The climate contract covers:

- `air_temperature_k`
- `vapour_pressure_pa`
- `co2_mg_m3`
- `local_co2_mg_m3`
- `cover_temperature_k`
- `screen_temperature_k`
- `floor_temperature_k`

This is available through `greenhouse_unit_climate_derivatives`,
`pack_greenhouse_unit_climate_state` and
`simulate_greenhouse_unit_climate_ivp`.

The full-state contract adds the staged tomato crop:

- crop buffer, leaf, stem and harvested biomass
- crop temperature-sum and 24 h temperature-memory states
- fruit potential-stage-one mass
- all fruit count stages
- all fruit biomass stages

This is available through `greenhouse_unit_state_derivatives`,
`pack_greenhouse_unit_state`, `greenhouse_unit_state_names` and
`simulate_greenhouse_unit_ivp`.

Both routes reconstruct the same physical tendencies used by
`GreenhouseUnit.step` for smooth, non-clipped windows. The full-state route is
now suitable for controlled solver experiments that include crop dynamics.

## Measured Fixed-Step Vs IVP Check

Command:

```bash
uv run python examples/compare_project_solvers.py projects/greenlight_hps_bleiswijk/project.json --run-id-prefix solver_compare
uv run python examples/compare_project_solvers.py projects/greenlight_led_bleiswijk/project.json --run-id-prefix solver_compare
```

Both comparisons used the `measured_open_loop` case with measured GreenLight
weather and actuator traces.

| Installation | Variable | Fixed RMSE | IVP RMSE | IVP - fixed RMSE | Fixed increment RMSE | IVP increment RMSE |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| HPS | air temperature | 2.186 C | 2.162 C | -0.0246 C | 0.1899 C | 0.1854 C |
| HPS | RH | 31.48 pp | 31.46 pp | -0.0213 pp | 1.521 pp | 1.298 pp |
| HPS | vapour pressure | 776.1 Pa | 772.8 Pa | -3.21 Pa | 50.39 Pa | 44.43 Pa |
| HPS | CO2 | 107.6 ppm | 107.0 ppm | -0.596 ppm | 26.29 ppm | 26.46 ppm |
| LED | air temperature | 1.509 C | 1.491 C | -0.0182 C | 0.1702 C | 0.1682 C |
| LED | RH | 28.07 pp | 28.05 pp | -0.0146 pp | 1.478 pp | 1.268 pp |
| LED | vapour pressure | 850.8 Pa | 846.5 Pa | -4.38 Pa | 49.82 Pa | 44.32 Pa |
| LED | CO2 | 189.3 ppm | 189.0 ppm | -0.338 ppm | 26.04 ppm | 26.29 ppm |

Interpretation: adaptive integration does not solve the remaining physics gaps,
but it consistently reduces level RMSE slightly and improves humidity/vapour
increment errors materially. CO2 level error improves slightly while CO2
increment error worsens slightly, which suggests the dominant CO2 gap is still
model structure or actuator timing rather than solver truncation error.

## High-Humidity Clipping Stress Check

The clipping guard was also checked on automatically selected measured
high-humidity windows:

```bash
uv run python examples/diagnose_project_clipping_stress.py \
  projects/greenlight_hps_bleiswijk/project.json \
  --installation HPS \
  --top-n 3 \
  --ivp-method RK45 \
  --ivp-method BDF \
  --ivp-method Radau \
  --output-dir outputs/diagnostics/clipping_stress_hps

uv run python examples/diagnose_project_clipping_stress.py \
  projects/greenlight_led_bleiswijk/project.json \
  --installation LED \
  --top-n 3 \
  --ivp-method RK45 \
  --output-dir outputs/diagnostics/clipping_stress_led
```

Results:

| Installation | Windows | Mean RH range | Max RH range | Solver paths | Vapour clips | CO2 clips |
| --- | ---: | ---: | ---: | --- | ---: | ---: |
| HPS | 3 | 84.2-85.2% | 87.8-91.7% | fixed, RK45, BDF, Radau | 0 | 0 |
| LED | 3 | 87.7-88.4% | 92.6-94.3% | fixed, RK45 | 0 | 0 |

Interpretation: the non-negative vapour and CO2 state guards did not activate
on the measured high-humidity stress windows. This lowers the priority of
state reparameterization for current calibrated GreenLight replay windows. The
diagnostic now forces and records the initial fast climate state from the first
measured indoor temperature, RH and CO2 value in each selected window. The
large humidity and vapour-pressure RMSE that remain after this alignment should
not be used as an acceptance score for the project as a whole: crop biomass,
root-zone, surface and other slow states are still initialized from project
defaults unless separate measured/warm-start states are available. They are
useful as stress-window evidence for model-structure/calibration work: boundary
storage, screen/floor condensation, sensor alignment, undocumented humidity
equipment or latent weather/control offsets. The exported GreenLight projects
currently have zero fogging capacity, so the new evaporative cooling coupling
does not change these measured replay runs unless fogging is explicitly enabled
in a project.

The stiff methods were stable on HPS but did not materially improve the
metrics. BDF used 6.3k-8.3k function evaluations per 24 h window with non-zero
Jacobian/LU work; Radau used 20.8k-29.1k evaluations. RK45 remains the
reasonable default for project IVP replay until condensation events or sharper
actuator switching justify stiff solvers.

## Remaining Gap

The remaining gap is event-aware validation and targeted stiff-method use. The
adaptive full-state route is available through project runners, and IVP project
summaries now report solver evaluation counts, Jacobian evaluations, LU
decompositions, status, message and event times when events are registered.

Project greenhouse-unit outputs now report non-negative state-guard corrections
as first-class numerical diagnostics. The timeseries CSV includes
`vapour_pressure_clipping_pa` and `co2_clipping_mg_m3`, and the summary JSON
aggregates event counts, total correction and maximum correction for each
state guard. These fields are diagnostic for both fixed-step output and IVP
project output where fluxes are reconstructed over the reported trajectory.

The required refactor is:

1. Compare fixed-step, RK and stiff methods on CO2-dosing and condensation
   onset windows.
2. Add events for condensation onset, saturation approach and actuator
   switching when useful.
3. Keep `simulate_fixed_step` as the deterministic dataset-generation mode.

## Conservation Policy

State clamping such as `max(0.0, value)` must not remain silent in reliability
claims. `GreenhouseUnitFluxes` reports:

- `air_temperature_tendency_k_s`
- `vapour_pressure_tendency_pa_s`
- `vapour_pressure_clipping_pa`
- `vapour_pressure_supersaturation_clipping_pa`
- `co2_tendency_mg_m3_s`
- `co2_clipping_mg_m3`

The air vapour state is bounded on both sides: the non-negative floor reports
into `vapour_pressure_clipping_pa`, and a saturation cap at the post-step air
temperature (relative humidity cannot exceed 100% in bulk air) reports the
condensed excess into `vapour_pressure_supersaturation_clipping_pa`. The
saturation cap removes a stiff explicit-Euler oscillation in the condensation
sink, which at the 300 s replay step otherwise let the vapour state ring across
the saturation line (relative humidity swinging between 0% and >300%) and sit
persistently supersaturated. It activates only in those non-physical regimes, so
calibrated sub-saturated trajectories are unchanged.

A few brief downward vapour and temperature transients during fast roof-venting
steps were a separate fixed-step artifact. `simulate_greenlight_open_loop` now
sub-steps each record interval (`integration_substeps`, default 4 → 75 s
sub-steps), re-evaluating the state-dependent condensation and pipe-heating
terms against the evolving state instead of holding them at the start-of-interval
value for the full 300 s. Measured across a 14-window strided audit of the whole
dataset this barely moves the out-of-sample metrics (it slightly improves them
and removes the venting needles), so the calibration stays valid; `substeps=1`
reproduces the original single-step behaviour exactly.

These fields let validation code reconstruct the explicit update and flag cases
where non-negative guards introduce a physically meaningful correction.
Project outputs carry the same clipping fields in the timeseries CSV and a
`numerical_diagnostics` block in the summary JSON so reliability reports can
fail or warn on non-zero corrections instead of discovering them post hoc.
Adaptive project outputs also carry `solver_diagnostics` in the summary JSON,
including `evaluation_count`, `jacobian_evaluation_count`,
`lu_decomposition_count`, `status`, `message` and `event_times_s`.

## Acceptance Rule

For now:

- fixed-step results are acceptable for deterministic project runs and
  short-horizon comparisons;
- adaptive climate-only results are acceptable for short climate subsystem
  experiments where crop-state drift is intentionally held external;
- adaptive full-state results are acceptable for controlled solver experiments
  that include crop dynamics;
- project-run IVP results are acceptable for measured replay comparisons, with
  the caveat that interval fluxes in CSV/resource reports are diagnostic
  reconstructions over the IVP state trajectory;
- reliability claims must include increment, drift and residual diagnostics;
- full stiff/adaptive project claims should wait until BDF/Radau/event
  comparisons are exercised against measured replay data.
