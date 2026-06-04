# Experiment Framework

GreenFlux keeps the physical simulator organized by greenhouse domain, but the
upper workflow follows a problem-centric structure inspired by energy modelling
frameworks such as enflow/emflow:

```text
Project -> Problem -> Experiment -> Benchmark
```

This is intentionally lighter than adopting a full external framework. The
goal is to make greenhouse studies reproducible without hiding the physical
models.

## Project

`greenflux.projects` defines the physical object:

- site and weather references
- greenhouse geometry
- envelope and equipment
- crop parameters
- named simulation cases
- calibration profiles

A project answers: what greenhouse are we modelling?

## Problem

`greenflux.problems` defines the question being asked of a project. A
`GreenhouseProblem` combines:

- one `GreenhouseProject`
- one simulation case
- an objective
- default actuation commands
- initial climate conditions
- resolved weather forcing

The environment exposes a deterministic sequential interface:

```python
from greenflux.actuation import GreenhouseActuation
from greenflux.problems import GreenhouseProblem

problem = GreenhouseProblem(
    problem_id="winter_climate",
    project=project,
    case_name="winter_day",
    default_action=GreenhouseActuation(heating_power_w_m2=60.0),
)

result = problem.environment(weather=weather).run()
```

Actions are greenhouse actuation commands such as vent opening, screen closure,
heating, lighting, CO2 injection and vapour source/sink terms. Observations are
compact records with temperature, RH, vapour pressure, CO2 and harvested dry
mass.

The action contract itself lives in `greenflux.actuation`, so controllers,
management policies and problem environments use the same physical command
language without mixing actuator definitions with decision logic.

See `docs/actuation_management.md` for the detailed boundary between equipment,
actuation, controls, management and problem evaluation.

Management policies live in `greenflux.management` and produce those
actuation commands:

```python
from greenflux.actuation import GreenhouseActuation
from greenflux.management import DayNightManagementPolicy

policy = DayNightManagementPolicy(
    day_command=GreenhouseActuation(lighting_power_w_m2=80.0),
    night_command=GreenhouseActuation(screen_closure=1.0, heating_power_w_m2=40.0),
)

result = problem.environment(weather=weather).run(
    action_schedule=lambda time_s, state: policy.action(time_s=time_s, state=state)
)
```

## Experiment

`greenflux.experiments` packages a problem run into a reproducible unit:

```python
from greenflux.experiments import GreenhouseExperiment

experiment = GreenhouseExperiment(
    experiment_id="winter_climate_baseline",
    problem=problem,
    tags=("baseline", "synthetic-weather"),
)

result = experiment.run(weather=weather)
result.write_summary("outputs/experiments/winter_climate_baseline.json")
```

The summary stores the experiment id, project id, case name, model, GreenFlux
version, record count, objective metrics and final observation. Full time-series
export still belongs to `greenflux.io` and scenario/project runners.

## Benchmark

`greenflux.benchmarks` runs one or more experiments and checks metric
thresholds:

```python
from greenflux.benchmarks import BenchmarkThreshold, GreenhouseBenchmark, GreenhouseBenchmarkCase

benchmark = GreenhouseBenchmark(
    benchmark_id="public_smoke_benchmark",
    cases=(
        GreenhouseBenchmarkCase(
            name="winter_day",
            experiment=experiment,
            thresholds=(BenchmarkThreshold("objective_score", maximum=5.0),),
        ),
    ),
)

benchmark_result = benchmark.run(weather_by_case={"winter_day": weather})
```

Benchmarks are the right place for public comparison contracts: real-data
replay cases, crop calibration cases, smoke tests and future multi-model
comparisons.

## Why Not Spaces Yet?

GreenFlux does not currently need a first-class `greenflux.spaces` package.
The state/action/exogenous/observation concepts are present inside the problem
layer, but extracting them too early would add abstraction before we need it.

Add a dedicated spaces layer only when GreenFlux needs formal compatibility
with control, MPC, reinforcement-learning or multi-agent APIs. Until then,
problem and experiment objects are enough to keep studies modular and readable.
