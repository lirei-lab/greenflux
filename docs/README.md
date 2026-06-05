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
- [Data Generation And ML Workflows](data_generation_and_ml.md): how to use
  GreenFlux as a simulation-based data generator for downstream algorithms.
- [Causal And Parameter Inference](causal_and_parameter_inference.md): causal
  analysis, hidden-residual attribution and optional optimization backends.

## Physical Model Documentation

- [Actuation And Management](actuation_management.md): equipment, actuation,
  controls, management policies and problem-environment boundaries.
- [Weather Management](weather_management.md): EPW/TMY loading, weather-file
  references and project-level weather forcing.
- [Flow Coupling Validation](flow_coupling_validation.md): crop
  transpiration, CO2 exchange, ventilation and state-balance checks.
- [Equipment, Environment And Crop Fidelity Review](equipment_environment_crop_fidelity_review.md):
  literature/state-of-art check of current equipment, greenhouse environment
  and crop-model fidelity.
- [Simulator Capability Review](simulator_capability_review.md): current
  strengths and gaps compared with GreenLight, crop simulators and
  building-energy-style greenhouse models.

## Validation And Calibration

- [Simulation Validation](simulation_validation.md): measured replay,
  crop-coupled replay, dynamic error layers, residual-aware objectives and
  latest validation numbers.
- [Real Data Validation](real_data_validation.md): measured-data validation
  notes and calibration outputs.
- [Data Access Guide](data_access.md): how to obtain external datasets and
  place them under `data/raw/` for reproducible analyses.
- [Calibration Data And Hardcoding Audit](calibration_data_and_hardcoding_audit.md):
  measured dataset sources and coefficient-hardcoding review.
- [Downloaded Datasets](data/downloaded_datasets.md): local development
  inventory with row counts and file roles.

## Roadmaps

- [Model Completion Plan](model_completion_plan.md): near-term model
  completion items and validation targets.
- [Simulator Component Analysis Roadmap](simulator_component_analysis_roadmap.md):
  component-analysis and validation roadmap.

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
