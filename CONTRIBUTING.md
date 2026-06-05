# Contributing To GreenFlux

Thank you for contributing to GreenFlux. This project aims to be a physically
traceable greenhouse simulator and a reliable data generator for calibration,
ML, fault detection, control and observability studies.

The most important contribution rule is simple: every model change should make
the simulator easier to trust.

## Development Setup

GreenFlux uses `uv` for dependency management and command execution.

```bash
git clone https://github.com/lirei-lab/greenflux.git
cd greenflux
uv sync
uv run python -m unittest discover -s tests
```

Install optional extras only when they are needed for the change:

```bash
uv run --extra plots python examples/tomato_plots.py
uv run --extra simulation python -m unittest tests.test_scipy_simulator
uv run --extra optimization python examples/calibrate_greenlight_replay.py --installation HPS --limit 289
uv run --extra solar python -m unittest tests.test_weather
```

Real measured-data calibration requires local external datasets under
`data/raw/`. Do not commit raw datasets, generated result folders, build
artifacts or vendored reference repositories.

## Branching Model

The protected integration branch is `main`.

Create a short-lived branch for each contribution:

```bash
git checkout main
git pull --ff-only
git checkout -b feat/add-screen-condensation
```

Use branch prefixes that describe intent:

- `feat/<short-name>` for new model, CLI or SDK functionality.
- `fix/<short-name>` for bug fixes.
- `docs/<short-name>` for documentation-only changes.
- `test/<short-name>` for test-only improvements.
- `refactor/<short-name>` for behavior-preserving structure changes.
- `calib/<short-name>` for calibration workflow or parameter-estimation work.

Keep branches focused. A branch should usually change one model area, one
workflow, or one documentation topic.

## Commit Guidelines

Use concise imperative commit messages:

```text
Add residual-aware GreenLight objective
Fix vapour balance sign convention
Document project setup requirements
```

Prefer small commits that are easy to review. Avoid mixing unrelated model
changes, formatting churn and documentation rewrites in one commit.

## Pull Requests Or Merge Requests

GitHub calls these pull requests; some teams call them merge requests. In this
project, both terms mean a request to merge a branch into `main`.

Before opening a PR/MR:

1. Rebase or merge the latest `main`.
2. Run the tests relevant to your change.
3. Update docs when behavior, commands, outputs, parameters or validation
   numbers change.
4. Check that no generated artifacts are included by accident.
5. Write a clear description of what changed and why.

A good PR/MR description includes:

- Summary of the change.
- Physical or modeling rationale, when relevant.
- Tests and commands run.
- Validation numbers, if calibration or simulation fidelity changed.
- Known limitations or follow-up work.

For calibration PRs/MRs, include the objective definition, record window,
dataset source, fitted parameters, level metrics, dynamic metrics, residual
summary and operating-regime diagnostics. Do not replace exported project
parameters just because one aggregate score improved.

## Testing Expectations

Run the smallest meaningful test set while developing, then broaden before
opening a PR/MR.

Common commands:

```bash
uv run python -m unittest discover -s tests
uv run python -m unittest tests.test_greenhouse_unit
uv run python -m unittest tests.test_greenlight_validation
uv build
```

Suggested coverage by change type:

- Equations or flows: add unit tests for signs, units, bounds and monotonic
  physical responses.
- Crop models: test biomass partitioning, state updates, LAI bounds and
  calibration behavior.
- Equipment models: test capacity limits, actuation response and units.
- Project schema or runners: test load/save, output paths and SDK/CLI behavior.
- Calibration objectives: test scoring, invalid parameter rejection and at
  least one reproducible smoke calibration.
- Documentation-only changes: no full test suite is required, but links,
  commands and package names should be checked.

If you cannot run a relevant test because a dataset or optional dependency is
missing, say that explicitly in the PR/MR.

## Modeling Standards

GreenFlux is organized around physical domains. Prefer existing package
boundaries:

- `greenflux.equations` for pure scalar equations.
- `greenflux.flows` for heat, vapour, CO2 and ventilation transfer.
- `greenflux.equipment` for greenhouse equipment objects.
- `greenflux.crop` for crop state, biomass and photosynthesis models.
- `greenflux.systems` for assembled executable greenhouse models.
- `greenflux.projects` for site, geometry, equipment, crop and simulation-case
  definitions.
- `greenflux.analysis` for metrics, calibration, sensitivity and residual
  attribution.

Model changes should expose physically meaningful parameters where possible.
Avoid hardcoded coefficients unless they are documented, tested and listed in
the relevant calibration or model documentation.

Maintain sign conventions and units. When adding a new heat, vapour or CO2
exchange, document whether positive means source, sink or outward loss and add
tests that reconstruct the affected state balance.

## Documentation Standards

Update documentation when a change affects:

- public commands or CLI flags
- SDK examples
- project schema fields
- output paths, CSV columns or plots
- optional dependencies or extras
- validation results or calibration metrics
- model assumptions, sign conventions or parameter meanings

Use the smallest relevant document:

- `README.md` for setup and high-level workflows.
- `docs/project_structure.md` for package boundaries.
- `docs/project_management.md` for project definitions and outputs.
- `docs/simulation_validation.md` for validation numbers.
- `docs/flow_coupling_validation.md` for heat, vapour and CO2 balance checks.
- project-local `README.md` files for project provenance and commands.

## Data And Artifact Policy

Do not commit:

- raw datasets under `data/raw/`
- generated project results
- calibration output folders
- `build/`, `dist/` or `*.egg-info`
- vendored reference repositories
- local caches, notebooks with large embedded outputs or machine-specific files

Small packaged reference resources are allowed when they are needed for the
public package to run examples or tests. They must be documented and included
through package data.

## Review Criteria

Review should focus on:

- physical consistency and units
- state-balance correctness
- modularity and public API clarity
- test coverage proportional to risk
- reproducibility of simulations and calibration
- documentation of assumptions and limitations
- avoiding hidden dependency on local datasets or vendored repositories

It is fine for a PR/MR to leave known limitations. It should not leave hidden
limitations.

## Release Hygiene

Before a release candidate:

```bash
uv run python -m unittest discover -s tests
uv build
```

Check that package metadata points to `https://github.com/lirei-lab/greenflux`
and that the wheel includes required packaged resources under
`greenflux/resources/`.
