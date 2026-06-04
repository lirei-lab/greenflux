import sys
import types
import unittest
from datetime import datetime

from greenflux.weather import dataframe_to_weather_dataset, load_epw, load_tmy3, load_weather_file


class FakeDataFrame:
    def __init__(self, rows):
        self._rows = rows

    def iterrows(self):
        return iter(self._rows)


class WeatherLoadingTest(unittest.TestCase):
    def test_dataframe_to_weather_dataset_maps_epw_columns(self):
        data = FakeDataFrame(
            (
                (
                    datetime(2020, 1, 1, 0),
                    {
                        "temp_air": 5.0,
                        "relative_humidity": 80.0,
                        "atmospheric_pressure": 101325.0,
                        "ghi": 0.0,
                        "dni": 0.0,
                        "dhi": 0.0,
                        "wind_speed": 3.0,
                        "wind_direction": 180.0,
                    },
                ),
                (
                    datetime(2020, 1, 1, 1),
                    {
                        "temp_air": 6.0,
                        "relative_humidity": 78.0,
                        "atmospheric_pressure": 101300.0,
                        "ghi": 50.0,
                        "dni": 20.0,
                        "dhi": 30.0,
                        "wind_speed": 4.0,
                    },
                ),
            )
        )

        dataset = dataframe_to_weather_dataset(
            data,
            metadata={"city": "Test City", "latitude": 52.0, "longitude": 4.0, "TZ": 1, "altitude": -5},
            source="epw",
            source_format="epw",
            source_path="test.epw",
        )

        self.assertEqual(len(dataset.records), 2)
        self.assertEqual(dataset.records[1].time_s, 3600.0)
        self.assertEqual(dataset.records[1].global_horizontal_w_m2, 50.0)
        self.assertEqual(dataset.record_at(-1.0).temperature_c, 5.0)
        self.assertEqual(dataset.record_at(1800.0).temperature_c, 5.0)
        self.assertEqual(dataset.record_at(3600.0).temperature_c, 6.0)
        self.assertEqual(dataset.record_at(9999.0).temperature_c, 6.0)
        self.assertEqual(dataset.site.city, "Test City")
        self.assertEqual(dataset.site.utc_offset_h, 1.0)
        inputs = dataset.records[1].to_greenhouse_unit_inputs(roof_opening=0.2)
        self.assertAlmostEqual(inputs.outside_temperature_k, 279.15)
        self.assertEqual(inputs.global_radiation_w_m2, 50.0)

    def test_dataframe_to_weather_dataset_maps_tmy3_aliases(self):
        data = FakeDataFrame(
            (
                (
                    datetime(2020, 6, 1, 12),
                    {
                        "DryBulb": 25.0,
                        "RHum": 60.0,
                        "Pressure": 100000.0,
                        "GHI": 800.0,
                        "DNI": 600.0,
                        "DHI": 120.0,
                        "Wspd": 2.5,
                        "Wdir": 90.0,
                    },
                ),
            )
        )

        dataset = dataframe_to_weather_dataset(data, metadata={"Name": "TMY Site"}, source="tmy3", source_format="tmy3")

        record = dataset.records[0]
        self.assertEqual(record.temperature_c, 25.0)
        self.assertEqual(record.relative_humidity_percent, 60.0)
        self.assertEqual(record.global_horizontal_w_m2, 800.0)
        self.assertEqual(dataset.site.name, "TMY Site")

    def test_pvlib_loaders_call_iotools(self):
        data = FakeDataFrame(((datetime(2020, 1, 1, 0), {"temp_air": 1.0, "relative_humidity": 70.0, "ghi": 5.0}),))
        calls = []

        def read_epw(path, coerce_year=None):
            calls.append(("epw", path, coerce_year))
            return data, {"city": "EPW"}

        def read_tmy3(path, coerce_year=None, recolumn=True):
            calls.append(("tmy3", path, coerce_year, recolumn))
            return data, {"Name": "TMY"}

        old_pvlib = sys.modules.get("pvlib")
        module = types.ModuleType("pvlib")
        module.iotools = types.SimpleNamespace(read_epw=read_epw, read_tmy3=read_tmy3)
        sys.modules["pvlib"] = module
        try:
            epw = load_epw("site.epw", coerce_year=2020)
            tmy = load_tmy3("site.csv", coerce_year=2021, recolumn=False)
            auto = load_weather_file("site.epw")
        finally:
            if old_pvlib is None:
                sys.modules.pop("pvlib", None)
            else:
                sys.modules["pvlib"] = old_pvlib

        self.assertEqual(epw.site.city, "EPW")
        self.assertEqual(tmy.site.name, "TMY")
        self.assertEqual(auto.site.city, "EPW")
        self.assertEqual(calls[0], ("epw", "site.epw", 2020))
        self.assertEqual(calls[1], ("tmy3", "site.csv", 2021, False))

    def test_greenhouse_inputs_require_temperature_and_humidity(self):
        dataset = dataframe_to_weather_dataset(
            FakeDataFrame(((datetime(2020, 1, 1, 0), {"ghi": 5.0}),)),
            metadata={},
            source="epw",
            source_format="epw",
        )

        with self.assertRaises(ValueError):
            dataset.greenhouse_inputs()


if __name__ == "__main__":
    unittest.main()
