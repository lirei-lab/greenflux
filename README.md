# GreenFlux

GreenFlux is a modular Python simulator for greenhouse climate, crop growth,
energy use, humidity, CO2 and project-level calibration workflows. The import
package and command-line executable are both `greenflux`.

The implementation is inspired by greenhouse Modelica literature and reference
models, including `queraltab/Greenhouses-Library`, but the public package does
not require cloned vendor repositories.

## What Is Included

- reusable equations for psychrometrics, heat, vapour, CO2 and ventilation
- equipment models for lighting, screens, heating, humidity control, CO2,
  irrigation and envelope losses
- shared actuation commands and management policies for controllable greenhouse
  operation
- tomato crop and biomass models with calibration utilities
- project definitions for site, geometry, equipment, crop and simulation cases
- problem, experiment and benchmark wrappers for reproducible greenhouse studies
- calibrated GreenLight HPS/LED Bleiswijk tomato projects
- EPW/TMY weather adapters through optional `pvlib`
- optional SciPy, pandas/xarray, plotting and performance extras

## Run

```bash
uv run python examples/run_examples.py
uv run python -m unittest discover -s tests
```

Examples:

```bash
uv run --extra plots python examples/tomato_plots.py
uv run --extra simulation python -m unittest tests.test_scipy_simulator
uv run python examples/tomato_sensitivity.py
uv run python examples/greenhouse_1_full.py
uv run greenflux run examples/scenarios/tomato.toml --output-dir outputs/scenario
uv run --extra plots --extra data greenflux run examples/scenarios/tomato.toml --staged --plots --xarray
uv run python examples/export_greenlight_calibrated_projects.py
uv run greenflux project-run projects/greenlight_hps_bleiswijk/project.json --run-id baseline
```

This writes tomato example plots and CSV/NetCDF time series into `outputs/`.
`examples/greenhouse_1_full.py` writes a traceable Python approximation of
`Greenhouses.Examples.Greenhouse_1`, including headline Modelica variables,
component inventory and a full interval time series.

## Optional Extras

- `simulation`: SciPy-backed adaptive ODE integration and bounded calibration.
- `data`: xarray/pandas result export.
- `config`: Pydantic settings for strict external configuration.
- `scenarios`: YAML scenario loading.
- `solar`: EPW/TMY weather loading via `pvlib`.
- `edm`: optional `energydatamodel` inheritance for energy asset objects.

Scenario files can be loaded as typed configs:

```python
from greenflux import load_scenario_config

scenario = load_scenario_config("examples/scenarios/tomato.toml")
```

Or executed from the command line:

```bash
greenflux run examples/scenarios/tomato.toml --output-dir outputs/scenario
```

The example implementations use packaged reference tables under
`greenflux.resources.modelica_examples`, so no `vendor/` checkout is needed to
run the simulator.

Project simulations should write outputs under each project, for example
`projects/greenlight_hps_bleiswijk/results/measured_open_loop/baseline/`.
The `examples/` directory is reserved for reusable demos and calibration
utilities. Each project README includes CLI, project-script and SDK launch
patterns.

## Validation Status

GreenFlux is validated through reproducible Python simulations and measured
greenhouse datasets:

- GreenLight HPS/LED Bleiswijk measured-replay comparisons.
- AGC 2019 tomato crop/yield calibration against measured production data.
- Packaged reference-table greenhouse examples.
- Unit and integration tests across equations, equipment, projects, weather,
  crop, calibration and simulation runners.

The implementation is intentionally modular: equations, flows, equipment,
actuation, management, systems, projects, problems, experiments and validation
tools live in separate files.

See [docs/project_structure.md](docs/project_structure.md) for the current
module boundaries and optional dependency policy.
See [docs/actuation_management.md](docs/actuation_management.md) for the
equipment, actuation, controls and management boundaries.
See [docs/flow_coupling_validation.md](docs/flow_coupling_validation.md) for the
crop, vapour, CO2 and ventilation exchange checks.
See [docs/experiment_framework.md](docs/experiment_framework.md) for the
Project -> Problem -> Experiment -> Benchmark workflow.
See [docs/simulation_validation.md](docs/simulation_validation.md) for the
latest simulation-comparison results.
