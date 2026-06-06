# Numerical Solvers

GreenFlux currently has two solver layers:

- `simulate_fixed_step`: deterministic fixed-step integration for dataclass
  models that expose `step(state, inputs, dt_s, time_s)`.
- `simulate_ivp`: SciPy `solve_ivp` adapter for vector ODE models.
- `simulate_greenhouse_unit_climate_ivp`: adaptive SciPy integration for the
  fast `GreenhouseUnit` climate state vector.
- `simulate_greenhouse_unit_ivp`: adaptive SciPy integration for climate plus
  staged tomato crop states.

## Current Production Path

Project runs, greenhouse problems and GreenLight project replay currently use
`simulate_fixed_step`. For `GreenhouseUnit`, this means the state update is
explicit Euler inside `GreenhouseUnit.step`.

This path is useful for:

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

## Main Gap

The remaining gap is production integration and measured-replay validation.
Project runs still default to `simulate_fixed_step`, and the adaptive full-state
route has not yet been promoted into project runners or calibrated GreenLight
replay workflows.

The required refactor is:

1. Add a project-run option for fixed-step vs adaptive full-state execution.
2. Route at least one measured replay benchmark through the adaptive path.
3. Compare fixed-step, RK and stiff methods on high-humidity and CO2-dosing
   windows.
4. Promote clipping and solver diagnostics into project output reports.
5. Keep `simulate_fixed_step` as the deterministic dataset-generation mode.

## Conservation Policy

State clamping such as `max(0.0, value)` must not remain silent in reliability
claims. `GreenhouseUnitFluxes` reports:

- `air_temperature_tendency_k_s`
- `vapour_pressure_tendency_pa_s`
- `vapour_pressure_clipping_pa`
- `co2_tendency_mg_m3_s`
- `co2_clipping_mg_m3`

These fields let validation code reconstruct the explicit update and flag cases
where non-negative guards introduce a physically meaningful correction.

## Acceptance Rule

For now:

- fixed-step results are acceptable for deterministic project runs and
  short-horizon comparisons;
- adaptive climate-only results are acceptable for short climate subsystem
  experiments where crop-state drift is intentionally held external;
- adaptive full-state results are acceptable for controlled solver experiments
  that include crop dynamics;
- reliability claims must include increment, drift and residual diagnostics;
- full stiff/adaptive project claims should wait until the route is exercised
  against measured replay data.
