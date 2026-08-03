# GreenFlux Documentation

GreenFlux documentation is organized around the public purpose of the project:
building physically traceable greenhouse simulations that can also generate
high-quality datasets for ML, anomaly detection, fault studies, control and
sensor observability research.

## Start Here

- [Project Structure](project_structure.md): package boundaries, dependency
  policy and developer-facing architecture.
- [Project Management](project_management.md): how greenhouse projects define
  site, geometry, equipment, crop, weather, calibration profiles and simulation
  cases.
- [Experiment Framework](experiment_framework.md): the
  `Project -> Problem -> Experiment -> Benchmark` workflow for reproducible
  studies.
- [Studies](studies.md): declarative `studies/<id>/study.json` analyses run over
  a project with `greenflux study run` (stochastic planning, anomaly detection),
  and how they relate to the experiment framework.

## Physical Model Documentation

- [Actuation And Management](actuation_management.md): equipment, actuation,
  controls, management policies and problem-environment boundaries.
- [Weather Management](weather_management.md): EPW/TMY loading, weather-file
  references and project-level weather forcing.
- [Numerical Solvers](numerical_solvers.md): fixed-step vs SciPy adaptive
  solver policy, project-run IVP path and GreenLight solver comparison.

## Validation And Calibration

- [Data Access Guide](data_access.md): how to obtain external datasets and
  place them under `data/raw/` for reproducible analyses.
- [Downloaded Datasets](data/downloaded_datasets.md): local development
  inventory with row counts and file roles.

## Roadmaps


## Documentation Philosophy

Keep docs tied to one of four questions:

1. **What physical object is modeled?** Use project, equipment, crop, weather
   and flow-coupling docs.
2. **How is a study reproduced?** Use project, problem, experiment, benchmark
   and validation docs.
3. **How do we trust generated data?** Use measured replay, dynamic metrics,
   regime diagnostics and balance checks.
4. **How can generated data feed algorithms?** Use ML dataset, control,
   observability, causal-inference and fault-study docs.

When adding a new model, dataset or control workflow, update the smallest doc
that answers one of those questions and link it from this index.
