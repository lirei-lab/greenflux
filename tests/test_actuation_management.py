import unittest

from greenflux.actuation import ActuationLimits, GreenhouseActuation, GreenhouseAction
from greenflux.management import DayNightManagementPolicy, StaticManagementPolicy, TimeWindow
from greenflux.problems import GreenhouseProblem
from greenflux.projects import CropDefinition, GreenhouseGeometryDefinition, GreenhouseProject, SimulationCaseDefinition, SiteDefinition
from greenflux.weather import WeatherDataset, WeatherRecord


def _project() -> GreenhouseProject:
    return GreenhouseProject(
        project_id="actuation_demo",
        name="Actuation demo",
        site=SiteDefinition(name="Synthetic site"),
        geometry=GreenhouseGeometryDefinition(floor_area_m2=100.0, gutter_height_m=4.0),
        crop=CropDefinition(crop_type="tomato"),
        simulations=(SimulationCaseDefinition(name="short", stop_s=1800.0, dt_s=900.0),),
    )


def _weather() -> WeatherDataset:
    return WeatherDataset(
        records=(
            WeatherRecord(time_s=0.0, timestamp=None, source="synthetic", temperature_c=8.0, relative_humidity_percent=80.0),
            WeatherRecord(time_s=900.0, timestamp=None, source="synthetic", temperature_c=9.0, relative_humidity_percent=78.0),
            WeatherRecord(time_s=1800.0, timestamp=None, source="synthetic", temperature_c=10.0, relative_humidity_percent=75.0),
        )
    )


class ActuationManagementTest(unittest.TestCase):
    def test_greenhouse_action_is_compatibility_alias(self):
        self.assertIs(GreenhouseAction, GreenhouseActuation)

    def test_actuation_validates_and_converts_to_greenhouse_unit_inputs(self):
        action = GreenhouseActuation(
            roof_opening=0.25,
            screen_closure=0.5,
            heating_power_w_m2=40.0,
            lighting_power_w_m2=80.0,
            co2_injection_mg_m2_s=12.0,
            vapour_source_kg_m2_s=1.0e-5,
            vapour_sink_kg_m2_s=2.0e-6,
            irrigation_kg_m2_s=3.0e-5,
        )

        inputs = action.to_greenhouse_unit_inputs(_weather().records[0], outside_co2_mg_m3=710.0)

        self.assertAlmostEqual(inputs.roof_opening, 0.25)
        self.assertAlmostEqual(inputs.screen_closure, 0.5)
        self.assertAlmostEqual(inputs.heating_power_w_m2, 40.0)
        self.assertAlmostEqual(inputs.lighting_power_w_m2, 80.0)
        self.assertAlmostEqual(inputs.co2_injection_mg_m2_s, 12.0)
        self.assertAlmostEqual(inputs.vapour_source_kg_m2_s, 1.0e-5)
        self.assertAlmostEqual(inputs.vapour_sink_kg_m2_s, 2.0e-6)
        self.assertAlmostEqual(inputs.outside_co2_mg_m3, 710.0)

    def test_actuation_clips_to_limits(self):
        action = GreenhouseActuation(
            roof_opening=0.7,
            screen_closure=0.4,
            heating_power_w_m2=120.0,
            lighting_power_w_m2=90.0,
            co2_injection_mg_m2_s=50.0,
        )
        limits = ActuationLimits(
            max_heating_power_w_m2=60.0,
            max_lighting_power_w_m2=80.0,
            max_co2_injection_mg_m2_s=20.0,
        )

        clipped = action.clipped(limits)

        self.assertAlmostEqual(clipped.roof_opening, 0.7)
        self.assertAlmostEqual(clipped.heating_power_w_m2, 60.0)
        self.assertAlmostEqual(clipped.lighting_power_w_m2, 80.0)
        self.assertAlmostEqual(clipped.co2_injection_mg_m2_s, 20.0)

    def test_actuation_rejects_invalid_normalized_values(self):
        with self.assertRaises(ValueError):
            GreenhouseActuation(screen_closure=1.2).validate()

    def test_static_management_policy_returns_command(self):
        policy = StaticManagementPolicy(command=GreenhouseActuation(heating_power_w_m2=30.0))

        action = policy.action(time_s=0.0, state=None)

        self.assertAlmostEqual(action.heating_power_w_m2, 30.0)

    def test_day_night_policy_switches_by_window(self):
        policy = DayNightManagementPolicy(
            day_window=TimeWindow(start_hour=6.0, end_hour=18.0),
            day_command=GreenhouseActuation(screen_closure=0.0, lighting_power_w_m2=40.0),
            night_command=GreenhouseActuation(screen_closure=1.0, heating_power_w_m2=20.0),
        )

        day = policy.action(time_s=12.0 * 3600.0, state=None)
        night = policy.action(time_s=22.0 * 3600.0, state=None)

        self.assertAlmostEqual(day.lighting_power_w_m2, 40.0)
        self.assertAlmostEqual(day.screen_closure, 0.0)
        self.assertAlmostEqual(night.heating_power_w_m2, 20.0)
        self.assertAlmostEqual(night.screen_closure, 1.0)

    def test_management_policy_can_drive_problem_action_schedule(self):
        policy = DayNightManagementPolicy(
            day_window=TimeWindow(start_hour=0.0, end_hour=24.0),
            day_command=GreenhouseActuation(heating_power_w_m2=25.0),
            night_command=GreenhouseActuation(),
        )
        problem = GreenhouseProblem(problem_id="managed", project=_project(), case_name="short")

        result = problem.environment(weather=_weather()).run(action_schedule=lambda time_s, state: policy.action(time_s=time_s, state=state))

        self.assertGreater(result.energy_metric("heating_w_m2"), 0.0)
        self.assertAlmostEqual(result.simulation.records[1].inputs.heating_power_w_m2, 25.0)


if __name__ == "__main__":
    unittest.main()
