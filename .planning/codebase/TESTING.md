# Testing Patterns

**Analysis Date:** 2026-06-15

## Test Framework

**Runner:**
- `pytest>=7` (declared under the `dev` optional-dependency group in
  `pyproject.toml`: `dev = ["pytest>=7"]`).
- Tests are written as `unittest.TestCase` subclasses, which pytest discovers
  and runs natively. `CONTRIBUTING.md` documents `python -m unittest`, but the
  canonical command in this project is pytest via the `dev` extra (see below).
- No `[tool.pytest.ini_options]`, `pytest.ini`, `tox.ini`, or `conftest.py` is
  committed under `tests/` — discovery is default (`tests/test_*.py`).

**Assertion style:**
- `unittest` assertions: `assertEqual`, `assertGreater`, `assertLess`,
  `assertAlmostEqual(..., delta=...)`, `assertGreaterEqual`. See
  `tests/test_examples.py`, `tests/test_greenhouse_unit.py`.

**Run Commands:**
```bash
# Full suite (423 passing tests; vendor/ is excluded)
uv run --extra dev python -m pytest -q tests/

# A single module
uv run --extra dev python -m pytest -q tests/test_greenhouse_unit.py

# A single test
uv run --extra dev python -m pytest -q tests/test_greenlight_validation.py -k canopy_node

# unittest equivalents (per CONTRIBUTING.md)
uv run python -m unittest discover -s tests
uv run python -m unittest tests.test_greenhouse_unit
```
- Some tests need optional extras; layer them on the `uv run` invocation, e.g.
  `uv run --extra simulation python -m unittest tests.test_scipy_simulator`,
  `uv run --extra solar python -m unittest tests.test_weather`.

**IMPORTANT — vendor exclusion:**
- `vendor/` contains vendored reference repositories and its test collection
  fails. Always scope runs to `tests/` (`... python -m pytest -q tests/`); do
  not run bare `pytest` from the repo root, which would attempt to collect
  `vendor/`.

## Test File Organization

**Location:**
- Centralized under `tests/`, one file per domain/feature (separate tree, not
  co-located with `src/`). ~60 test modules, ~424 test functions.

**Naming:**
- Files: `tests/test_<area>.py` (e.g. `test_greenhouse_unit.py`,
  `test_heat_and_vapour.py`, `test_canopy_transpiration.py`,
  `test_greenlight_validation.py`, `test_clipping_stress.py`,
  `test_architecture.py`).
- Classes: `class <Area>Test(unittest.TestCase)`.
- Methods: `test_<behavior_described_as_physical_claim>` — names assert a
  physical/behavioral expectation, e.g.
  `test_heating_increases_air_temperature`,
  `test_ventilation_reduces_co2_when_inside_is_high`,
  `test_canopy_node_balances_radiation_against_sensible_and_latent`,
  `test_co2_ventilation_multiplier_does_not_change_physical_air_exchange`.

**Structure:**
```text
tests/
├── test_greenhouse_unit.py          # assembled unit step behavior
├── test_greenlight_validation.py    # GreenLight replay/calibration validation
├── test_clipping_stress.py          # clipping-diagnostic conservation
├── test_heat_and_vapour.py          # coupled flow wrappers
├── test_architecture.py             # import-graph / package-boundary guards
└── ...                              # one module per domain area
```

## Test Structure

**Suite organization** (`tests/test_examples.py`):
```python
import unittest
from greenflux.systems.examples import run_greenhouse_1, run_greenhouse_2

class ExamplesTest(unittest.TestCase):
    def test_greenhouse_examples_are_coherent(self):
        for result in (run_greenhouse_1(), run_greenhouse_2()):
            self.assertEqual(result.validation_issues, ())
            self.assertGreater(result.heating_kwh_m2, 80)
            self.assertLess(result.heating_kwh_m2, 180)
```
Patterns:
- Tests assert **physical bounds and directions**, not exact golden numbers:
  range checks (`assertGreater`/`assertLess`), monotonic responses (heating
  raises air temperature), and balance closure
  (`assertAlmostEqual(supplied, total, delta=1.0)`).
- Tests typically construct a state/inputs, call a `step`/`run`/`simulate`
  function, and assert on the returned frozen-dataclass result's fields.
- Setup is done inline per test (no shared `setUp` observed in the modules
  reviewed); reusable inputs are built by module-level factory helpers.

## Fixtures and Factories

Test data is built by **module-level factory functions**, parameterized by an
index and accepting `**overrides`, rather than pytest fixtures. From
`tests/test_greenlight_validation.py`:
```python
def _record(index: int) -> CalibrationClimateRecord:
    return CalibrationClimateRecord(
        time_s=300.0 * index,
        timestamp=datetime(2009, 10, 19, 15, 15) + timedelta(minutes=5 * index),
        source="greenlight:HPS",
        outside_temperature_c=10.0,
        indoor_temperature_c=22.0,
        indoor_relative_humidity_percent=70.0,
        indoor_co2_ppm=650.0,
        co2_injection=1.0,
        # ... full physical record ...
    )

def _sample(index: int, **overrides: float) -> GreenLightSimulationSample:
    values = {
        "time_s": 300.0 * index,
        "measured_air_temperature_c": 22.0,
        "simulated_air_temperature_c": 23.0 if index % 2 else 22.5,
        # ...
    }
    values.update(overrides)
    return GreenLightSimulationSample(**values)
```
Conventions:
- Factory helpers are underscore-prefixed and module-local (`_record`, `_sample`).
- Build sequences with comprehensions:
  `tuple(_record(index) for index in range(3))`.
- Vary fields via index parity (`if index % 2`) to create realistic
  on/off/alternating signals (lighting, screens, CO2 injection windows).
- Use `dataclasses.replace(...)` to derive variant records:
  `tuple(replace(_record(index), co2_injection=2.0) for index in range(12))`.

## Architectural / Guard Tests

`tests/test_architecture.py` enforces structural rules, not just numerics:
- `test_internal_import_graph_has_no_cycles` parses every module under
  `src/greenflux` with `ast` and asserts the internal `greenflux.*` import graph
  is acyclic. Adding a circular dependency between domain packages fails CI.
- Treat these as living package-boundary checks when adding cross-domain imports.

## Coverage

- No coverage threshold is enforced (no `coverage`/`pytest-cov` config in
  `pyproject.toml`).
- `CONTRIBUTING.md` prescribes coverage **by change type** ("Testing
  Expectations"):
  - Equations/flows: signs, units, bounds, monotonic physical responses.
  - Crop models: biomass partitioning, state updates, LAI bounds, calibration.
  - Equipment: capacity limits, actuation response, units.
  - Project schema/runners: load/save round-trips, output paths, SDK/CLI.
  - Calibration objectives: scoring, invalid-parameter rejection, one
    reproducible smoke calibration.

## Test Types

**Unit / physics tests:**
- Dominant style — exercise a single equation, flow, equipment object, or the
  assembled `GreenhouseUnit.step` and assert direction/bounds/balance closure.

**Validation / replay tests:**
- `tests/test_greenlight_validation.py`, `test_greenlight_bias.py`,
  `test_greenlight_latent_equipment.py` validate GreenLight replay and
  calibration against synthetic measured records.

**Calibration / optimization tests:**
- `tests/test_calibration.py`, `test_multiperiod_calibration.py`,
  `test_hierarchical_calibration.py`, `test_optimization.py`,
  `test_sensitivity.py` — may require the `optimization`/`simulation` extras.

**Structural / smoke tests:**
- `tests/test_architecture.py` (import graph), `tests/test_examples.py`
  (example systems run coherently),
  `tests/test_download_calibration_data_script.py`,
  `tests/test_examples.py` (script entry points).

## Common Patterns

**Bounded / directional assertions:**
```python
self.assertGreater(result.heating_kwh_m2, 80)
self.assertLess(result.heating_kwh_m2, 180)
```

**Balance closure with tolerance:**
```python
supplied = result.thermal_chp_kwh + result.thermal_hp_kwh + result.auxiliary_thermal_kwh
self.assertAlmostEqual(supplied, result.greenhouse.heating_kwh, delta=1.0)
```

**Invariance / "does not change X" checks:**
- e.g. `test_local_co2_mixing_changes_sensor_metric_not_global_balance`,
  `test_co2_ventilation_multiplier_does_not_change_physical_air_exchange` —
  assert that a sensor/diagnostic knob does not perturb the conserved physical
  balance.

**Data-dependent tests:**
- Real measured-data calibration needs local datasets under `data/raw/`
  (uncommitted). If a dataset or optional extra is missing, the corresponding
  test is skipped/cannot run — state this explicitly in PRs per `CONTRIBUTING.md`.

---

*Testing analysis: 2026-06-15*
