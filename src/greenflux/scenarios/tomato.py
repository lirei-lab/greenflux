"""Tomato scenario execution from typed configuration."""

from __future__ import annotations

import csv
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from greenflux.config import GreenhouseScenarioConfig, load_scenario_config
from greenflux.crop.model import StagedTomatoCropModel, TomatoCropModel
from greenflux.crop.parameters import TomatoCropParameters
from greenflux.crop.state import TomatoCropRecord, TomatoCropState, TomatoStagedCropState
from greenflux.io.crop import staged_crop_state_to_dataset, tomato_records_to_dataset
from greenflux.systems.examples import load_example_tables


@dataclass(frozen=True)
class ScenarioCheck:
    name: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class StagedTomatoScenarioRecord:
    time_s: float
    temperature_c: float
    co2_umol_mol: float
    par_umol_m2_s: float
    lai: float
    buffer_mg_m2: float
    leaf_mg_m2: float
    stem_mg_m2: float
    fruit_mg_m2: float
    fruit_count_m2: float
    harvested_mg_m2: float
    net_photosynthesis_mg_m2_s: float
    fruit_growth_mg_m2_s: float
    harvest_mg_m2_s: float
    co2_exchange_mg_m2_s: float


@dataclass(frozen=True)
class TomatoScenarioResult:
    config: GreenhouseScenarioConfig
    records: tuple[TomatoCropRecord | StagedTomatoScenarioRecord, ...]
    final_state: TomatoCropState | TomatoStagedCropState
    staged: bool = False

    @property
    def final_record(self) -> TomatoCropRecord | StagedTomatoScenarioRecord:
        return self.records[-1]


def _par_from_inputs(global_irradiance_w_m2: float, lighting_on: float, lai: float) -> float:
    canopy_absorption = 1.0 - np.exp(-0.7 * max(0.0, lai))
    sun_par = 2.3 * max(0.0, global_irradiance_w_m2) * canopy_absorption
    lighting_par = 180.0 * max(0.0, min(1.0, lighting_on)) * canopy_absorption
    return float(max(0.0, sun_par + lighting_par))


def _strictly_increasing(values: Iterable[float]) -> bool:
    iterator = iter(values)
    try:
        previous = next(iterator)
    except StopIteration:
        return True
    for value in iterator:
        if value <= previous:
            return False
        previous = value
    return True


def _non_decreasing(values: Iterable[float]) -> bool:
    iterator = iter(values)
    try:
        previous = next(iterator)
    except StopIteration:
        return True
    for value in iterator:
        if value < previous - 1e-9:
            return False
        previous = value
    return True


def run_tomato_scenario(
    scenario: str | Path | GreenhouseScenarioConfig,
    *,
    staged: bool = False,
) -> TomatoScenarioResult:
    """Run a tomato crop scenario using the bundled Modelica weather tables."""

    config = load_scenario_config(scenario) if isinstance(scenario, (str, Path)) else scenario
    config.validate()
    return _run_staged_tomato(config) if staged else _run_compact_tomato(config)


def _iter_weather_steps(config: GreenhouseScenarioConfig):
    weather, setpoints, _screen = load_example_tables()
    start_s = config.simulation.start_s
    stop_s = min(config.simulation.stop_s, weather.rows[-1][0])
    for current, following in zip(weather.rows, weather.rows[1:]):
        time_s = current[0]
        if time_s < start_s:
            continue
        if time_s >= stop_s:
            break
        dt_s = min(following[0], stop_s) - time_s
        if dt_s <= 0:
            continue
        setpoint = setpoints.interpolate(time_s)
        yield time_s, dt_s, current, setpoint


def _run_compact_tomato(config: GreenhouseScenarioConfig) -> TomatoScenarioResult:
    compact_model = _CompactAdapter(config.crop.parameters)
    state = TomatoCropState(
        leaf_mg_m2=config.crop.parameters.leaf_initial_mg_m2,
        stem_mg_m2=config.crop.parameters.stem_initial_mg_m2,
        fruit_mg_m2=config.crop.parameters.fruit_initial_mg_m2,
    )
    records: list[TomatoCropRecord] = []
    for time_s, dt_s, current, setpoint in _iter_weather_steps(config):
        temperature_c = setpoint[1]
        co2_umol_mol = setpoint[2]
        lai = compact_model.lai(state)
        par = _par_from_inputs(current[4], current[9], lai)
        next_state, rates = compact_model.step(
            state,
            dt_s=dt_s,
            par_umol_m2_s=par,
            co2_umol_mol=co2_umol_mol,
            temperature_c=temperature_c,
        )
        records.append(
            TomatoCropRecord(
                time_s=time_s,
                temperature_c=temperature_c,
                co2_umol_mol=co2_umol_mol,
                par_umol_m2_s=par,
                lai=lai,
                buffer_mg_m2=state.buffer_mg_m2,
                leaf_mg_m2=state.leaf_mg_m2,
                stem_mg_m2=state.stem_mg_m2,
                fruit_mg_m2=state.fruit_mg_m2,
                harvested_mg_m2=state.harvested_mg_m2,
                net_photosynthesis_mg_m2_s=rates.net_photosynthesis_mg_m2_s,
                harvest_mg_m2_s=rates.harvest_mg_m2_s,
                co2_exchange_mg_m2_s=rates.co2_exchange_mg_m2_s,
            )
        )
        state = next_state
    if not records:
        raise ValueError("scenario produced no records; check simulation time window")
    return TomatoScenarioResult(config=config, records=tuple(records), final_state=state, staged=False)


class _CompactAdapter:
    def __init__(self, parameters: TomatoCropParameters):
        self._model = TomatoCropModel(parameters)

    def lai(self, state: TomatoCropState) -> float:
        return self._model.lai(state)

    def step(self, state: TomatoCropState, **kwargs):
        return self._model.step(state, **kwargs)


def _run_staged_tomato(config: GreenhouseScenarioConfig) -> TomatoScenarioResult:
    model = StagedTomatoCropModel(config.crop.parameters, config.crop.fruit_development)
    state = model.initial_state()
    records: list[StagedTomatoScenarioRecord] = []
    for time_s, dt_s, current, setpoint in _iter_weather_steps(config):
        temperature_c = setpoint[1]
        co2_umol_mol = setpoint[2]
        lai = model.lai(state)
        par = _par_from_inputs(current[4], current[9], lai)
        next_state, rates, _fruit_rates = model.step(
            state,
            dt_s=dt_s,
            par_umol_m2_s=par,
            co2_umol_mol=co2_umol_mol,
            temperature_c=temperature_c,
            time_s=time_s,
        )
        records.append(
            StagedTomatoScenarioRecord(
                time_s=time_s,
                temperature_c=temperature_c,
                co2_umol_mol=co2_umol_mol,
                par_umol_m2_s=par,
                lai=lai,
                buffer_mg_m2=state.buffer_mg_m2,
                leaf_mg_m2=state.leaf_mg_m2,
                stem_mg_m2=state.stem_mg_m2,
                fruit_mg_m2=float(np.sum(state.fruit.fruit_biomass_mg_m2)),
                fruit_count_m2=float(np.sum(state.fruit.fruit_count_m2)),
                harvested_mg_m2=state.harvested_mg_m2,
                net_photosynthesis_mg_m2_s=rates.net_photosynthesis_mg_m2_s,
                fruit_growth_mg_m2_s=rates.fruit_growth_mg_m2_s,
                harvest_mg_m2_s=rates.harvest_mg_m2_s,
                co2_exchange_mg_m2_s=rates.co2_exchange_mg_m2_s,
            )
        )
        state = next_state
    if not records:
        raise ValueError("scenario produced no records; check simulation time window")
    return TomatoScenarioResult(config=config, records=tuple(records), final_state=state, staged=True)


def validate_tomato_scenario(result: TomatoScenarioResult) -> tuple[ScenarioCheck, ...]:
    records = result.records
    times = [record.time_s for record in records]
    lai = [record.lai for record in records]
    buffer = [record.buffer_mg_m2 for record in records]
    leaf = [record.leaf_mg_m2 for record in records]
    stem = [record.stem_mg_m2 for record in records]
    fruit = [record.fruit_mg_m2 for record in records]
    harvested = [record.harvested_mg_m2 for record in records]
    photo = [record.net_photosynthesis_mg_m2_s for record in records]
    harvest_rate = [record.harvest_mg_m2_s for record in records]
    co2_exchange = [record.co2_exchange_mg_m2_s for record in records]
    all_pools = buffer + leaf + stem + fruit + harvested
    harvested_kg_dm_m2 = harvested[-1] / 1e6
    harvested_kg_fresh_m2 = harvested_kg_dm_m2 / 0.06
    lai_max = result.config.crop.parameters.lai_max
    return (
        ScenarioCheck("record count", len(records) > 0, f"{len(records)} rows"),
        ScenarioCheck("time axis", _strictly_increasing(times), f"{times[0]:.0f} to {times[-1]:.0f} s"),
        ScenarioCheck("non-negative biomass pools", min(all_pools) >= -1e-9, f"minimum={min(all_pools):.6g} mg/m2"),
        ScenarioCheck("LAI bounded", 0.0 <= min(lai) and max(lai) <= lai_max + 1e-6, f"{min(lai):.3f}-{max(lai):.3f}"),
        ScenarioCheck("harvest monotonic", _non_decreasing(harvested), f"final={harvested_kg_dm_m2:.3f} kg DM/m2"),
        ScenarioCheck("active photosynthesis", max(photo) > 0.0, f"max={max(photo):.3f} mg/m2/s"),
        ScenarioCheck("day uptake visible", max(co2_exchange) > 0.0, f"max={max(co2_exchange):.3f} mg CO2/m2/s"),
        ScenarioCheck("harvest non-negative", min(harvest_rate) >= -1e-12, f"min={min(harvest_rate):.6g} mg/m2/s"),
        ScenarioCheck("dry matter yield plausible", 0.0 <= harvested_kg_dm_m2 <= 15.0, f"{harvested_kg_dm_m2:.3f} kg DM/m2"),
        ScenarioCheck("fresh yield plausible", 0.0 <= harvested_kg_fresh_m2 <= 250.0, f"{harvested_kg_fresh_m2:.1f} kg fresh/m2"),
        ScenarioCheck("fruit pool bounded", 0.0 <= max(fruit) / 1000.0 <= 2000.0, f"max={max(fruit) / 1000.0:.1f} g/m2"),
    )


def write_tomato_scenario_outputs(
    result: TomatoScenarioResult,
    output_dir: str | Path,
    *,
    plots: bool = False,
    xarray: bool = False,
) -> tuple[Path, ...]:
    """Write CSV, validation report and optional plot/xarray outputs."""

    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    written = [
        _write_records_csv(result.records, output_path / "tomato_timeseries.csv"),
        _write_validation_report(result, output_path / "validation.md"),
    ]
    if plots:
        written.extend(_write_plots(result, output_path))
    if xarray:
        written.append(_write_dataset(result, output_path))
    return tuple(written)


def _write_records_csv(records: tuple[TomatoCropRecord | StagedTomatoScenarioRecord, ...], path: Path) -> Path:
    fields = tuple(records[0].__dataclass_fields__)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(fields)
        for record in records:
            writer.writerow(getattr(record, field) for field in fields)
    return path


def _write_validation_report(result: TomatoScenarioResult, path: Path) -> Path:
    checks = validate_tomato_scenario(result)
    final = result.final_record
    with path.open("w", encoding="utf-8") as handle:
        handle.write("# Tomato scenario validation\n\n")
        handle.write("## Summary\n\n")
        handle.write(f"- mode: {'staged' if result.staged else 'compact'}\n")
        handle.write(f"- records: {len(result.records)}\n")
        handle.write(f"- final_lai: {final.lai:.6g}\n")
        handle.write(f"- harvested_kg_dm_m2: {final.harvested_mg_m2 / 1e6:.6g}\n")
        handle.write(f"- fruit_pool_g_m2: {final.fruit_mg_m2 / 1000.0:.6g}\n\n")
        handle.write("## Checks\n\n")
        for check in checks:
            status = "PASS" if check.passed else "FAIL"
            handle.write(f"- {status}: {check.name} ({check.detail})\n")
    return path


def _write_dataset(result: TomatoScenarioResult, output_dir: Path) -> Path:
    path = output_dir / "tomato_dataset.nc"
    if result.staged:
        dataset = staged_crop_state_to_dataset(result.final_state, time_s=result.final_record.time_s)
    else:
        dataset = tomato_records_to_dataset(result.records)  # type: ignore[arg-type]
    dataset.to_netcdf(path)
    return path


def _write_plots(result: TomatoScenarioResult, output_dir: Path) -> list[Path]:
    import os

    os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib-greenflux")

    import matplotlib.pyplot as plt

    days = np.array([record.time_s / 86400.0 for record in result.records])
    lai = np.array([record.lai for record in result.records])
    fruit_g_m2 = np.array([record.fruit_mg_m2 for record in result.records]) / 1000.0
    harvested_kg_m2 = np.array([record.harvested_mg_m2 for record in result.records]) / 1e6
    photo = np.array([record.net_photosynthesis_mg_m2_s for record in result.records])
    harvest_rate = np.array([record.harvest_mg_m2_s for record in result.records])

    state_path = output_dir / "tomato_states.png"
    fig, ax1 = plt.subplots(figsize=(11, 6))
    ax1.plot(days, lai, label="LAI", color="tab:green")
    ax1.set_xlabel("Day")
    ax1.set_ylabel("LAI")
    ax2 = ax1.twinx()
    ax2.plot(days, fruit_g_m2, label="Fruit pool", color="tab:red", alpha=0.75)
    ax2.plot(days, harvested_kg_m2, label="Harvested DM", color="tab:purple")
    ax2.set_ylabel("g/m2 fruit, kg/m2 harvest")
    lines = ax1.get_lines() + ax2.get_lines()
    ax1.legend(lines, [line.get_label() for line in lines], loc="upper left")
    fig.tight_layout()
    fig.savefig(state_path, dpi=160)
    plt.close(fig)

    flux_path = output_dir / "tomato_fluxes.png"
    fig, ax = plt.subplots(figsize=(11, 5))
    ax.plot(days, photo, label="Net photosynthesis", color="tab:green")
    ax.plot(days, harvest_rate, label="Harvest rate", color="tab:red")
    ax.set_xlabel("Day")
    ax.set_ylabel("mg/m2/s")
    ax.legend()
    fig.tight_layout()
    fig.savefig(flux_path, dpi=160)
    plt.close(fig)

    return [state_path, flux_path]
