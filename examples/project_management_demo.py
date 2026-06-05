"""Create and inspect a greenhouse project definition."""

from __future__ import annotations

from pathlib import Path

from greenflux.projects.builder import build_project_model_bundle, initial_greenhouse_unit_state
from greenflux.projects.schema import (
    CO2SourceDefinition,
    EnvelopeBoundaryDefinition,
    EnvelopeDefinition,
    EquipmentDefinition,
    GreenhouseGeometryDefinition,
    GreenhouseProject,
    HumidityControlDefinition,
    IrrigationDefinition,
    LightingDefinition,
    ProjectStore,
    ScreenDefinition,
    SimulationCaseDefinition,
    SiteDefinition,
    VentilationDefinition,
    WeatherFileDefinition,
)
from greenflux.projects.store import ProjectStore


def main() -> None:
    project = GreenhouseProject(
        project_id="bleiswijk_tomato",
        name="Bleiswijk tomato",
        site=SiteDefinition(
            name="WUR Bleiswijk",
            latitude_deg=52.03,
            longitude_deg=4.53,
            timezone="Europe/Amsterdam",
            weather_source="greenlight_led_hps",
            weather_file=WeatherFileDefinition(path="weather/bleiswijk.epw", file_type="epw", coerce_year=2020),
        ),
        geometry=GreenhouseGeometryDefinition(
            floor_area_m2=144.0,
            gutter_height_m=4.0,
            roof_height_m=5.0,
            zone_count=2,
            cover_slope_rad=0.43,
        ),
        envelope=EnvelopeDefinition(
            boundaries=(
                EnvelopeBoundaryDefinition(name="roof", area_m2=156.0, u_w_m2_k=1.8),
                EnvelopeBoundaryDefinition(
                    name="corridor_wall",
                    area_m2=80.0,
                    u_w_m2_k=4.0,
                    outdoor_exposure_fraction=0.25,
                ),
            ),
        ),
        equipment=EquipmentDefinition(
            lighting=LightingDefinition(fixture_type="led", installed_power_w_m2=100.0, par_efficiency_umol_j=2.7),
            screens=(
                ScreenDefinition(name="thermal_screen", screen_type="thermal"),
                ScreenDefinition(name="blackout_screen", screen_type="blackout"),
            ),
            ventilation=VentilationDefinition(roof_vent_area_m2=18.0, fan_max_flow_m3_s=8.0),
            humidity=HumidityControlDefinition(dehumidifier_capacity_kg_m2_s=1.0e-5, fogging_capacity_kg_m2_s=2.0e-5),
            co2=CO2SourceDefinition(source_type="tank", capacity_mg_m2_s=20.0, purity=0.99),
            irrigation=IrrigationDefinition(emitter_flow_l_h=2.0, emitters_per_m2=4.0, ec_ds_m=2.5, ph=5.8),
        ),
        simulations=(
            SimulationCaseDefinition(
                name="winter_day",
                stop_s=86400.0,
                dt_s=300.0,
                model="greenhouse_unit",
                forcing_source="greenlight:HPS",
            ),
        ),
    )
    store = ProjectStore("projects")
    path = store.save(project)
    bundle = build_project_model_bundle(project, case_name="winter_day", output_root=Path("outputs/projects"))
    inventory = project.equipment_inventory()
    state = initial_greenhouse_unit_state(project, air_temperature_c=21.0, relative_humidity_percent=75.0, co2_ppm=420.0)

    print(f"project_file={path}")
    print(f"case_output_dir={bundle.output_dir}")
    print(f"unit_floor_area_m2={bundle.unit_parameters.floor_area_m2:.1f}")
    print(f"unit_height_m={bundle.unit_parameters.height_m:.2f}")
    print(f"effective_envelope_u_w_m2_k={bundle.unit_parameters.envelope_u_w_m2_k:.2f}")
    print(f"roof_vent_ratio={inventory.roof_vent.roof_to_floor_area_ratio:.3f}")
    print(f"screen_count={len(inventory.screens)}")
    print(f"fan_max_flow_m3_s={inventory.fan_ventilator.max_flow_m3_s if inventory.fan_ventilator else 0.0:.2f}")
    print(f"initial_air_temperature_k={state.air_temperature_k:.2f}")
    print(f"initial_co2_mg_m3={state.co2_mg_m3:.2f}")


if __name__ == "__main__":
    main()
