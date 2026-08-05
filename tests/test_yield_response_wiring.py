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
        from greenflux.studies.params import PlanningStudyParams
        import json
        p = PlanningStudyParams.from_mapping(
            json.load(open("studies/offtake_two_layer_agc/study.json"))["params"])
        self.assertEqual(p.yield_response_lamp_levels, ())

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
