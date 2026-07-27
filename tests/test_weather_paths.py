import unittest

from greenflux.analysis.scenarios import PlanningScenario, aggregate_weather_to_periods
from greenflux.analysis.weather_paths import perturb_weather_to_path
from greenflux.weather.schema import WeatherDataset, WeatherRecord


def _dataset(n_days, temp_c=10.0, ghi=200.0):
    records = []
    for hour in range(n_days * 24):
        records.append(
            WeatherRecord(
                time_s=float(hour * 3600),
                timestamp=None,
                source="test",
                temperature_c=temp_c,
                relative_humidity_percent=70.0,
                global_horizontal_w_m2=ghi if 6 <= (hour % 24) < 18 else 0.0,
            )
        )
    return WeatherDataset(records=tuple(records))


class PerturbWeatherTest(unittest.TestCase):
    def test_applies_temperature_offset_and_solar_scale(self):
        weather = _dataset(3)
        base = aggregate_weather_to_periods(weather, period_days=1.0)
        target_temps = (12.0, 8.0, 10.0)  # +2, -2, 0
        target_solar = tuple(
            b.solar_light_sum_mol_m2_day * s for b, s in zip(base, (2.0, 0.5, 1.0))
        )
        path = PlanningScenario(target_temps, target_solar, 0.05, 1.0)
        out = perturb_weather_to_path(weather, base_days=base, path=path, horizon_days=3)

        self.assertEqual(len(out.records), len(weather.records))
        self.assertEqual([r.time_s for r in out.records], [r.time_s for r in weather.records])
        new_days = aggregate_weather_to_periods(out, period_days=1.0)
        for day, (want_t, want_s) in enumerate(zip(target_temps, target_solar)):
            self.assertAlmostEqual(new_days[day].mean_outdoor_temperature_c, want_t, places=6)
            self.assertAlmostEqual(new_days[day].solar_light_sum_mol_m2_day, want_s, places=6)

    def test_zero_solar_base_day_is_passed_through(self):
        weather = _dataset(1, ghi=0.0)
        base = aggregate_weather_to_periods(weather, period_days=1.0)
        path = PlanningScenario((10.0,), (5.0,), 0.05, 1.0)
        out = perturb_weather_to_path(weather, base_days=base, path=path, horizon_days=1)
        for record in out.records:
            self.assertEqual(record.global_horizontal_w_m2, 0.0)  # no NaN, no divide-by-zero

    def test_records_beyond_horizon_are_untouched(self):
        weather = _dataset(3)
        base = aggregate_weather_to_periods(weather, period_days=1.0)
        path = PlanningScenario((20.0,), (99.0,), 0.05, 1.0)
        out = perturb_weather_to_path(weather, base_days=base, path=path, horizon_days=1)
        for original, perturbed in zip(weather.records[24:], out.records[24:]):
            self.assertEqual(original.temperature_c, perturbed.temperature_c)


if __name__ == "__main__":
    unittest.main()
