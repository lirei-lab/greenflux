"""Simulate the tomato crop example and generate plots."""

from __future__ import annotations

import csv
import os
from pathlib import Path

os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib-greenflux")

import matplotlib.pyplot as plt
import numpy as np

from greenflux.crop import TomatoCropModel, TomatoCropRecord, TomatoCropState
from greenflux.systems.examples import load_example_tables


OUTPUT_DIR = Path("outputs")


def _par_from_inputs(global_irradiance_w_m2: float, lighting_on: float, lai: float) -> float:
    canopy_absorption = 1.0 - np.exp(-0.7 * max(0.0, lai))
    sun_par = 2.3 * global_irradiance_w_m2 * canopy_absorption
    lighting_par = 1.8 * 100.0 * max(0.0, min(1.0, lighting_on)) * canopy_absorption
    return float(max(0.0, sun_par + lighting_par))


def simulate_tomato() -> list[TomatoCropRecord]:
    weather, setpoints, _screen = load_example_tables()
    model = TomatoCropModel()
    state = TomatoCropState()
    records: list[TomatoCropRecord] = []

    for current, following in zip(weather.rows, weather.rows[1:]):
        time_s = current[0]
        dt_s = following[0] - current[0]
        setpoint = setpoints.interpolate(time_s)
        temperature_c = setpoint[1]
        co2_umol_mol = setpoint[2]
        lai = model.lai(state)
        par = _par_from_inputs(current[4], current[9], lai)
        next_state, rates = model.step(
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

    return records


def write_csv(records: list[TomatoCropRecord], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(TomatoCropRecord.__dataclass_fields__.keys())
        for record in records:
            writer.writerow(getattr(record, field) for field in TomatoCropRecord.__dataclass_fields__)


def make_plots(records: list[TomatoCropRecord], output_dir: Path = OUTPUT_DIR) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    days = np.array([record.time_s / 86400.0 for record in records])
    temperature = np.array([record.temperature_c for record in records])
    co2 = np.array([record.co2_umol_mol for record in records])
    par = np.array([record.par_umol_m2_s for record in records])
    lai = np.array([record.lai for record in records])
    buffer = np.array([record.buffer_mg_m2 for record in records]) / 1000.0
    fruit = np.array([record.fruit_mg_m2 for record in records]) / 1000.0
    harvested = np.array([record.harvested_mg_m2 for record in records]) / 1e6
    photo = np.array([record.net_photosynthesis_mg_m2_s for record in records])
    harvest_rate = np.array([record.harvest_mg_m2_s for record in records])

    fig, axes = plt.subplots(3, 1, figsize=(11, 8), sharex=True)
    axes[0].plot(days, temperature, color="tab:red")
    axes[0].set_ylabel("Canopy T [C]")
    axes[1].plot(days, co2, color="tab:green")
    axes[1].set_ylabel("CO2 [umol/mol]")
    axes[2].plot(days, par, color="tab:orange")
    axes[2].set_ylabel("PAR [umol/m2/s]")
    axes[2].set_xlabel("Day")
    fig.tight_layout()
    fig.savefig(output_dir / "tomato_climate_inputs.png", dpi=160)
    plt.close(fig)

    fig, ax1 = plt.subplots(figsize=(11, 6))
    ax1.plot(days, lai, label="LAI", color="tab:green")
    ax1.set_ylabel("LAI")
    ax2 = ax1.twinx()
    ax2.plot(days, buffer, label="Buffer", color="tab:blue", alpha=0.7)
    ax2.plot(days, fruit, label="Fruit pool", color="tab:red", alpha=0.7)
    ax2.plot(days, harvested, label="Harvested DM", color="tab:purple")
    ax2.set_ylabel("g/m2 pools, kg/m2 harvest")
    lines = ax1.get_lines() + ax2.get_lines()
    ax1.legend(lines, [line.get_label() for line in lines], loc="upper left")
    ax1.set_xlabel("Day")
    fig.tight_layout()
    fig.savefig(output_dir / "tomato_growth_states.png", dpi=160)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(11, 5))
    ax.plot(days, photo, label="Net photosynthesis", color="tab:green")
    ax.plot(days, harvest_rate, label="Harvest rate", color="tab:red")
    ax.set_xlabel("Day")
    ax.set_ylabel("mg/m2/s")
    ax.legend()
    fig.tight_layout()
    fig.savefig(output_dir / "tomato_fluxes.png", dpi=160)
    plt.close(fig)


def main() -> None:
    records = simulate_tomato()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    write_csv(records, OUTPUT_DIR / "tomato_timeseries.csv")
    make_plots(records)
    final = records[-1]
    print(f"records={len(records)}")
    print(f"final_lai={final.lai:.3f}")
    print(f"harvested_kg_m2={final.harvested_mg_m2 / 1e6:.3f}")
    print(f"fruit_pool_g_m2={final.fruit_mg_m2 / 1000:.1f}")
    print(f"plots_dir={OUTPUT_DIR.resolve()}")


if __name__ == "__main__":
    main()
