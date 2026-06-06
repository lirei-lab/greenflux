import tempfile
import unittest
from pathlib import Path

from greenflux.io.calibration_data import (
    load_agc_climate_records,
    load_agc_crop_observation_records,
    load_agc_production_records,
    load_agc_resource_records,
    load_agc_tom_quality_records,
    load_greenlight_raw_records,
    summarize_csv,
)


class CalibrationDataLoaderTest(unittest.TestCase):
    def test_agc_loader_joins_weather_and_greenhouse_climate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "Weather").mkdir()
            (root / "Reference").mkdir()
            (root / "Weather" / "Weather.csv").write_text(
                "%time,AbsHumOut,Iglob,PARout,Rain,Rhout,Tout,Windsp\n"
                "43815,6.2,0,0,0,80.6,6.9,4.7\n"
                "43815.00347,6.2,10,20,0,79.0,7.1,4.5\n",
                encoding="utf-8",
            )
            (root / "Reference" / "GreenhouseClimate.csv").write_text(
                "%time,AssimLight,BlackScr,CO2air,EnScr,HumDef,PipeGrow,PipeLow,Rhair,Tair,Tot_PAR,VentLee,Ventwind,co2_dos\n"
                "43815,0,35,472,100,7.2,0,45.2,60.6,20.9,12,1,0,0.0003\n"
                "43815.00347,10,85,501,100,6.9,0,43.6,61.4,20.7,22,1,0,0.0004\n",
                encoding="utf-8",
            )

            records = load_agc_climate_records(root, team="Reference")

        self.assertEqual(len(records), 2)
        self.assertEqual(records[0].source, "agc_2019:Reference")
        self.assertAlmostEqual(records[1].time_s, 299.808, places=3)
        self.assertEqual(records[0].outside_temperature_c, 6.9)
        self.assertEqual(records[0].indoor_temperature_c, 20.9)
        self.assertEqual(records[1].indoor_par_umol_m2_s, 22.0)
        self.assertEqual(records[1].lighting_percent, 10.0)

    def test_agc_production_loader_maps_fresh_yield(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "Reference").mkdir()
            (root / "Reference" / "Production.csv").write_text(
                "%time,ProdA,ProdB,avg_nr_harvested_trusses,Truss development time ,Nr_fruits_ClassA,Weight_fruits_ClassA,Nr_fruits_ClassB,Weight_fruits_ClassB\n"
                "43880,0.32,0.0022,1,45,82,655,0,0\n"
                "43885,0.72,0.0000,0.6,47,199,1468,0,0\n",
                encoding="utf-8",
            )

            records = load_agc_production_records(root, team="Reference")

        self.assertEqual(len(records), 2)
        self.assertEqual(records[0].source, "agc_2019:Reference")
        self.assertAlmostEqual(records[0].fresh_yield_kg_m2, 0.3222)
        self.assertEqual(records[1].time_s, 5.0 * 86400.0)

    def test_agc_crop_observation_loader_maps_plant_density(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "Reference").mkdir()
            (root / "Reference" / "CropParameters.csv").write_text(
                "%Time,Stem_elong,Stem_thick,Cum_trusses,stem_dens ,plant_dens\n"
                "43823,14.2,7.2,NaN,NaN,1.4\n"
                "43830,26.6,9.6,1.2,4,1.4\n",
                encoding="utf-8",
            )

            records = load_agc_crop_observation_records(root, team="Reference")

        self.assertEqual(len(records), 2)
        self.assertEqual(records[0].plant_density_m2, 1.4)
        self.assertEqual(records[1].stem_density_m2, 4.0)

    def test_agc_tom_quality_loader_maps_dry_matter(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "Reference").mkdir()
            (root / "Reference" / "TomQuality.csv").write_text(
                "%time,\tFlavour,\tTSS,\tWeight\tDMC_fruit\n"
                "43880,74,7.9,7.77,9.5\n"
                "43894,73,7.9,8.9,nan\n",
                encoding="utf-8",
            )

            records = load_agc_tom_quality_records(root, team="Reference")

        self.assertEqual(len(records), 2)
        self.assertEqual(records[0].fruit_weight_g, 7.77)
        self.assertEqual(records[0].dry_matter_content_percent, 9.5)
        self.assertIsNone(records[1].dry_matter_content_percent)

    def test_agc_resource_loader_maps_daily_resources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "Reference").mkdir()
            (root / "Reference" / "Resources.csv").write_text(
                "%Time ,Heat_cons,ElecHigh,ElecLow,CO2_cons,Irr,Drain\n"
                "43815,2.19,0.7,0,0.009824111,0.2,0.0\n"
                "43816,0.92,0.8,0.6,0.0159075,0.0,0.0\n",
                encoding="utf-8",
            )

            records = load_agc_resource_records(root, team="Reference")

        self.assertEqual(len(records), 2)
        self.assertEqual(records[0].source, "agc_2019:Reference")
        self.assertEqual(records[1].time_s, 86400.0)
        self.assertAlmostEqual(records[0].heat_kwh_m2 or 0.0, 2.19)
        self.assertAlmostEqual(records[1].electricity_low_kwh_m2 or 0.0, 0.6)
        self.assertAlmostEqual(records[0].co2_kg_m2 or 0.0, 0.009824111)

    def test_greenlight_loader_joins_raw_weather_and_compartment_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            raw = root / "Raw data"
            raw.mkdir()
            (raw / "Weather raw.csv").write_text(
                'Local time,Outdoor temperature (°C),Outdoor relative humidity (%),"Rain (1=raining, 0=dry)",'
                "Global radiation (W/m²),Wind direction (°),Wind speed (m/s)\n"
                '19.10.09 15:15,10.3,58.4,"0",128,225,3.5\n'
                '19.10.09 15:20,++,57.8,"0",127,180,3.6\n',
                encoding="utf-8",
            )
            (raw / "HPS raw.csv").write_text(
                "Local time,Indoor temperature (°C),Indoor relative humidity (%),Indoor vapor pressure deficit (g/m3),"
                'Indoor CO2 concentration (ppm),"CO2 injection: (1=on, 2=off)",Lighting on or off (%),'
                "Grow pipe temperature (°C),Pipe rail temperature (°C),Wind side ventilation opening (%),"
                "Lee side ventilation opening (%),Energy screen position (%),Black out screen position (%)\n"
                "19.10.09 15:15,23.4,50.4,6.9,678,1,0,0,45.2,0,4.7,0,0\n"
                "19.10.09 15:20,23.5,51.0,7.0,646,2,100,0,43.6,0,4.7,0,0\n",
                encoding="utf-8",
            )

            records = load_greenlight_raw_records(root, installation="HPS")

        self.assertEqual(len(records), 2)
        self.assertEqual(records[0].source, "greenlight:HPS")
        self.assertEqual(records[1].time_s, 300.0)
        self.assertEqual(records[0].global_radiation_w_m2, 128.0)
        self.assertIsNone(records[1].outside_temperature_c)
        self.assertEqual(records[1].lighting_percent, 100.0)
        self.assertEqual(records[1].blackout_screen_percent, 0.0)

    def test_summarize_csv_handles_headerless_tables(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "table.csv"
            path.write_text("1,2,3\n4,5,6\n", encoding="utf-8")

            summary = summarize_csv(path, has_header=False)

        self.assertEqual(summary.row_count, 2)
        self.assertEqual(summary.column_count, 3)
        self.assertEqual(summary.columns, ("column_1", "column_2", "column_3"))

    def test_downloaded_dataset_smoke_test_when_available(self):
        agc_root = Path("data/raw/agc_2019")
        greenlight_root = Path("data/raw/greenlight_led_hps")
        if not agc_root.exists() or not greenlight_root.exists():
            self.skipTest("downloaded calibration datasets are not present")

        agc_records = load_agc_climate_records(agc_root, team="Reference", limit=3)
        greenlight_records = load_greenlight_raw_records(greenlight_root, installation="HPS", limit=3)

        self.assertEqual(len(agc_records), 3)
        self.assertEqual(len(greenlight_records), 3)
        self.assertIsNotNone(agc_records[0].indoor_co2_ppm)
        self.assertIsNotNone(greenlight_records[0].global_radiation_w_m2)


if __name__ == "__main__":
    unittest.main()
