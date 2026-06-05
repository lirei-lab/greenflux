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

## Parameter Provenance

This is a demonstration project, not a fitted measured-replay calibration. The
parameters are intentionally explicit so developers can inspect how a project is
assembled:

- Site and weather metadata use the WUR Bleiswijk location and a
  `greenlight:HPS` forcing source so the same real-weather adapters used by the
  calibrated projects can drive the case when the external dataset is present.
- Geometry is a compact 144 m2 greenhouse compartment with two zones, 4.0 m
  gutter height and 5.0 m roof height. Those values are hand-authored for a
  small project fixture and are close to the GreenLight compartment floor area,
  but this project keeps a simpler two-zone demo geometry.
- Envelope parameters include explicit boundary surfaces: a 156 m2 roof at
  1.8 W m-2 K-1 and an 80 m2 corridor wall at 4.0 W m-2 K-1 with 25% outdoor
  exposure. GreenFlux converts these boundaries into the effective scalar U
  needed by one-zone models while keeping named boundary losses available.
- Equipment values are illustrative engineering inputs: LED lighting at
  100 W m-2 with 2.7 umol PAR/J, thermal and blackout screens, 18 m2 roof vent
  area, an 8 m3 s-1 fan, small fogging/dehumidification capacities, a tank CO2
  source at 20 mg m-2 s-1 and irrigation metadata.
- Crop parameters use the package tomato defaults unless overridden in
  `project.json`; cultivar-specific fitting is handled in the calibrated crop
  workflows, not in this demo project.

Use this project as a readable development fixture for project structure,
equipment inventory and result-folder organization.

## Run With CLI

```bash
uv run --extra plots greenflux project-run projects/bleiswijk_tomato/project.json --run-id baseline --plots
```

## Run With Project Script

```bash
uv run --extra plots python projects/bleiswijk_tomato/scripts/run_simulation.py --run-id baseline --plots
```

## Run With SDK

```python
from pathlib import Path

from greenflux.projects.runs import ProjectWorkspace

workspace = ProjectWorkspace.from_project_dir(
    "projects/bleiswijk_tomato",
    data_root=Path("data/raw"),
)
run = workspace.run_greenhouse_unit_case(run_id="baseline", plots=True)

print(run.paths.output_dir)
print(run.paths.figures)
print(run.result.final_state.air_temperature_k - 273.15)
```

Outputs are written to:

```text
projects/bleiswijk_tomato/results/winter_day/baseline/
```

With plots enabled, that folder includes `climate.png`, `actuation.png` and
`crop.png`.
