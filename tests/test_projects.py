import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from greenflux.io.calibration_data import CalibrationClimateRecord
from greenflux.constants import WATER_VAPOUR_GAS_CONSTANT_J_KG_K
from greenflux.systems.greenhouse_unit import VAPOUR_CAPACITY_REFERENCE_TEMPERATURE_K
from greenflux.projects.builder import (
    CalibrationControlDataset,
    GreenhouseUnitWeatherControls,
    _apply_profile_to_project,
    build_greenhouse_unit,
    build_project_model_bundle,
    greenhouse_unit_weather_input_schedule,
    initial_greenhouse_unit_state,
    resolve_project_control_dataset,
    resolve_project_weather,
    simulate_project_greenhouse_unit,
)
from greenflux.projects.calibration import calibrate_greenlight_project
from greenflux.projects.runs import (
    ProjectWorkspace,
    _project_run_initial_state,
    run_project_greenhouse_unit_case,
)
from greenflux.projects.schema import (
    CO2MixingDefinition,
    CO2SourceDefinition,
    CropDefinition,
    EnvelopeBoundaryDefinition,
    EnvelopeDefinition,
    EquipmentDefinition,
    GreenhouseCalibrationProfile,
    GreenhouseGeometryDefinition,
    GreenhouseProject,
    HumidityControlDefinition,
    IrrigationDefinition,
    LightingDefinition,
    ScreenDefinition,
    SimulationCaseDefinition,
    SiteDefinition,
    VentilationDefinition,
    WeatherFileDefinition,
)
from greenflux.projects.store import ProjectStore
from greenflux.systems.greenhouse_unit import GreenhouseUnit
from greenflux.weather import WeatherDataset, WeatherRecord


def _project() -> GreenhouseProject:
    return GreenhouseProject(
        project_id="bleiswijk_tomato",
        name="Bleiswijk tomato demo",
        site=SiteDefinition(
            name="WUR Bleiswijk",
            latitude_deg=52.03,
            longitude_deg=4.53,
            elevation_m=-5.0,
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
            span_count=4,
            bay_count=6,
        ),
        equipment=EquipmentDefinition(
            lighting=LightingDefinition(fixture_type="led", installed_power_w_m2=100.0, par_efficiency_umol_j=2.7),
            screens=(
                ScreenDefinition(name="thermal_screen", screen_type="thermal"),
                ScreenDefinition(name="blackout_screen", screen_type="blackout"),
            ),
            ventilation=VentilationDefinition(roof_to_floor_area_ratio=0.12, fan_max_flow_m3_s=8.0),
            humidity=HumidityControlDefinition(dehumidifier_capacity_kg_m2_s=1.0e-5, fogging_capacity_kg_m2_s=2.0e-5),
            co2=CO2SourceDefinition(source_type="tank", capacity_mg_m2_s=20.0, purity=0.99),
            irrigation=IrrigationDefinition(
                emitter_flow_l_h=2.0,
                emitters_per_m2=4.0,
                uniformity=0.92,
                ec_ds_m=2.5,
                ph=5.8,
                nutrient_concentration_mg_l={"N": 180.0, "K": 260.0},
            ),
        ),
        crop=CropDefinition(crop_type="tomato", cultivar="Sunstream"),
        simulations=(SimulationCaseDefinition(name="winter_day", stop_s=86400.0, dt_s=300.0, forcing_source="greenlight:HPS"),),
        metadata={"owner": "research"},
    )


def _project_with_buffer_nodes() -> GreenhouseProject:
    """A project with the thermal-mass and moisture-buffer nodes enabled.

    Exercises the two new IVP buffer-state CSV columns (D-06) and the
    moisture-buffer clip accumulator routing (D-03/D-04).
    """

    base = _project()
    return replace(
        base,
        crop=replace(
            base.crop,
            thermal_mass_node_enabled=True,
            moisture_buffer_node_enabled=True,
        ),
    )


def _calibration_record(index: int) -> CalibrationClimateRecord:
    return CalibrationClimateRecord(
        time_s=300.0 * index,
        timestamp=datetime(2009, 10, 19, 15, 15) + timedelta(minutes=5 * index),
        source="greenlight:HPS",
        outside_temperature_c=10.0,
        outside_relative_humidity_percent=60.0,
        global_radiation_w_m2=100.0,
        wind_speed_m_s=3.0,
        indoor_temperature_c=22.0,
        indoor_relative_humidity_percent=70.0,
        indoor_co2_ppm=650.0,
        lighting_percent=50.0,
        energy_screen_percent=20.0,
        blackout_screen_percent=0.0,
        vent_lee_percent=5.0,
        vent_wind_percent=5.0,
        pipe_grow_temperature_c=35.0,
        pipe_low_temperature_c=45.0,
        co2_injection=1.0,
    )


class GreenhouseProjectTest(unittest.TestCase):
    def test_project_validates_and_builds_parameters(self):
        project = _project()

        project.validate()
        unit_parameters = project.to_greenhouse_unit_parameters()
        greenhouse_1_parameters = project.to_greenhouse_1_parameters()

        self.assertEqual(unit_parameters.floor_area_m2, 144.0)
        self.assertEqual(unit_parameters.height_m, 4.5)
        self.assertEqual(unit_parameters.lighting_par_umol_j, 2.7)
        self.assertEqual(greenhouse_1_parameters.surface_m2, 144.0)
        self.assertEqual(greenhouse_1_parameters.illumination_power_w_m2, 100.0)

    def test_geometry_creates_asset_with_zones(self):
        asset = _project().greenhouse_asset()

        self.assertEqual(asset.name, "bleiswijk_tomato")
        self.assertEqual(asset.volume_m3, 648.0)
        self.assertEqual(len(asset.zones), 2)
        self.assertEqual(asset.zones[0].floor_area_m2, 72.0)

    def test_project_mapping_roundtrip(self):
        profile = GreenhouseCalibrationProfile(
            name="measured_replay",
            source="unit-test",
            score=1.2,
            valid_record_count=12,
            dropped_record_count=1,
            pipe_heat_transfer_multiplier=0.7,
            effective_envelope_u_w_m2_k=1.8,
            ventilation_opening_scale=0.2,
            condensation_multiplier=0.6,
            co2_pulse_gain=0.25,
            co2_pulse_time_constant_s=900.0,
            co2_local_volume_fraction=0.35,
            co2_local_exchange_rate_s=0.002,
            co2_local_injection_capture_fraction=0.4,
            co2_sensor_global_weight=0.25,
            dynamic_condensation_enabled=True,
            cover_condensation_area_fraction=0.8,
            cover_condensation_air_temperature_weight=0.2,
            cover_condensation_time_constant_s=1200.0,
            cover_condensation_heat_exchange_base_w_m2_k=3.1,
            cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s=1.5,
        )
        project = replace(
            _project(),
            envelope=replace(
                _project().envelope,
                cover_condensation_enabled=True,
                cover_condensation_area_fraction=0.8,
                cover_condensation_air_temperature_weight=0.2,
                cover_condensation_time_constant_s=1200.0,
                cover_condensation_heat_exchange_base_w_m2_k=3.1,
                cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s=1.5,
                screen_condensation_enabled=True,
                screen_condensation_area_fraction=0.6,
                floor_condensation_enabled=True,
                floor_condensation_area_fraction=0.9,
            ),
            equipment=replace(
                _project().equipment,
                co2_mixing=CO2MixingDefinition(
                    local_volume_fraction=0.35,
                    exchange_rate_s=0.002,
                    injection_capture_fraction=0.4,
                    sensor_global_weight=0.25,
                ),
            ),
            calibration_profiles=(profile,),
        )

        loaded = GreenhouseProject.from_mapping(project.to_mapping())

        self.assertEqual(loaded.project_id, project.project_id)
        self.assertEqual(loaded.site.timezone, "Europe/Amsterdam")
        self.assertEqual(loaded.site.weather_file.file_type, "epw")
        self.assertEqual(loaded.crop.cultivar, "Sunstream")
        self.assertEqual(len(loaded.equipment.screens), 2)
        self.assertEqual(loaded.equipment.ventilation.fan_max_flow_m3_s, 8.0)
        self.assertAlmostEqual(loaded.equipment.co2_mixing.local_volume_fraction, 0.35)
        self.assertAlmostEqual(loaded.equipment.co2_mixing.sensor_global_weight, 0.25)
        self.assertEqual(loaded.equipment.irrigation.nutrient_concentration_mg_l["K"], 260.0)
        self.assertEqual(loaded.simulation_case("winter_day").dt_s, 300.0)
        self.assertAlmostEqual(loaded.calibration_profile().score, 1.2)
        self.assertAlmostEqual(loaded.calibration_profile().co2_pulse_time_constant_s, 900.0)
        self.assertAlmostEqual(loaded.calibration_profile().co2_local_injection_capture_fraction, 0.4)
        self.assertTrue(loaded.envelope.cover_condensation_enabled)
        self.assertAlmostEqual(loaded.to_greenhouse_unit_parameters().cover_condensation.area_fraction, 0.8)
        self.assertTrue(loaded.envelope.screen_condensation_enabled)
        self.assertAlmostEqual(loaded.to_greenhouse_unit_parameters().screen_condensation.area_fraction, 0.6)
        self.assertTrue(loaded.envelope.floor_condensation_enabled)
        self.assertAlmostEqual(loaded.to_greenhouse_unit_parameters().floor_condensation.area_fraction, 0.9)
        self.assertTrue(loaded.calibration_profile().dynamic_condensation_enabled)
        self.assertAlmostEqual(loaded.calibration_profile().cover_condensation_time_constant_s, 1200.0)

    def test_project_rejects_duplicate_calibration_profiles(self):
        profile = GreenhouseCalibrationProfile(name="measured_replay")
        project = replace(_project(), calibration_profiles=(profile, profile))

        with self.assertRaises(ValueError):
            project.validate()

    def test_envelope_boundaries_drive_effective_cover_u(self):
        envelope = EnvelopeDefinition(
            cover_u_w_m2_k=5.5,
            boundaries=(
                EnvelopeBoundaryDefinition(name="roof", area_m2=156.0, u_w_m2_k=1.8),
                EnvelopeBoundaryDefinition(
                    name="corridor_wall",
                    area_m2=80.0,
                    u_w_m2_k=4.0,
                    outdoor_exposure_fraction=0.25,
                ),
            ),
        )
        project = replace(_project(), envelope=envelope)

        expected_u = (156.0 * 1.8 + 80.0 * 4.0 * 0.25) / 144.0
        loaded = GreenhouseProject.from_mapping(project.to_mapping())
        unit_parameters = loaded.to_greenhouse_unit_parameters()
        greenhouse_1_parameters = loaded.to_greenhouse_1_parameters()

        self.assertAlmostEqual(loaded.envelope.effective_cover_u_w_m2_k(floor_area_m2=144.0), expected_u)
        self.assertAlmostEqual(unit_parameters.envelope_u_w_m2_k, expected_u)
        self.assertIsNotNone(unit_parameters.envelope_assembly)
        self.assertEqual(unit_parameters.envelope_assembly.boundaries[0].name, "roof")
        self.assertAlmostEqual(greenhouse_1_parameters.cover_u_w_m2_k, expected_u)
        self.assertEqual(loaded.envelope.boundaries[1].name, "corridor_wall")

    def test_ventilation_can_use_real_roof_vent_area(self):
        ventilation = VentilationDefinition(roof_to_floor_area_ratio=0.12, roof_vent_area_m2=18.0)

        self.assertAlmostEqual(ventilation.effective_roof_to_floor_area_ratio(floor_area_m2=144.0), 0.125)
        self.assertAlmostEqual(ventilation.to_roof_vent(floor_area_m2=144.0).roof_to_floor_area_ratio, 0.125)
        with self.assertRaises(ValueError):
            ventilation.to_roof_vent()

    def test_project_passes_ventilation_resistance_to_unit_parameters(self):
        project = replace(
            _project(),
            equipment=replace(
                _project().equipment,
                ventilation=VentilationDefinition(
                    roof_to_floor_area_ratio=0.12,
                    flow_resistance_coefficient=12.0,
                    screen_flow_resistance_coefficient=4.0,
                ),
            ),
        )

        unit_parameters = project.to_greenhouse_unit_parameters()

        self.assertAlmostEqual(unit_parameters.roof_vent.flow_resistance_coefficient, 12.0)
        self.assertAlmostEqual(unit_parameters.roof_vent.screen_flow_resistance_coefficient, 4.0)

    def test_transpiration_sensible_fraction_threads_to_unit_and_defaults_off(self):
        base = _project()
        self.assertEqual(base.crop.transpiration_sensible_fraction, 0.0)
        self.assertEqual(base.to_greenhouse_unit_parameters().transpiration_sensible_fraction, 0.0)

        project = replace(base, crop=replace(base.crop, transpiration_sensible_fraction=1.0))
        self.assertEqual(project.to_greenhouse_unit_parameters().transpiration_sensible_fraction, 1.0)
        restored = GreenhouseProject.from_mapping(project.to_mapping())
        self.assertEqual(restored.crop.transpiration_sensible_fraction, 1.0)

        with self.assertRaises(ValueError):
            replace(base, crop=replace(base.crop, transpiration_sensible_fraction=1.5)).validate()

    def test_project_store_saves_and_loads(self):
        project = _project()
        with tempfile.TemporaryDirectory() as directory:
            store = ProjectStore(directory)
            path = store.save(project)
            loaded = store.load("bleiswijk_tomato")

        self.assertEqual(path.name, "project.json")
        self.assertEqual(loaded.name, project.name)
        self.assertEqual(loaded.equipment.lighting.fixture_type, "led")

    def test_equipment_definition_creates_inventory_models(self):
        project = _project()

        screens = project.equipment.screen_models()
        roof_vent = project.equipment.ventilation.to_roof_vent()
        fan = project.equipment.ventilation.to_fan_ventilator(floor_area_m2=project.geometry.floor_area_m2)
        infiltration = project.equipment.ventilation.to_infiltration()
        dehumidifier = project.equipment.humidity.to_dehumidifier()
        fogging = project.equipment.humidity.to_fogging_system()
        co2_source = project.equipment.co2.to_source()
        dripper = project.equipment.irrigation.to_dripper_line()
        solution = project.equipment.irrigation.to_solution()
        inventory = project.equipment_inventory()

        self.assertEqual([screen.name for screen in screens], ["thermal_screen", "blackout_screen"])
        self.assertLess(screens[1].effect(1.0).transmitted_shortwave_fraction, 0.05)
        self.assertEqual(roof_vent.roof_to_floor_area_ratio, 0.12)
        self.assertAlmostEqual(fan.output(0.5).air_exchange_m3_m2_s, 4.0 / 144.0)
        self.assertGreater(infiltration.output(wind_speed_m_s=3.0).air_exchange_m3_m2_s, 0.0)
        self.assertAlmostEqual(dehumidifier.output(control=1.0).vapour_removed_kg_m2_s, 1.0e-5)
        self.assertAlmostEqual(fogging.output(0.5).vapour_added_kg_m2_s, 1.0e-5)
        unit_parameters = project.to_greenhouse_unit_parameters()
        self.assertIsNotNone(unit_parameters.dehumidifier)
        self.assertIsNotNone(unit_parameters.fogging_system)
        self.assertAlmostEqual(co2_source.dose(1.0).co2_flow_mg_m2_s, 19.8)
        self.assertAlmostEqual(dripper.max_flow_kg_m2_s, 8.0 / 3600.0)
        self.assertEqual(solution.ph, 5.8)
        self.assertEqual(inventory.fan_ventilator.max_flow_m3_s, 8.0)
        self.assertEqual(inventory.fertigation_solution.ec_ds_m, 2.5)

    def test_co2_capacity_and_loss_multipliers_reach_unit_and_inventory(self):
        project = replace(
            _project(),
            equipment=replace(
                _project().equipment,
                co2=CO2SourceDefinition(
                    source_type="tank",
                    capacity_mg_m2_s=5.0,
                    capacity_multiplier=1.5,
                    ventilation_loss_multiplier=0.6,
                ),
            ),
        )

        unit_parameters = project.to_greenhouse_unit_parameters()
        inventory = project.equipment_inventory()

        self.assertAlmostEqual(unit_parameters.co2_ventilation_exchange_multiplier, 0.6)
        self.assertAlmostEqual(inventory.co2_source.dose(1.0).co2_flow_mg_m2_s, 7.5 * 0.999)

    def test_project_co2_mixing_definition_reaches_unit_and_inventory(self):
        project = replace(
            _project(),
            equipment=replace(
                _project().equipment,
                co2_mixing=CO2MixingDefinition(
                    local_volume_fraction=0.25,
                    exchange_rate_s=0.001,
                    injection_capture_fraction=0.6,
                    sensor_global_weight=0.2,
                ),
            ),
        )

        unit_parameters = project.to_greenhouse_unit_parameters()
        inventory = project.equipment_inventory()

        self.assertAlmostEqual(unit_parameters.co2_local_mixing.local_volume_fraction, 0.25)
        self.assertAlmostEqual(unit_parameters.co2_local_mixing.injection_capture_fraction, 0.6)
        self.assertAlmostEqual(inventory.co2_local_mixing.exchange_rate_s, 0.001)
        self.assertAlmostEqual(inventory.co2_local_mixing.sensor_global_weight, 0.2)

    def test_builder_creates_unit_and_initial_state(self):
        project = _project()

        unit = build_greenhouse_unit(project)
        state = initial_greenhouse_unit_state(project, air_temperature_c=21.0, relative_humidity_percent=75.0, co2_ppm=420.0)
        bundle = build_project_model_bundle(project, case_name="winter_day", output_root=Path("outputs/projects"))

        self.assertIsInstance(unit, GreenhouseUnit)
        self.assertGreater(state.vapour_pressure_pa, 0.0)
        self.assertAlmostEqual(state.co2_mg_m3, 814.8)
        self.assertEqual(bundle.output_dir, Path("outputs/projects/bleiswijk_tomato/winter_day"))

    def test_resolve_project_weather_uses_declared_weather_file(self):
        project = replace(
            _project(),
            simulations=(SimulationCaseDefinition(name="epw_case", stop_s=3600.0, dt_s=900.0),),
        )
        dataset = WeatherDataset(
            records=(
                WeatherRecord(time_s=0.0, timestamp=None, source="epw", temperature_c=5.0, relative_humidity_percent=80.0),
                WeatherRecord(time_s=3600.0, timestamp=None, source="epw", temperature_c=6.0, relative_humidity_percent=78.0),
            ),
            source_path="weather/bleiswijk.epw",
        )

        with patch("greenflux.projects.builder.load_weather_file", return_value=dataset) as loader:
            resolved = resolve_project_weather(project, case_name="epw_case", project_root=Path("/project/root"))

        self.assertEqual(resolved.records[-1].temperature_c, 6.0)
        loader.assert_called_once_with(Path("/project/root/weather/bleiswijk.epw"), file_type="epw", coerce_year=2020)

    def test_forcing_source_resolves_greenlight_real_weather(self):
        weather_path = Path("data/raw/greenlight_led_hps/Raw data/Weather raw.csv")
        if not weather_path.exists():
            self.skipTest("GreenLight raw dataset is not available")
        project = _project()

        weather = resolve_project_weather(project, case_name="winter_day")

        self.assertGreater(len(weather.records), 10)
        self.assertEqual(weather.records[0].source, "greenlight:HPS")
        self.assertIsNotNone(weather.records[0].temperature_c)
        self.assertIsNotNone(weather.records[0].global_horizontal_w_m2)

    def test_weather_input_schedule_uses_measured_record_at_time(self):
        dataset = WeatherDataset(
            records=(
                WeatherRecord(time_s=0.0, timestamp=None, source="measured", temperature_c=5.0, relative_humidity_percent=80.0),
                WeatherRecord(
                    time_s=900.0,
                    timestamp=None,
                    source="measured",
                    temperature_c=7.0,
                    relative_humidity_percent=75.0,
                    global_horizontal_w_m2=50.0,
                    wind_speed_m_s=3.0,
                ),
            )
        )
        schedule = greenhouse_unit_weather_input_schedule(dataset)

        inputs = schedule(1000.0, initial_greenhouse_unit_state(_project()))

        self.assertAlmostEqual(inputs.outside_temperature_k, 280.15)
        self.assertEqual(inputs.outside_relative_humidity_percent, 75.0)
        self.assertEqual(inputs.global_radiation_w_m2, 50.0)
        self.assertEqual(inputs.wind_speed_m_s, 3.0)

    def test_weather_input_schedule_can_apply_measured_controls(self):
        project = _project()
        dataset = WeatherDataset(
            records=(
                WeatherRecord(time_s=0.0, timestamp=None, source="measured", temperature_c=5.0, relative_humidity_percent=80.0),
            )
        )
        controls = GreenhouseUnitWeatherControls(
            roof_opening=0.0,
            screen_closure=0.0,
            heating_power_w_m2=0.0,
            lighting_power_w_m2=0.0,
            co2_injection_mg_m2_s=0.0,
        )
        measured = _calibration_record(0)
        schedule = greenhouse_unit_weather_input_schedule(
            dataset,
            controls=controls,
            project=project,
            measured_controls=type("Controls", (), {"record_at": lambda _self, _time_s: measured})(),
        )

        inputs = schedule(0.0, initial_greenhouse_unit_state(project))

        self.assertGreater(inputs.roof_opening, 0.0)
        self.assertGreater(inputs.screen_closure, 0.0)
        self.assertGreater(inputs.lighting_power_w_m2, 0.0)
        self.assertGreater(inputs.heating_power_w_m2, 0.0)
        self.assertGreater(inputs.co2_injection_mg_m2_s, 0.0)

    def test_weather_input_schedule_applies_condensation_without_measured_controls(self):
        """A project without a measured-control dataset must still condense on the cover.

        Every non-replay caller (studies, forward runs) builds its schedule from weather
        alone. Dropping the calibrated ``condensation_multiplier`` there removes the
        dominant passive dehumidification path of a closed winter greenhouse.
        """

        project = _project()
        dataset = WeatherDataset(
            records=(
                WeatherRecord(
                    time_s=0.0,
                    timestamp=None,
                    source="measured",
                    temperature_c=2.0,
                    relative_humidity_percent=80.0,
                    wind_speed_m_s=3.0,
                ),
            )
        )
        schedule = greenhouse_unit_weather_input_schedule(dataset, project=project)
        state = replace(initial_greenhouse_unit_state(project), vapour_pressure_pa=1800.0)

        inputs = schedule(0.0, state)

        self.assertGreater(inputs.vapour_sink_kg_m2_s, 0.0)

    def test_weather_input_schedule_without_project_has_no_condensation(self):
        """No project means no calibration profile, so there is no sink to apply."""

        dataset = WeatherDataset(
            records=(
                WeatherRecord(
                    time_s=0.0,
                    timestamp=None,
                    source="measured",
                    temperature_c=2.0,
                    relative_humidity_percent=80.0,
                    wind_speed_m_s=3.0,
                ),
            )
        )
        schedule = greenhouse_unit_weather_input_schedule(dataset)
        state = replace(initial_greenhouse_unit_state(_project()), vapour_pressure_pa=1800.0)

        self.assertEqual(schedule(0.0, state).vapour_sink_kg_m2_s, 0.0)

    def test_resolve_project_control_dataset_loads_agc_controls(self):
        project = replace(
            _project(),
            simulations=(SimulationCaseDefinition(name="agc_case", stop_s=300.0, dt_s=300.0, forcing_source="agc:Reference"),),
        )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "agc_2019" / "Weather").mkdir(parents=True)
            (root / "agc_2019" / "Reference").mkdir(parents=True)
            (root / "agc_2019" / "Weather" / "Weather.csv").write_text(
                "%time,AbsHumOut,Iglob,PARout,Rain,Rhout,Tout,Windsp\n"
                "43815,6.2,0,0,0,80.6,6.9,4.7\n"
                "43815.00347,6.2,10,20,0,79.0,7.1,4.5\n",
                encoding="utf-8",
            )
            (root / "agc_2019" / "Reference" / "GreenhouseClimate.csv").write_text(
                "%time,AssimLight,BlackScr,CO2air,EnScr,HumDef,PipeGrow,PipeLow,Rhair,Tair,Tot_PAR,VentLee,Ventwind,co2_dos\n"
                "43815,0,35,472,100,7.2,35,45.2,60.6,20.9,12,1,0,1\n"
                "43815.00347,10,85,501,100,6.9,36,43.6,61.4,20.7,22,1,0,0\n",
                encoding="utf-8",
            )

            controls = resolve_project_control_dataset(project, case_name="agc_case", data_root=root)

        self.assertIsNotNone(controls)
        self.assertEqual(len(controls.records), 2)
        self.assertEqual(controls.records[1].lighting_percent, 10.0)

    def test_simulate_project_greenhouse_unit_runs_against_weather_dataset(self):
        project = replace(_project(), simulations=(SimulationCaseDefinition(name="weather_case", stop_s=1800.0, dt_s=900.0),))
        dataset = WeatherDataset(
            records=(
                WeatherRecord(time_s=0.0, timestamp=None, source="measured", temperature_c=5.0, relative_humidity_percent=80.0),
                WeatherRecord(time_s=900.0, timestamp=None, source="measured", temperature_c=6.0, relative_humidity_percent=78.0),
                WeatherRecord(time_s=1800.0, timestamp=None, source="measured", temperature_c=7.0, relative_humidity_percent=76.0),
            )
        )

        result = simulate_project_greenhouse_unit(project, case_name="weather_case", weather=dataset)

        self.assertEqual(result.times_s, (0.0, 900.0, 1800.0))
        self.assertAlmostEqual(result.records[1].inputs.outside_temperature_k, 278.15)
        self.assertAlmostEqual(result.records[2].inputs.outside_temperature_k, 279.15)

    def test_project_run_honors_profile_screen_insulation_factor(self):
        # project-run must apply the calibrated envelope_screen_insulation_factor
        # from the selected profile (the profile otherwise reaches only the input
        # schedule, leaving the unit-parameter fields inert).
        case = replace(
            _project(),
            simulations=(SimulationCaseDefinition(name="weather_case", stop_s=3600.0, dt_s=300.0),),
        )
        dataset = WeatherDataset(
            records=tuple(
                WeatherRecord(time_s=300.0 * i, timestamp=None, source="measured", temperature_c=0.0, relative_humidity_percent=80.0)
                for i in range(13)
            )
        )
        controls = GreenhouseUnitWeatherControls(screen_closure=1.0, heating_power_w_m2=40.0)

        def final_air_k(factor: float) -> float:
            project = replace(
                case,
                calibration_profiles=(
                    GreenhouseCalibrationProfile(name="measured_replay", envelope_screen_insulation_factor=factor),
                ),
            )
            result = simulate_project_greenhouse_unit(
                project, case_name="weather_case", weather=dataset, controls=controls
            )
            return result.records[-1].state.air_temperature_k

        # Crediting the closed screen's insulation halves the envelope loss, so the
        # air stays warmer than with the byte-stable 0.0 default.
        self.assertGreater(final_air_k(0.5), final_air_k(0.0))

    def test_project_run_honors_profile_effective_envelope_u(self):
        # project-run must apply the selected profile's calibrated
        # effective_envelope_u_w_m2_k (so selecting a different profile actually
        # changes the envelope loss, not just the input-schedule controls).
        case = replace(
            _project(),
            simulations=(SimulationCaseDefinition(name="weather_case", stop_s=3600.0, dt_s=300.0),),
        )
        dataset = WeatherDataset(
            records=tuple(
                WeatherRecord(time_s=300.0 * i, timestamp=None, source="measured", temperature_c=0.0, relative_humidity_percent=80.0)
                for i in range(13)
            )
        )
        controls = GreenhouseUnitWeatherControls(heating_power_w_m2=40.0)

        def final_air_k(u: float) -> float:
            project = replace(
                case,
                calibration_profiles=(
                    GreenhouseCalibrationProfile(name="measured_replay", effective_envelope_u_w_m2_k=u),
                ),
            )
            result = simulate_project_greenhouse_unit(
                project, case_name="weather_case", weather=dataset, controls=controls
            )
            return result.records[-1].state.air_temperature_k

        # Lower U → less envelope loss → warmer air. If the profile were inert the
        # two runs would be identical.
        self.assertGreater(final_air_k(2.0), final_air_k(6.0))

    def test_apply_profile_to_project_scales_ventilation_and_condensation(self):
        # The profile's definition-level fields (vent area/discharge, cover
        # condensation) must reach the calibrated project the unit is built from —
        # vent_area_multiplier is the previously-ignored under-venting factor.
        project = _project()
        base_ratio = project.equipment.ventilation.effective_roof_to_floor_area_ratio(
            floor_area_m2=project.geometry.floor_area_m2
        )
        profile = GreenhouseCalibrationProfile(
            name="measured_replay",
            vent_area_multiplier=2.0,
            vent_discharge_coefficient=0.9,
            dynamic_condensation_enabled=True,
        )
        calibrated = _apply_profile_to_project(project, profile)
        self.assertAlmostEqual(
            calibrated.equipment.ventilation.effective_roof_to_floor_area_ratio(
                floor_area_m2=project.geometry.floor_area_m2
            ),
            base_ratio * 2.0,
        )
        self.assertAlmostEqual(calibrated.equipment.ventilation.discharge_coefficient, 0.9)
        self.assertTrue(calibrated.envelope.cover_condensation_enabled)

    def test_simulate_project_greenhouse_unit_can_use_ivp_solver(self):
        project = replace(_project(), simulations=(SimulationCaseDefinition(name="weather_case", stop_s=120.0, dt_s=60.0),))
        dataset = WeatherDataset(
            records=(
                WeatherRecord(time_s=0.0, timestamp=None, source="measured", temperature_c=5.0, relative_humidity_percent=80.0),
                WeatherRecord(time_s=60.0, timestamp=None, source="measured", temperature_c=5.5, relative_humidity_percent=79.0),
                WeatherRecord(time_s=120.0, timestamp=None, source="measured", temperature_c=6.0, relative_humidity_percent=78.0),
            )
        )

        fixed = simulate_project_greenhouse_unit(project, case_name="weather_case", weather=dataset)
        ivp = simulate_project_greenhouse_unit(project, case_name="weather_case", weather=dataset, solver="ivp")

        self.assertEqual(ivp.times_s, fixed.times_s)
        self.assertEqual(len(ivp.steps()), 2)
        self.assertAlmostEqual(ivp.final_state.air_temperature_k, fixed.final_state.air_temperature_k, delta=0.2)
        self.assertGreater(ivp.steps()[0].fluxes.ventilation_exchange_m3_m2_s, -1.0e-12)
        self.assertEqual(ivp.diagnostics["solver_diagnostics"]["method"], "RK45")
        self.assertGreater(ivp.diagnostics["solver_diagnostics"]["evaluation_count"], 0)

        with self.assertRaises(ValueError):
            simulate_project_greenhouse_unit(project, case_name="weather_case", weather=dataset, solver="bad")

    def test_project_run_writes_results_inside_project_directory(self):
        project = replace(_project(), simulations=(SimulationCaseDefinition(name="weather_case", stop_s=1800.0, dt_s=900.0),))
        dataset = WeatherDataset(
            records=(
                WeatherRecord(time_s=0.0, timestamp=None, source="measured", temperature_c=5.0, relative_humidity_percent=80.0),
                WeatherRecord(time_s=900.0, timestamp=None, source="measured", temperature_c=6.0, relative_humidity_percent=78.0),
                WeatherRecord(time_s=1800.0, timestamp=None, source="measured", temperature_c=7.0, relative_humidity_percent=76.0),
            )
        )

        with tempfile.TemporaryDirectory() as directory:
            store = ProjectStore(directory)
            project_path = store.save(project)
            run = run_project_greenhouse_unit_case(
                project_path,
                case_name="weather_case",
                run_id="unit_test",
                weather=dataset,
            )

            self.assertEqual(run.paths.output_dir, Path(directory) / "bleiswijk_tomato" / "results" / "weather_case" / "unit_test")
            self.assertTrue(run.paths.timeseries_csv.exists())
            self.assertTrue(run.paths.summary_json.exists())
            self.assertIsNotNone(run.paths.resource_statistics_json)
            self.assertIsNotNone(run.paths.resource_statistics_report)
            self.assertTrue(run.paths.resource_statistics_json.exists())
            self.assertTrue(run.paths.resource_statistics_report.exists())
            self.assertIsNone(run.paths.quality_json)
            self.assertIn("crop_transpiration_kg_m2_s", run.paths.timeseries_csv.read_text(encoding="utf-8").splitlines()[0])
            self.assertIn("sensor_co2_mg_m3", run.paths.timeseries_csv.read_text(encoding="utf-8").splitlines()[0])
            self.assertIn("vapour_pressure_clipping_pa", run.paths.timeseries_csv.read_text(encoding="utf-8").splitlines()[0])
            summary = json.loads(run.paths.summary_json.read_text(encoding="utf-8"))
            self.assertEqual(summary["case_name"], "weather_case")
            self.assertEqual(summary["numerical_diagnostics"]["vapour_pressure_clipping_event_count"], 0)
            self.assertIn("resources/resource_statistics.json", run.paths.summary_json.read_text(encoding="utf-8"))
            self.assertEqual(len(run.result.records), 3)
            self.assertEqual(run.paths.figures, ())

    def test_ivp_simulation_result_carries_clip_event_counts(self):
        project = replace(
            _project_with_buffer_nodes(),
            simulations=(SimulationCaseDefinition(name="weather_case", stop_s=120.0, dt_s=60.0),),
        )
        dataset = WeatherDataset(
            records=(
                WeatherRecord(time_s=0.0, timestamp=None, source="measured", temperature_c=5.0, relative_humidity_percent=80.0),
                WeatherRecord(time_s=60.0, timestamp=None, source="measured", temperature_c=5.5, relative_humidity_percent=79.0),
                WeatherRecord(time_s=120.0, timestamp=None, source="measured", temperature_c=6.0, relative_humidity_percent=78.0),
            )
        )

        ivp = simulate_project_greenhouse_unit(project, case_name="weather_case", weather=dataset, solver="ivp")

        clip_counts = ivp.diagnostics["clip_event_counts"]
        for key in ("vapour_pressure", "co2", "local_co2", "moisture_buffer"):
            self.assertIn(key, clip_counts)
            self.assertIsInstance(clip_counts[key], int)
            self.assertGreaterEqual(clip_counts[key], 0)

    def test_project_run_ivp_writes_buffer_columns(self):
        project = replace(
            _project_with_buffer_nodes(),
            simulations=(SimulationCaseDefinition(name="weather_case", stop_s=1800.0, dt_s=900.0),),
        )
        dataset = WeatherDataset(
            records=(
                WeatherRecord(time_s=0.0, timestamp=None, source="measured", temperature_c=5.0, relative_humidity_percent=80.0),
                WeatherRecord(time_s=900.0, timestamp=None, source="measured", temperature_c=6.0, relative_humidity_percent=78.0),
                WeatherRecord(time_s=1800.0, timestamp=None, source="measured", temperature_c=7.0, relative_humidity_percent=76.0),
            )
        )

        with tempfile.TemporaryDirectory() as directory:
            project_path = ProjectStore(directory).save(project)
            run = run_project_greenhouse_unit_case(
                project_path,
                case_name="weather_case",
                run_id="ivp_columns",
                weather=dataset,
                solver="ivp",
            )

            lines = run.paths.timeseries_csv.read_text(encoding="utf-8").splitlines()
            header = lines[0]
            # Additive header: existing substrings preserved.
            self.assertIn("crop_transpiration_kg_m2_s", header)
            self.assertIn("vapour_pressure_clipping_pa", header)
            # New buffer columns present for the IVP solver.
            self.assertIn("thermal_mass_temperature_k", header)
            self.assertIn("moisture_buffer_vapour_pressure_pa", header)

            columns = header.split(",")
            thermal_index = columns.index("thermal_mass_temperature_k")
            moisture_index = columns.index("moisture_buffer_vapour_pressure_pa")
            # Both nodes enabled -> populated (non-blank) on a later row.
            last_row = lines[-1].split(",")
            self.assertNotEqual(last_row[thermal_index], "")
            self.assertNotEqual(last_row[moisture_index], "")
            self.assertGreater(float(last_row[thermal_index]), 0.0)

    def test_project_run_fixed_writes_buffer_columns(self):
        project = replace(
            _project_with_buffer_nodes(),
            simulations=(SimulationCaseDefinition(name="weather_case", stop_s=1800.0, dt_s=900.0),),
        )
        dataset = WeatherDataset(
            records=(
                WeatherRecord(time_s=0.0, timestamp=None, source="measured", temperature_c=5.0, relative_humidity_percent=80.0),
                WeatherRecord(time_s=900.0, timestamp=None, source="measured", temperature_c=6.0, relative_humidity_percent=78.0),
                WeatherRecord(time_s=1800.0, timestamp=None, source="measured", temperature_c=7.0, relative_humidity_percent=76.0),
            )
        )

        with tempfile.TemporaryDirectory() as directory:
            project_path = ProjectStore(directory).save(project)
            run = run_project_greenhouse_unit_case(
                project_path,
                case_name="weather_case",
                run_id="fixed_columns",
                weather=dataset,
            )

            header = run.paths.timeseries_csv.read_text(encoding="utf-8").splitlines()[0]
            # Shared writer -> both solvers carry the columns (D-06, stable schema).
            self.assertIn("thermal_mass_temperature_k", header)
            self.assertIn("moisture_buffer_vapour_pressure_pa", header)

    def test_project_run_initial_state_uses_first_measured_record(self):
        controls = CalibrationControlDataset(
            records=(
                CalibrationClimateRecord(
                    time_s=600.0,
                    timestamp=None,
                    source="greenlight:HPS",
                    indoor_temperature_c=24.5,
                    indoor_relative_humidity_percent=86.0,
                    indoor_co2_ppm=900.0,
                ),
            ),
            source_path="greenlight:HPS",
        )

        state = _project_run_initial_state(
            _project(),
            air_temperature_c=20.0,
            relative_humidity_percent=70.0,
            co2_ppm=400.0,
            measured_controls=controls,
        )

        self.assertAlmostEqual(state.air_temperature_k - 273.15, 24.5)

    def test_project_run_summary_records_ivp_solver(self):
        project = replace(_project(), simulations=(SimulationCaseDefinition(name="weather_case", stop_s=600.0, dt_s=300.0),))
        dataset = WeatherDataset(
            records=(
                WeatherRecord(time_s=0.0, timestamp=None, source="measured", temperature_c=5.0, relative_humidity_percent=80.0),
                WeatherRecord(time_s=300.0, timestamp=None, source="measured", temperature_c=5.5, relative_humidity_percent=79.0),
                WeatherRecord(time_s=600.0, timestamp=None, source="measured", temperature_c=6.0, relative_humidity_percent=78.0),
            )
        )

        with tempfile.TemporaryDirectory() as directory:
            project_path = ProjectStore(directory).save(project)
            run = run_project_greenhouse_unit_case(
                project_path,
                case_name="weather_case",
                run_id="ivp",
                weather=dataset,
                solver="ivp",
            )

            summary = json.loads(run.paths.summary_json.read_text(encoding="utf-8"))
            self.assertEqual(summary["solver"], "ivp")
            self.assertEqual(summary["solver_diagnostics"]["type"], "scipy_solve_ivp")
            self.assertEqual(summary["solver_diagnostics"]["method"], "RK45")
            self.assertGreater(summary["solver_diagnostics"]["evaluation_count"], 0)
            self.assertEqual(len(run.result.records), 3)
            # WIRE-04: all four bare keys present with explicit numeric event counts.
            diagnostics = summary["numerical_diagnostics"]
            for key in (
                "vapour_pressure_clipping_pa",
                "vapour_pressure_supersaturation_clipping_pa",
                "co2_clipping_mg_m3",
                "moisture_buffer_clipping_pa",
            ):
                self.assertIn(key, diagnostics)
                self.assertIsInstance(diagnostics[key], int)
                self.assertGreaterEqual(diagnostics[key], 0)
            # Existing keys preserved (back-compat).
            self.assertEqual(diagnostics["vapour_pressure_clipping_event_count"], 0)
            # D-03: IVP bare counts equal the per-interval accumulator counts.
            clip_counts = run.result.diagnostics["clip_event_counts"]
            self.assertEqual(diagnostics["vapour_pressure_clipping_pa"], clip_counts["vapour_pressure"])
            self.assertEqual(diagnostics["co2_clipping_mg_m3"], clip_counts["co2"])
            self.assertEqual(diagnostics["moisture_buffer_clipping_pa"], clip_counts["moisture_buffer"])

    def test_project_run_summary_emits_four_bare_keys_on_fixed_solver(self):
        project = replace(
            _project_with_buffer_nodes(),
            simulations=(SimulationCaseDefinition(name="weather_case", stop_s=600.0, dt_s=300.0),),
        )
        dataset = WeatherDataset(
            records=(
                WeatherRecord(time_s=0.0, timestamp=None, source="measured", temperature_c=5.0, relative_humidity_percent=80.0),
                WeatherRecord(time_s=300.0, timestamp=None, source="measured", temperature_c=5.5, relative_humidity_percent=79.0),
                WeatherRecord(time_s=600.0, timestamp=None, source="measured", temperature_c=6.0, relative_humidity_percent=78.0),
            )
        )

        with tempfile.TemporaryDirectory() as directory:
            project_path = ProjectStore(directory).save(project)
            run = run_project_greenhouse_unit_case(
                project_path,
                case_name="weather_case",
                run_id="fixed_keys",
                weather=dataset,
            )

            diagnostics = json.loads(run.paths.summary_json.read_text(encoding="utf-8"))["numerical_diagnostics"]
            for key in (
                "vapour_pressure_clipping_pa",
                "vapour_pressure_supersaturation_clipping_pa",
                "co2_clipping_mg_m3",
                "moisture_buffer_clipping_pa",
            ):
                self.assertIn(key, diagnostics)
                self.assertIsInstance(diagnostics[key], int)
                self.assertGreaterEqual(diagnostics[key], 0)
            # Existing keys preserved on the fixed path too.
            self.assertEqual(diagnostics["vapour_pressure_clipping_event_count"], 0)
            self.assertIn("co2_clipping_event_count", diagnostics)

    def test_ivp_diagnostics_carry_supersaturation_clip_count(self):
        # WR-01 / D-05: the IVP per-interval accumulator must surface an explicit
        # supersaturation hard-clip count in clip_event_counts, structurally ~0
        # because the smooth saturation-relaxation sink (DERIV-03) replaces the
        # hard clip on the IVP path. Never the fixed-step Euler re-clip.
        project = replace(
            _project_with_buffer_nodes(),
            simulations=(SimulationCaseDefinition(name="weather_case", stop_s=1800.0, dt_s=900.0),),
        )
        dataset = WeatherDataset(
            records=(
                WeatherRecord(time_s=0.0, timestamp=None, source="measured", temperature_c=5.0, relative_humidity_percent=95.0),
                WeatherRecord(time_s=900.0, timestamp=None, source="measured", temperature_c=6.0, relative_humidity_percent=95.0),
                WeatherRecord(time_s=1800.0, timestamp=None, source="measured", temperature_c=7.0, relative_humidity_percent=95.0),
            )
        )

        ivp = simulate_project_greenhouse_unit(project, case_name="weather_case", weather=dataset, solver="ivp")

        clip_counts = ivp.diagnostics["clip_event_counts"]
        self.assertIn("supersaturation", clip_counts)
        self.assertIsInstance(clip_counts["supersaturation"], int)
        self.assertGreaterEqual(clip_counts["supersaturation"], 0)
        # The IVP path uses the smooth relaxation sink, never the hard clip ->
        # the honest accumulator count is structurally zero.
        self.assertEqual(clip_counts["supersaturation"], 0)

    def test_project_run_ivp_supersaturation_bare_key_from_accumulator_not_euler_reclip(self):
        # WR-01 / D-05: on the IVP path vapour_pressure_supersaturation_clipping_pa
        # must be sourced from the IVP accumulator (clip_event_counts["supersaturation"]),
        # NOT from the diagnostic fixed-step Euler re-clip flux. On a humid window the
        # diagnostic Euler step re-clips supersaturation every interval, so sourcing
        # from fluxes would report a positive count; the honest IVP count is ~0.
        project = replace(
            _project_with_buffer_nodes(),
            simulations=(SimulationCaseDefinition(name="weather_case", stop_s=1800.0, dt_s=900.0),),
        )
        dataset = WeatherDataset(
            records=(
                WeatherRecord(time_s=0.0, timestamp=None, source="measured", temperature_c=5.0, relative_humidity_percent=95.0),
                WeatherRecord(time_s=900.0, timestamp=None, source="measured", temperature_c=6.0, relative_humidity_percent=95.0),
                WeatherRecord(time_s=1800.0, timestamp=None, source="measured", temperature_c=7.0, relative_humidity_percent=95.0),
            )
        )

        with tempfile.TemporaryDirectory() as directory:
            project_path = ProjectStore(directory).save(project)
            run = run_project_greenhouse_unit_case(
                project_path,
                case_name="weather_case",
                run_id="ivp_supersat",
                weather=dataset,
                solver="ivp",
            )

            diagnostics = json.loads(run.paths.summary_json.read_text(encoding="utf-8"))["numerical_diagnostics"]
            clip_counts = run.result.diagnostics["clip_event_counts"]
            bare = diagnostics["vapour_pressure_supersaturation_clipping_pa"]
            self.assertIsInstance(bare, int)
            self.assertGreaterEqual(bare, 0)
            # Honest IVP-accumulator value, NOT the fixed-step Euler re-clip count.
            self.assertEqual(bare, clip_counts["supersaturation"])
            # The fixed-step Euler re-clip count (from the recomputed diagnostic
            # unit.step fluxes) is what the old code wrongly reported here. On this
            # humid window it is positive; the honest IVP bare key must differ.
            euler_reclip_count = diagnostics["vapour_pressure_supersaturation_clipping_event_count"]
            self.assertGreater(euler_reclip_count, 0)
            self.assertNotEqual(bare, euler_reclip_count)

    def test_project_run_ivp_blanks_buffer_columns_when_nodes_disabled(self):
        # WR-02 / D-06: when the thermal-mass and moisture-buffer nodes are DISABLED,
        # both buffer CSV columns must be blank on the IVP path, mirroring the fixed
        # path. The IVP pack/unpack seeds/returns air-value floats even when disabled,
        # so without a solver-agnostic gate the IVP cells would be non-blank garbage.
        project = replace(
            _project(),  # both buffer nodes disabled (CropDefinition defaults)
            simulations=(SimulationCaseDefinition(name="weather_case", stop_s=1800.0, dt_s=900.0),),
        )
        dataset = WeatherDataset(
            records=(
                WeatherRecord(time_s=0.0, timestamp=None, source="measured", temperature_c=5.0, relative_humidity_percent=80.0),
                WeatherRecord(time_s=900.0, timestamp=None, source="measured", temperature_c=6.0, relative_humidity_percent=78.0),
                WeatherRecord(time_s=1800.0, timestamp=None, source="measured", temperature_c=7.0, relative_humidity_percent=76.0),
            )
        )

        with tempfile.TemporaryDirectory() as directory:
            project_path = ProjectStore(directory).save(project)
            ivp_run = run_project_greenhouse_unit_case(
                project_path,
                case_name="weather_case",
                run_id="ivp_disabled",
                weather=dataset,
                solver="ivp",
            )
            fixed_run = run_project_greenhouse_unit_case(
                project_path,
                case_name="weather_case",
                run_id="fixed_disabled",
                weather=dataset,
            )

            def _column_cells(run, name):
                lines = run.paths.timeseries_csv.read_text(encoding="utf-8").splitlines()
                columns = lines[0].split(",")
                index = columns.index(name)
                return [row.split(",")[index] for row in lines[1:]]

            for name in ("thermal_mass_temperature_k", "moisture_buffer_vapour_pressure_pa"):
                ivp_cells = _column_cells(ivp_run, name)
                fixed_cells = _column_cells(fixed_run, name)
                # Fixed path blanks them when disabled; the IVP path must match.
                self.assertTrue(all(cell == "" for cell in fixed_cells), f"fixed {name}: {fixed_cells}")
                self.assertTrue(all(cell == "" for cell in ivp_cells), f"ivp {name}: {ivp_cells}")
                self.assertEqual(ivp_cells, fixed_cells)

    def test_project_run_compares_agc_resources_when_available(self):
        project = replace(
            _project(),
            simulations=(SimulationCaseDefinition(name="agc_case", stop_s=2.0 * 86400.0, dt_s=86400.0, forcing_source="agc:Reference"),),
        )
        dataset = WeatherDataset(
            records=(
                WeatherRecord(time_s=0.0, timestamp=None, source="measured", temperature_c=5.0, relative_humidity_percent=80.0),
                WeatherRecord(time_s=86400.0, timestamp=None, source="measured", temperature_c=6.0, relative_humidity_percent=78.0),
                WeatherRecord(time_s=2.0 * 86400.0, timestamp=None, source="measured", temperature_c=7.0, relative_humidity_percent=76.0),
            )
        )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data_root = root / "data"
            resources_dir = data_root / "agc_2019" / "Reference"
            resources_dir.mkdir(parents=True)
            weather_dir = data_root / "agc_2019" / "Weather"
            weather_dir.mkdir(parents=True)
            (weather_dir / "Weather.csv").write_text(
                "%time,AbsHumOut,Iglob,PARout,Rain,Rhout,Tout,Windsp\n"
                "43815,6.2,0,0,0,80.6,6.9,4.7\n"
                "43816,6.2,10,20,0,79.0,7.1,4.5\n",
                encoding="utf-8",
            )
            (resources_dir / "GreenhouseClimate.csv").write_text(
                "%time,AssimLight,BlackScr,CO2air,EnScr,HumDef,PipeGrow,PipeLow,Rhair,Tair,Tot_PAR,VentLee,Ventwind,co2_dos\n"
                "43815,0,35,472,100,7.2,35,45.2,60.6,20.9,12,1,0,1\n"
                "43816,10,85,501,100,6.9,36,43.6,61.4,20.7,22,1,0,0\n",
                encoding="utf-8",
            )
            (resources_dir / "Resources.csv").write_text(
                "%Time ,Heat_cons,ElecHigh,ElecLow,CO2_cons,Irr,Drain\n"
                "43815,2.0,0.7,0.1,0.02,3.0,0.5\n"
                "43816,3.0,0.8,0.2,0.03,4.0,0.6\n",
                encoding="utf-8",
            )
            project_path = ProjectStore(root).save(project)
            run = run_project_greenhouse_unit_case(
                project_path,
                case_name="agc_case",
                run_id="resources",
                weather=dataset,
                data_root=data_root,
                controls=GreenhouseUnitWeatherControls(
                    heating_power_w_m2=100.0,
                    lighting_power_w_m2=50.0,
                    co2_injection_mg_m2_s=1000.0,
                    irrigation_control=0.5,
                    drain_target_fraction=0.2,
                ),
            )

            resources = json.loads(run.paths.resource_statistics_json.read_text(encoding="utf-8"))
            self.assertGreater(resources["statistics"]["co2_kg_m2"], 0.0)
            self.assertIsNotNone(run.paths.resource_comparison_json)
            self.assertIsNotNone(run.paths.resource_comparison_report)
            self.assertIsNotNone(run.paths.quality_json)
            self.assertIsNotNone(run.paths.quality_report)
            self.assertTrue(run.paths.resource_comparison_json.exists())
            self.assertTrue(run.paths.resource_comparison_report.exists())
            self.assertTrue(run.paths.quality_json.exists())
            self.assertTrue(run.paths.quality_report.exists())
            self.assertIn("Resource Comparison", run.paths.resource_comparison_report.read_text(encoding="utf-8"))
            self.assertIn("Project Simulation Quality", run.paths.quality_report.read_text(encoding="utf-8"))

    @unittest.skipIf(find_spec("matplotlib") is None, "matplotlib extra is not installed")
    def test_project_run_can_write_figures_inside_project_directory(self):
        project = replace(_project(), simulations=(SimulationCaseDefinition(name="weather_case", stop_s=1800.0, dt_s=900.0),))
        dataset = WeatherDataset(
            records=(
                WeatherRecord(time_s=0.0, timestamp=None, source="measured", temperature_c=5.0, relative_humidity_percent=80.0),
                WeatherRecord(time_s=900.0, timestamp=None, source="measured", temperature_c=6.0, relative_humidity_percent=78.0),
                WeatherRecord(time_s=1800.0, timestamp=None, source="measured", temperature_c=7.0, relative_humidity_percent=76.0),
            )
        )

        with tempfile.TemporaryDirectory() as directory:
            project_path = ProjectStore(directory).save(project)
            run = run_project_greenhouse_unit_case(
                project_path,
                case_name="weather_case",
                run_id="figures",
                weather=dataset,
                plots=True,
            )

            self.assertEqual(tuple(path.name for path in run.paths.figures), ("climate.png", "actuation.png", "crop.png"))
            for path in run.paths.figures:
                self.assertEqual(path.parent, run.paths.output_dir)
                self.assertTrue(path.exists())
                self.assertGreater(path.stat().st_size, 0)
            self.assertIn('"figures": [', run.paths.summary_json.read_text(encoding="utf-8"))

    def test_project_workspace_exposes_sdk_run_interface(self):
        project = replace(_project(), simulations=(SimulationCaseDefinition(name="weather_case", stop_s=900.0, dt_s=900.0),))
        dataset = WeatherDataset(
            records=(
                WeatherRecord(time_s=0.0, timestamp=None, source="measured", temperature_c=5.0, relative_humidity_percent=80.0),
                WeatherRecord(time_s=900.0, timestamp=None, source="measured", temperature_c=6.0, relative_humidity_percent=78.0),
            )
        )

        with tempfile.TemporaryDirectory() as directory:
            project_path = ProjectStore(directory).save(project)
            workspace = ProjectWorkspace.from_project_file(project_path, data_root=Path(directory) / "data")
            run = workspace.run_greenhouse_unit_case(
                case_name="weather_case",
                run_id="sdk",
                weather=dataset,
            )

            self.assertEqual(workspace.project.project_id, "bleiswijk_tomato")
            self.assertEqual(workspace.default_case(), "weather_case")
            self.assertEqual(workspace.results_dir, Path(directory) / "bleiswijk_tomato" / "results")
            self.assertEqual(workspace.case_results_dir(case_name="weather_case", run_id="sdk"), run.paths.output_dir)
            self.assertTrue(run.paths.summary_json.exists())

    def test_greenlight_project_calibration_writes_project_local_outputs(self):
        records = tuple(_calibration_record(index) for index in range(5))

        with tempfile.TemporaryDirectory() as directory:
            project_path = ProjectStore(directory).save(_project())
            run = calibrate_greenlight_project(
                project_path,
                installation="HPS",
                run_id="unit",
                strategy="sequential",
                records=records,
            )

            self.assertEqual(run.paths.output_dir, Path(directory) / "bleiswijk_tomato" / "calibration" / "greenlight_replay" / "unit")
            self.assertTrue(run.paths.parameters_json.exists())
            self.assertTrue(run.paths.report_md.exists())
            self.assertTrue(run.paths.validation_csv.exists())
            self.assertEqual(run.result.valid_record_count, 5)

    def test_project_workspace_exposes_greenlight_validation_sdk_interface(self):
        records = tuple(_calibration_record(index) for index in range(5))

        with tempfile.TemporaryDirectory() as directory:
            project_path = ProjectStore(directory).save(_project())
            workspace = ProjectWorkspace.from_project_file(project_path)
            run = workspace.validate_greenlight_open_loop(
                installation="HPS",
                run_id="unit",
                hours=0.25,
                calibration_hours=0.1,
                records=records,
            )

            self.assertEqual(
                run.paths.output_dir,
                Path(directory) / "bleiswijk_tomato" / "results" / "validation" / "greenlight_open_loop" / "unit",
            )
            self.assertTrue(run.paths.timeseries_csv.exists())
            self.assertTrue(run.paths.report_md.exists())
            self.assertIn("air_temperature_c", run.result.metrics)

    def test_project_rejects_invalid_geometry(self):
        project = GreenhouseProject(
            project_id="bad",
            name="Bad",
            site=SiteDefinition(name="site"),
            geometry=GreenhouseGeometryDefinition(floor_area_m2=0.0),
        )

        with self.assertRaises(ValueError):
            project.validate()


if __name__ == "__main__":
    unittest.main()


class AirNodeCapacitanceTest(unittest.TestCase):
    """The three air-node capacitances must describe ONE greenhouse.

    Sensible heat uses ``height_m``; CO2 divides by ``co2_capacity_m``; vapour multiplies by
    ``vapour_capacity_pa_s_kg``. Left at their class defaults these imply 6.2 m, 4.0 m and
    1.35 m respectively, so the humidity state responds ~4.6x faster to a flux than the air
    volume allows. Neither was derived from geometry.
    """

    def test_co2_capacity_depth_matches_the_air_height(self):
        project = _project()
        parameters = project.to_greenhouse_unit_parameters()

        self.assertAlmostEqual(parameters.co2_capacity_m, project.geometry.effective_height_m)

    def test_vapour_capacity_implies_the_air_height(self):
        project = _project()
        parameters = project.to_greenhouse_unit_parameters()

        # dVP/dt = (R_v * T / h) * net_kg_m2_s, so the coefficient IS R_v*T/h.
        implied_height_m = (
            WATER_VAPOUR_GAS_CONSTANT_J_KG_K * VAPOUR_CAPACITY_REFERENCE_TEMPERATURE_K
        ) / parameters.vapour_capacity_pa_s_kg

        self.assertAlmostEqual(implied_height_m, project.geometry.effective_height_m, places=6)


class ExportedVentAreaTest(unittest.TestCase):
    """The exported geometry must be GEOMETRIC, not a calibrated result.

    The GreenLight calibration is fitted against a 0.12 geometric roof-to-floor ratio and its
    `vent_area_multiplier` scales that base. The export baked the PRODUCT into the geometry,
    so applying a profile on top multiplied a second time: the replay path resolved 0.683
    instead of the intended 0.286, and `measured_replay_physical` -- whose entire purpose is a
    physical vent area -- could never express itself.
    """

    GEOMETRIC_ROOF_TO_FLOOR_RATIO = 0.12

    def test_shipped_projects_export_the_geometric_ratio(self):
        from pathlib import Path

        from greenflux.projects.store import load_project

        for project_id in ("greenlight_led_bleiswijk", "greenlight_hps_bleiswijk"):
            with self.subTest(project=project_id):
                project = load_project(Path(f"projects/{project_id}/project.json"))

                self.assertAlmostEqual(
                    project.equipment.ventilation.roof_to_floor_area_ratio,
                    self.GEOMETRIC_ROOF_TO_FLOOR_RATIO,
                )

    def test_applying_a_profile_yields_the_base_times_its_multiplier(self):
        from pathlib import Path

        from greenflux.projects.builder import _apply_profile_to_project, build_greenhouse_unit
        from greenflux.projects.store import load_project

        for project_id in ("greenlight_led_bleiswijk", "greenlight_hps_bleiswijk"):
            project = load_project(Path(f"projects/{project_id}/project.json"))
            for profile in project.calibration_profiles:
                with self.subTest(project=project_id, profile=profile.name):
                    unit = build_greenhouse_unit(_apply_profile_to_project(project, profile))

                    self.assertAlmostEqual(
                        unit.parameters.roof_vent.roof_to_floor_area_ratio,
                        self.GEOMETRIC_ROOF_TO_FLOOR_RATIO * profile.vent_area_multiplier,
                        places=9,
                    )


class WeatherPathCondensationExposureTest(unittest.TestCase):
    """A closed screen must shade the cover from condensation on BOTH input paths.

    `_apply_measured_controls` sets `cover_condensation_exposure_fraction` from the screen
    closure; the weather-only helper set only the vapour sink, so a study or forward run that
    closed a screen still condensed on a fully exposed cover. Not inert: the HPS profile
    enables the dynamic condensation surfaces, which read this fraction.
    """

    def test_screen_closure_shades_the_cover_on_the_weather_path(self):
        project = _project()
        dataset = WeatherDataset(
            records=(
                WeatherRecord(
                    time_s=0.0,
                    timestamp=None,
                    source="measured",
                    temperature_c=2.0,
                    relative_humidity_percent=80.0,
                    wind_speed_m_s=3.0,
                ),
            )
        )
        state = replace(initial_greenhouse_unit_state(project), vapour_pressure_pa=1800.0)
        closure = 0.8
        schedule = greenhouse_unit_weather_input_schedule(
            dataset,
            controls=GreenhouseUnitWeatherControls(screen_closure=closure),
            project=project,
        )

        exposure = schedule(0.0, state).cover_condensation_exposure_fraction

        self.assertAlmostEqual(
            exposure, 1.0 - closure * project.envelope.screen_heat_loss_reduction
        )
        self.assertLess(exposure, 1.0)
