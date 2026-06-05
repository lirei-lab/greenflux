"""Run a small tomato crop parameter sweep."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from greenflux.analysis.sensitivity import dataclass_parameter_sweep
from greenflux.crop import TomatoCropModel, TomatoCropParameters, TomatoCropRecord, TomatoCropState
from greenflux.systems.examples import load_example_tables


OUTPUT_DIR = Path("outputs")


@dataclass(frozen=True)
class TomatoSensitivitySummary:
    lai_max: float
    final_lai: float
    harvested_kg_m2: float
    fruit_pool_g_m2: float


def _par_from_inputs(global_irradiance_w_m2: float, lighting_on: float, lai: float) -> float:
    canopy_absorption = 1.0 - np.exp(-0.7 * max(0.0, lai))
    return float(max(0.0, 2.3 * global_irradiance_w_m2 * canopy_absorption + 180.0 * lighting_on * canopy_absorption))


def simulate_tomato_with_parameters(parameters: TomatoCropParameters) -> list[TomatoCropRecord]:
    weather, setpoints, _screen = load_example_tables()
    model = TomatoCropModel(parameters)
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


def run_sweep() -> tuple[TomatoSensitivitySummary, ...]:
    cases = dataclass_parameter_sweep(
        TomatoCropParameters(),
        {"lai_max": (2.3, 2.7, 3.1)},
        simulate=simulate_tomato_with_parameters,
        metrics={
            "final_lai": lambda records: records[-1].lai,
            "harvested_kg_m2": lambda records: records[-1].harvested_mg_m2 / 1e6,
            "fruit_pool_g_m2": lambda records: records[-1].fruit_mg_m2 / 1000.0,
        },
    )
    return tuple(
        TomatoSensitivitySummary(
            lai_max=case.overrides["lai_max"],
            final_lai=case.metrics["final_lai"],
            harvested_kg_m2=case.metrics["harvested_kg_m2"],
            fruit_pool_g_m2=case.metrics["fruit_pool_g_m2"],
        )
        for case in cases
    )


def write_csv(rows: tuple[TomatoSensitivitySummary, ...], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(TomatoSensitivitySummary.__dataclass_fields__.keys())
        for row in rows:
            writer.writerow(getattr(row, field) for field in TomatoSensitivitySummary.__dataclass_fields__)


def main() -> None:
    rows = run_sweep()
    write_csv(rows, OUTPUT_DIR / "tomato_sensitivity.csv")
    for row in rows:
        print(
            f"lai_max={row.lai_max:.1f}, final_lai={row.final_lai:.3f}, "
            f"harvested_kg_m2={row.harvested_kg_m2:.3f}, fruit_pool_g_m2={row.fruit_pool_g_m2:.1f}"
        )


if __name__ == "__main__":
    main()
