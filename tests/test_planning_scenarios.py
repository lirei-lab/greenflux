import unittest

from greenflux.analysis.scenarios import (
    PlanningScenario,
    aggregate_weather_to_periods,
    build_scenarios,
)
from greenflux.weather.schema import WeatherDataset, WeatherRecord


def _week_dataset(n_days: int, temp_c: float, ghi_w_m2: float) -> WeatherDataset:
    # hourly records over n_days
    records = []
    for h in range(n_days * 24):
        records.append(
            WeatherRecord(
                time_s=float(h * 3600),
                timestamp=None,
                source="test",
                temperature_c=temp_c,
                relative_humidity_percent=70.0,
                global_horizontal_w_m2=ghi_w_m2 if 6 <= (h % 24) < 18 else 0.0,
            )
        )
    return WeatherDataset(records=tuple(records))


class AggregateWeatherTest(unittest.TestCase):
    def test_period_count_and_mean_temperature(self):
        ds = _week_dataset(n_days=14, temp_c=12.0, ghi_w_m2=300.0)
        periods = aggregate_weather_to_periods(ds, period_days=7.0)
        self.assertEqual(len(periods), 2)
        self.assertAlmostEqual(periods[0].mean_outdoor_temperature_c, 12.0, places=3)

    def test_light_sum_positive(self):
        ds = _week_dataset(n_days=7, temp_c=12.0, ghi_w_m2=300.0)
        periods = aggregate_weather_to_periods(ds, period_days=7.0)
        # 12 daylight hours * 300 W/m2 -> a positive daily light integral
        self.assertGreater(periods[0].solar_light_sum_mol_m2_day, 0.0)


class BuildScenariosTest(unittest.TestCase):
    def test_scenario_grid_size_and_probabilities(self):
        ds = _week_dataset(n_days=14, temp_c=12.0, ghi_w_m2=300.0)
        base = aggregate_weather_to_periods(ds, period_days=7.0)
        scenarios = build_scenarios(
            base,
            temperature_offsets_c=(-3.0, 0.0, 3.0),
            solar_scales=(1.0,),
            gas_prices_per_kwh=(0.04, 0.08),
            seed=7,
        )
        # 3 temp * 1 solar * 2 price = 6 scenarios
        self.assertEqual(len(scenarios), 6)
        self.assertAlmostEqual(sum(s.probability for s in scenarios), 1.0)
        self.assertIsInstance(scenarios[0], PlanningScenario)

    def test_cold_scenario_lowers_period_temperature(self):
        ds = _week_dataset(n_days=7, temp_c=12.0, ghi_w_m2=300.0)
        base = aggregate_weather_to_periods(ds, period_days=7.0)
        scenarios = build_scenarios(
            base,
            temperature_offsets_c=(-3.0,),
            solar_scales=(1.0,),
            gas_prices_per_kwh=(0.05,),
            seed=1,
        )
        self.assertAlmostEqual(scenarios[0].period_outdoor_temperature_c[0], 9.0, places=3)


if __name__ == "__main__":
    unittest.main()
