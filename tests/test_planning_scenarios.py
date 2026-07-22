import unittest

import numpy as np

from greenflux.analysis.scenarios import (
    PeriodWeather,
    PlanningScenario,
    aggregate_weather_to_periods,
    estimate_weather_variability,
    sample_scenarios,
)
from greenflux.weather.schema import WeatherDataset, WeatherRecord


def _day_dataset(n_days: int, temp_c: float, ghi_w_m2: float) -> WeatherDataset:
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


def _days(n, temps, solars):
    return tuple(
        PeriodWeather(mean_outdoor_temperature_c=temps[i], solar_light_sum_mol_m2_day=solars[i], days=1.0)
        for i in range(n)
    )


class AggregateWeatherTest(unittest.TestCase):
    def test_daily_bucketing_and_mean(self):
        ds = _day_dataset(n_days=5, temp_c=12.0, ghi_w_m2=300.0)
        periods = aggregate_weather_to_periods(ds, period_days=1.0)
        self.assertEqual(len(periods), 5)
        self.assertAlmostEqual(periods[0].mean_outdoor_temperature_c, 12.0, places=3)
        self.assertGreater(periods[0].solar_light_sum_mol_m2_day, 0.0)


class EstimateVariabilityTest(unittest.TestCase):
    def test_zero_on_constant(self):
        days = _days(10, [12.0] * 10, [20.0] * 10)
        t_sigma, s_rel = estimate_weather_variability(days)
        self.assertAlmostEqual(t_sigma, 0.0, places=6)
        self.assertAlmostEqual(s_rel, 0.0, places=6)

    def test_positive_on_varying(self):
        rng = np.random.default_rng(0)
        temps = list(12.0 + rng.normal(0, 2.0, size=30))
        solars = list(np.clip(20.0 + rng.normal(0, 4.0, size=30), 1.0, None))
        days = _days(30, temps, solars)
        t_sigma, s_rel = estimate_weather_variability(days)
        self.assertGreater(t_sigma, 0.0)
        self.assertGreater(s_rel, 0.0)


class SampleScenariosTest(unittest.TestCase):
    def _base(self, n=20):
        return _days(n, [10.0] * n, [15.0] * n)

    def _kw(self, **over):
        base = dict(
            n_scenarios=8, seed=1, temperature_season_sigma_c=2.0, temperature_ar1_rho=0.7,
            temperature_daily_sigma_c=1.0, solar_relative_sigma=0.15, solar_season_sigma=0.2,
            gas_price_mean=0.06, gas_price_sigma_log=0.3,
        )
        base.update(over)
        return base

    def test_count_and_uniform_weights(self):
        s = sample_scenarios(self._base(), **self._kw(n_scenarios=8))
        self.assertEqual(len(s), 8)
        self.assertIsInstance(s[0], PlanningScenario)
        self.assertAlmostEqual(sum(x.probability for x in s), 1.0)
        for x in s:
            self.assertAlmostEqual(x.probability, 1.0 / 8)

    def test_reproducible_with_seed(self):
        a = sample_scenarios(self._base(), **self._kw(seed=42))
        b = sample_scenarios(self._base(), **self._kw(seed=42))
        self.assertEqual(a[0].period_outdoor_temperature_c, b[0].period_outdoor_temperature_c)
        self.assertEqual(a[0].gas_price_per_kwh, b[0].gas_price_per_kwh)

    def test_unbiased_mean_temperature(self):
        # over many scenarios, the ensemble-mean day-0 temperature ~ the base (10.0)
        s = sample_scenarios(self._base(), **self._kw(n_scenarios=400, seed=3))
        day0 = np.mean([x.period_outdoor_temperature_c[0] for x in s])
        self.assertAlmostEqual(day0, 10.0, delta=0.6)

    def test_larger_season_sigma_widens_spread(self):
        narrow = sample_scenarios(self._base(), **self._kw(n_scenarios=200, temperature_season_sigma_c=0.5, seed=5))
        wide = sample_scenarios(self._base(), **self._kw(n_scenarios=200, temperature_season_sigma_c=4.0, seed=5))
        spread_narrow = np.std([np.mean(x.period_outdoor_temperature_c) for x in narrow])
        spread_wide = np.std([np.mean(x.period_outdoor_temperature_c) for x in wide])
        self.assertGreater(spread_wide, spread_narrow)

    def test_gas_price_positive(self):
        s = sample_scenarios(self._base(), **self._kw(n_scenarios=50))
        self.assertTrue(all(x.gas_price_per_kwh > 0 for x in s))

    def test_solar_season_sigma_widens_cumulative_spread(self):
        # a seasonal solar scale (correlated across the horizon) creates scenario-level
        # cloudy/sunny spread in CUMULATIVE production that per-day noise averages away
        narrow = sample_scenarios(self._base(30), **self._kw(n_scenarios=200, solar_season_sigma=0.02, seed=5))
        wide = sample_scenarios(self._base(30), **self._kw(n_scenarios=200, solar_season_sigma=0.4, seed=5))
        spread_narrow = np.std([np.sum(x.period_solar_light_sum_mol_m2_day) for x in narrow])
        spread_wide = np.std([np.sum(x.period_solar_light_sum_mol_m2_day) for x in wide])
        self.assertGreater(spread_wide, spread_narrow)


if __name__ == "__main__":
    unittest.main()
