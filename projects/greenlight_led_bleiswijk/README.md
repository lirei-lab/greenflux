# GreenLight LED Bleiswijk

Calibrated GreenFlux project for the GreenLight LED Bleiswijk tomato
installation. It stores calibrated envelope, ventilation and CO2 equipment
parameters plus a `measured_replay` calibration profile derived from the
GreenLight LED/HPS dataset.

## Structure

- `project.json`: calibrated project definition.
- `scripts/run_simulation.py`: project-local launcher.
- `results/`: generated local run outputs ignored by git.

## Run With CLI

```bash
UV_CACHE_DIR=/tmp/uv-cache uv run greenflux project-run projects/greenlight_led_bleiswijk/project.json --run-id baseline
```

## Run With Project Script

```bash
UV_CACHE_DIR=/tmp/uv-cache uv run python projects/greenlight_led_bleiswijk/scripts/run_simulation.py --run-id baseline
```

## Run With SDK

```python
from pathlib import Path

from greenflux.projects import ProjectWorkspace

workspace = ProjectWorkspace.from_project_dir(
    "projects/greenlight_led_bleiswijk",
    data_root=Path("data/raw"),
)
run = workspace.run_greenhouse_unit_case(run_id="baseline")

print(run.paths.summary_json)
print(run.result.final_state.vapour_pressure_pa)
```

Outputs are written to:

```text
projects/greenlight_led_bleiswijk/results/measured_open_loop/baseline/
```

The real measured-weather replay requires the external GreenLight dataset under
`data/raw/greenlight_led_hps`.
