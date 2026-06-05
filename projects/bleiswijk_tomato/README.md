# Bleiswijk Tomato

Demonstration tomato greenhouse project for WUR Bleiswijk. It defines a compact
two-zone greenhouse geometry, LED lighting, thermal and blackout screens,
roof/fan ventilation, humidity equipment, CO2 dosing, irrigation metadata and a
single `winter_day` greenhouse-unit simulation case.

## Structure

- `project.json`: project definition, geometry, equipment, crop and simulation
  case.
- `scripts/run_simulation.py`: project-local launcher.
- `results/`: generated local run outputs ignored by git.

## Run With CLI

```bash
UV_CACHE_DIR=/tmp/uv-cache uv run greenflux project-run projects/bleiswijk_tomato/project.json --run-id baseline
```

## Run With Project Script

```bash
UV_CACHE_DIR=/tmp/uv-cache uv run python projects/bleiswijk_tomato/scripts/run_simulation.py --run-id baseline
```

## Run With SDK

```python
from pathlib import Path

from greenflux.projects import ProjectWorkspace

workspace = ProjectWorkspace.from_project_dir(
    "projects/bleiswijk_tomato",
    data_root=Path("data/raw"),
)
run = workspace.run_greenhouse_unit_case(run_id="baseline")

print(run.paths.output_dir)
print(run.result.final_state.air_temperature_k - 273.15)
```

Outputs are written to:

```text
projects/bleiswijk_tomato/results/winter_day/baseline/
```
