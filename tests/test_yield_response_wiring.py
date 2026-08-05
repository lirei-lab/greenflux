"""Wiring tests: banked light, response measurement gate, and the disabled default."""
import unittest
from greenflux.analysis.receding_horizon import WeekSetpoints
from greenflux.analysis.scenarios import PeriodWeather
from greenflux.studies.planning_common import _banked_light_mol


class BankedLightTest(unittest.TestCase):
    """The planner reconstructs delivered light from its OWN commitments plus the season."""

    def _days(self, n=21, solar=10.0):
        return [PeriodWeather(mean_outdoor_temperature_c=8.0,
                              solar_light_sum_mol_m2_day=solar, days=1.0) for _ in range(n)]

    def test_nothing_committed_means_no_light_banked(self):
        self.assertAlmostEqual(
            _banked_light_mol(self._days(), [], regime_length_days=7,
                              light_w_to_mol_m2_day=0.2), 0.0)

    def test_solar_accrues_over_the_executed_days_only(self):
        got = _banked_light_mol(self._days(), [WeekSetpoints(18.0, 0.0, 0.0)],
                                regime_length_days=7, light_w_to_mol_m2_day=0.2)
        self.assertAlmostEqual(got, 70.0)          # 7 days x 10 mol, no lamps

    def test_lamps_add_on_top_of_solar(self):
        got = _banked_light_mol(self._days(), [WeekSetpoints(18.0, 100.0, 0.0)],
                                regime_length_days=7, light_w_to_mol_m2_day=0.2)
        self.assertAlmostEqual(got, 70.0 + 0.2 * 100.0 * 7)

    def test_it_accumulates_across_regimes(self):
        two = [WeekSetpoints(18.0, 50.0, 0.0), WeekSetpoints(18.0, 100.0, 0.0)]
        got = _banked_light_mol(self._days(), two, regime_length_days=7,
                                light_w_to_mol_m2_day=0.2)
        self.assertAlmostEqual(got, 140.0 + 0.2 * 7 * (50.0 + 100.0))

    def test_a_daily_regime_is_handled(self):
        got = _banked_light_mol(self._days(), [WeekSetpoints(18.0, 100.0, 0.0)] * 3,
                                regime_length_days=1, light_w_to_mol_m2_day=0.2)
        self.assertAlmostEqual(got, 30.0 + 0.2 * 100.0 * 3)


class ResponseGateTest(unittest.TestCase):
    def test_no_lamp_levels_means_the_legacy_linear_path(self):
        """The DEFAULT is the linear path. Asserted on the schema, not on a live study config,
        which is free to enable the flag without breaking this."""

        from greenflux.studies.params import PlanningStudyParams
        import json
        base = json.load(open("studies/offtake_two_layer_agc/study.json"))["params"]
        base.pop("yield_response_lamp_levels", None)
        self.assertEqual(
            PlanningStudyParams.from_mapping(base).yield_response_lamp_levels, ())

    def test_one_lamp_level_is_refused(self):
        from greenflux.studies.planning_common import _measure_yield_response
        from greenflux.studies.params import PlanningStudyParams
        import json
        base = json.load(open("studies/offtake_two_layer_agc/study.json"))["params"]
        p = PlanningStudyParams.from_mapping({**base, "yield_response_lamp_levels": [60.0]})
        with self.assertRaises(ValueError):
            _measure_yield_response(None, None, [], p, 0.0)


if __name__ == "__main__":
    unittest.main()


class ParallelMeasurementTest(unittest.TestCase):
    """Measuring in parallel must give bit-identical curves to measuring in-process.

    The parallel path rebuilds the project, weather and unit inside each child; if any of that
    diverges from the parent's the response is silently wrong, and a wrong response is worse than
    a slow one.
    """

    def _params(self):
        import json
        base = json.load(open("studies/offtake_two_layer_agc/study.json"))["params"]
        # short horizon and two levels: enough to exercise both paths cheaply
        return {**base, "horizon_days": 12, "calibration_window_days": 6.0,
                "cdd_required": 40.0, "yield_response_lamp_levels": [0.0, 120.0],
                "offtake": {**base["offtake"], "first_delivery_day": 6,
                            "interval_days": 3, "n_deliveries": 2, "quantity_kg_m2": 0.01}}

    def test_parallel_and_sequential_agree(self):
        from greenflux.analysis.scenarios import aggregate_weather_to_periods
        from greenflux.studies.params import PlanningStudyParams
        from greenflux.studies.planning_common import (
            _build_study_unit, _measure_yield_response, _resolve_project, _resolve_weather)

        params = self._params()
        p = PlanningStudyParams.from_mapping(params)
        project = _resolve_project("greenlight_led_bleiswijk", projects_root="projects")
        weather = _resolve_weather(project, data_root="data/raw",
                                   forcing_source=p.forcing_source)
        days = aggregate_weather_to_periods(weather, period_days=1.0)[: p.horizon_days]
        unit = _build_study_unit(project)
        t0 = weather.records[0].time_s

        sequential = _measure_yield_response(unit, weather, days, p, t0, project=project)
        parallel = _measure_yield_response(
            unit, weather, days, p, t0, project=project,
            project_id="greenlight_led_bleiswijk", projects_root="projects",
            data_root="data/raw", params_mapping=params)

        self.assertEqual(len(sequential.curves), len(parallel.curves))
        for a, b in zip(sequential.curves, parallel.curves):
            self.assertEqual(a.day, b.day)
            for x, y in zip(a.cumulative_yield_kg_m2, b.cumulative_yield_kg_m2):
                self.assertAlmostEqual(x, y, places=12)
            for x, y in zip(a.cumulative_light_mol, b.cumulative_light_mol):
                self.assertAlmostEqual(x, y, places=9)
