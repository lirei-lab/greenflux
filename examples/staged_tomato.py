"""Run the staged tomato crop model and plot fruit-stage outputs."""

from __future__ import annotations

import csv
import os
from dataclasses import dataclass
from pathlib import Path

os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib-greenflux")

import matplotlib.pyplot as plt
import numpy as np

from greenflux.crop import StagedTomatoCropModel, TomatoStagedCropState
from greenflux.systems.examples import load_example_tables

OUTPUT_DIR = Path("outputs")


@dataclass(frozen=True)
class StagedTomatoRecord:
    time_s: float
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


def _par_from_inputs(global_irradiance_w_m2: float, lighting_on: float, lai: float) -> float:
    canopy_absorption = 1.0 - np.exp(-0.7 * max(0.0, lai))
    sun_par = 2.3 * global_irradiance_w_m2 * canopy_absorption
    lighting_par = 1.8 * 100.0 * max(0.0, min(1.0, lighting_on)) * canopy_absorption
    return float(max(0.0, sun_par + lighting_par))


def simulate_staged_tomato() -> tuple[list[StagedTomatoRecord], TomatoStagedCropState]:
    weather, setpoints, _screen = load_example_tables()
    model = StagedTomatoCropModel()
    state = model.initial_state()
    records: list[StagedTomatoRecord] = []

    for current, following in zip(weather.rows, weather.rows[1:]):
        time_s = current[0]
        dt_s = following[0] - current[0]
        setpoint = setpoints.interpolate(time_s)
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
            StagedTomatoRecord(
                time_s=time_s,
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
            )
        )
        state = next_state

    return records, state


def write_csv(records: list[StagedTomatoRecord], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(StagedTomatoRecord.__dataclass_fields__.keys())
        for record in records:
            writer.writerow(getattr(record, field) for field in StagedTomatoRecord.__dataclass_fields__)


def make_plots(records: list[StagedTomatoRecord], state: TomatoStagedCropState, output_dir: Path = OUTPUT_DIR) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    days = np.array([record.time_s / 86400.0 for record in records])
    lai = np.array([record.lai for record in records])
    fruit = np.array([record.fruit_mg_m2 for record in records]) / 1000.0
    fruit_count = np.array([record.fruit_count_m2 for record in records])
    harvested = np.array([record.harvested_mg_m2 for record in records]) / 1e6

    fig, ax1 = plt.subplots(figsize=(11, 6))
    ax1.plot(days, lai, label="LAI", color="tab:green")
    ax1.plot(days, harvested, label="Harvested DM", color="tab:purple")
    ax1.set_xlabel("Day")
    ax1.set_ylabel("LAI, kg/m2 harvest")
    ax2 = ax1.twinx()
    ax2.plot(days, fruit, label="Fruit biomass", color="tab:red")
    ax2.plot(days, fruit_count, label="Fruit count", color="tab:blue", alpha=0.75)
    ax2.set_ylabel("g/m2 fruit, fruits/m2")
    lines = ax1.get_lines() + ax2.get_lines()
    ax1.legend(lines, [line.get_label() for line in lines], loc="upper left")
    fig.tight_layout()
    fig.savefig(output_dir / "tomato_staged_states.png", dpi=160)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(11, 5))
    stages = np.arange(1, len(state.fruit.fruit_biomass_mg_m2) + 1)
    ax.bar(stages, state.fruit.fruit_biomass_mg_m2 / 1000.0, color="tab:red", alpha=0.8)
    ax.set_xlabel("Fruit development stage")
    ax.set_ylabel("Final biomass [g/m2]")
    fig.tight_layout()
    fig.savefig(output_dir / "tomato_staged_fruit_stages.png", dpi=160)
    plt.close(fig)


def main() -> None:
    records, state = simulate_staged_tomato()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    write_csv(records, OUTPUT_DIR / "tomato_staged_timeseries.csv")
    make_plots(records, state)
    final = records[-1]
    print(f"records={len(records)}")
    print(f"final_lai={final.lai:.3f}")
    print(f"harvested_kg_m2={final.harvested_mg_m2 / 1e6:.3f}")
    print(f"fruit_pool_g_m2={final.fruit_mg_m2 / 1000:.1f}")
    print(f"fruit_count_m2={final.fruit_count_m2:.1f}")
    print(f"plots_dir={OUTPUT_DIR.resolve()}")


if __name__ == "__main__":
    main()
