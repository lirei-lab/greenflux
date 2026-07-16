import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from greenflux.benchmarks import BenchmarkThreshold, GreenhouseBenchmark, GreenhouseBenchmarkCase
from greenflux.experiments import GreenhouseExperiment
from greenflux.actuation import GreenhouseActuation
from greenflux.problems import GreenhouseObjective, GreenhouseProblem
from greenflux.projects.schema import (
    CropDefinition,
    EquipmentDefinition,
    GreenhouseGeometryDefinition,
    GreenhouseProject,
    LightingDefinition,
    SimulationCaseDefinition,
    SiteDefinition,
)
from greenflux.weather import WeatherDataset, WeatherRecord


def _project() -> GreenhouseProject:
    return GreenhouseProject(
        project_id="problem_demo",
        name="Problem demo",
        site=SiteDefinition(name="Synthetic site"),
        geometry=GreenhouseGeometryDefinition(floor_area_m2=100.0, gutter_height_m=4.0),
        equipment=EquipmentDefinition(lighting=LightingDefinition(fixture_type="led", installed_power_w_m2=80.0)),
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


class ProblemExperimentTest(unittest.TestCase):
    def test_greenhouse_problem_runs_as_environment(self):
        problem = GreenhouseProblem(
            problem_id="climate_short",
            project=_project(),
            case_name="short",
            objective=GreenhouseObjective(target_temperature_c=20.0, target_relative_humidity_percent=70.0),
            default_action=GreenhouseActuation(heating_power_w_m2=60.0, roof_opening=0.1),
        )

        result = problem.environment(weather=_weather()).run()

        self.assertEqual(len(result.simulation.records), 3)
        self.assertEqual(len(result.observations), 3)
        self.assertIsNotNone(result.objective)
        self.assertGreaterEqual(result.objective.score, 0.0)
        self.assertGreater(result.final_observation.air_temperature_c, -20.0)
        self.assertGreater(result.energy_metric("heating_w_m2"), 0.0)

    def test_problem_action_schedule_can_override_default_action(self):
        problem = GreenhouseProblem(
            problem_id="scheduled",
            project=_project(),
            case_name="short",
            default_action=GreenhouseActuation(heating_power_w_m2=0.0),
        )

        result = problem.environment(weather=_weather()).run(
            action_schedule=lambda _time_s, _state: GreenhouseActuation(heating_power_w_m2=25.0)
        )

        self.assertGreater(result.energy_metric("heating_w_m2"), 0.0)
        self.assertAlmostEqual(result.simulation.records[1].inputs.heating_power_w_m2, 25.0)

    def test_problem_validates_actions(self):
        problem = GreenhouseProblem(
            problem_id="bad_action",
            project=_project(),
            case_name="short",
            default_action=GreenhouseActuation(roof_opening=1.5),
        )

        with self.assertRaises(ValueError):
            problem.validate()

    def test_experiment_writes_reproducible_summary(self):
        problem = GreenhouseProblem(problem_id="experiment_problem", project=_project(), case_name="short")
        experiment = GreenhouseExperiment(experiment_id="short_replay", problem=problem, tags=("synthetic",))

        result = experiment.run(weather=_weather())

        summary = result.summary()
        self.assertEqual(summary["experiment_id"], "short_replay")
        self.assertEqual(summary["problem_id"], "experiment_problem")
        self.assertEqual(summary["record_count"], 3)
        self.assertIn("final_observation", summary)
        # shared run-record provenance (same envelope as studies)
        self.assertEqual(summary["provenance"]["kind"], "experiment")
        self.assertEqual(summary["provenance"]["run_id"], "short_replay")
        self.assertEqual(summary["provenance"]["project_id"], summary["project_id"])
        with tempfile.TemporaryDirectory() as directory:
            path = result.write_summary(Path(directory) / "summary.json")
            self.assertTrue(path.exists())
            self.assertIn("short_replay", path.read_text(encoding="utf-8"))

    def test_benchmark_runs_cases_and_reports_threshold_violations(self):
        problem = GreenhouseProblem(problem_id="benchmark_problem", project=_project(), case_name="short")
        experiment = GreenhouseExperiment(experiment_id="benchmark_experiment", problem=problem)
        benchmark = GreenhouseBenchmark(
            benchmark_id="synthetic_benchmark",
            cases=(
                GreenhouseBenchmarkCase(
                    name="short_case",
                    experiment=experiment,
                    thresholds=(BenchmarkThreshold(metric="objective_score", maximum=1000.0),),
                ),
            ),
        )

        result = benchmark.run(weather_by_case={"short_case": _weather()})

        self.assertTrue(result.passed)
        self.assertEqual(result.summary()["benchmark_id"], "synthetic_benchmark")

    def test_benchmark_fails_when_threshold_is_exceeded(self):
        problem = GreenhouseProblem(
            problem_id="failing_benchmark_problem",
            project=replace(_project(), simulations=(SimulationCaseDefinition(name="short", stop_s=900.0, dt_s=900.0),)),
            case_name="short",
        )
        experiment = GreenhouseExperiment(experiment_id="failing_benchmark_experiment", problem=problem)
        benchmark = GreenhouseBenchmark(
            benchmark_id="strict_benchmark",
            cases=(
                GreenhouseBenchmarkCase(
                    name="strict_case",
                    experiment=experiment,
                    thresholds=(BenchmarkThreshold(metric="final_air_temperature_c", maximum=-100.0),),
                ),
            ),
        )

        result = benchmark.run(weather_by_case={"strict_case": _weather()})

        self.assertFalse(result.passed)
        self.assertIn("final_air_temperature_c", result.case_results[0].violations[0])


if __name__ == "__main__":
    unittest.main()
