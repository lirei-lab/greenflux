"""Run a project simulation with measured GreenLight outdoor weather."""

from __future__ import annotations

import csv
from pathlib import Path

from greenflux.analysis.greenlight_validation import build_greenlight_project
from greenflux.projects.builder import (
    GreenhouseUnitWeatherControls,
    initial_greenhouse_unit_state,
    resolve_project_weather,
    simulate_project_greenhouse_unit,
)


def main() -> None:
    project = build_greenlight_project("HPS")
    case_name = "measured_open_loop"
    weather = resolve_project_weather(project, case_name=case_name)
    initial_state = initial_greenhouse_unit_state(
        project,
        air_temperature_c=21.0,
        relative_humidity_percent=75.0,
        co2_ppm=420.0,
    )
    result = simulate_project_greenhouse_unit(
        project,
        case_name=case_name,
        weather=weather,
        initial_state=initial_state,
        controls=GreenhouseUnitWeatherControls(heating_power_w_m2=20.0),
    )

    output_dir = Path("outputs/projects/greenlight_hps_real_weather")
    output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = output_dir / "timeseries.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            (
                "time_s",
                "outside_temperature_c",
                "outside_rh_percent",
                "global_radiation_w_m2",
                "wind_speed_m_s",
                "air_temperature_c",
                "vapour_pressure_pa",
                "co2_mg_m3",
                "envelope_loss_w_m2",
            )
        )
        for record in result.records:
            inputs = record.inputs
            step = record.step
            writer.writerow(
                (
                    record.time_s,
                    inputs.outside_temperature_k - 273.15,
                    inputs.outside_relative_humidity_percent,
                    inputs.global_radiation_w_m2,
                    inputs.wind_speed_m_s,
                    record.state.air_temperature_k - 273.15,
                    record.state.vapour_pressure_pa,
                    record.state.co2_mg_m3,
                    step.fluxes.envelope_loss_w_m2 if step is not None else "",
                )
            )

    print(f"weather_records={len(weather.records)}")
    print(f"weather_source={weather.records[0].source}")
    print(f"simulation_records={len(result.records)}")
    print(f"final_air_temperature_c={result.final_state.air_temperature_k - 273.15:.2f}")
    print(f"output_csv={csv_path}")


if __name__ == "__main__":
    main()
