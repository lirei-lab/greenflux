import unittest

from greenflux.systems.examples import (
    load_example_tables,
    run_global_system_1,
    run_global_system_2,
    run_greenhouse_1,
    run_greenhouse_2,
)


class ExamplesTest(unittest.TestCase):
    def test_modelica_resource_tables_load(self):
        weather, setpoints, screen_usable = load_example_tables()

        self.assertEqual(weather.width, 10)
        self.assertEqual(setpoints.width, 3)
        self.assertEqual(screen_usable.width, 2)
        self.assertGreater(len(weather.rows), 8000)

    def test_greenhouse_examples_are_coherent(self):
        for result in (run_greenhouse_1(), run_greenhouse_2()):
            self.assertEqual(result.validation_issues, ())
            self.assertGreater(result.heating_kwh_m2, 80)
            self.assertLess(result.heating_kwh_m2, 180)
            self.assertGreater(result.lighting_kwh_m2, 200)
            self.assertLess(result.lighting_kwh_m2, 300)
            self.assertGreater(result.peak_heating_w_m2, 50)
            self.assertLess(result.peak_heating_w_m2, 200)
            self.assertEqual(len(result.heating_power_w_m2), len(result.interval_duration_s))

    def test_global_examples_are_coherent(self):
        for result in (run_global_system_1(), run_global_system_2()):
            self.assertEqual(result.validation_issues, ())
            self.assertEqual(result.greenhouse.validation_issues, ())
            self.assertGreaterEqual(result.gas_chp_kwh, 0)
            self.assertGreaterEqual(result.electric_buy_kwh, 0)
            self.assertGreaterEqual(result.electric_sell_kwh, 0)
            supplied = result.thermal_chp_kwh + result.thermal_hp_kwh + result.auxiliary_thermal_kwh
            self.assertAlmostEqual(supplied, result.greenhouse.heating_kwh, delta=1.0)


if __name__ == "__main__":
    unittest.main()
