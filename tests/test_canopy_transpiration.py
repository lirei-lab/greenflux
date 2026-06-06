import unittest

from greenflux.flows.canopy_transpiration import (
    BOUNDARY_LAYER_RESISTANCE_S_M,
    canopy_transpiration,
)


class CanopyTranspirationTest(unittest.TestCase):
    def test_reference_case_matches_modelica_equations(self):
        result = canopy_transpiration(
            floor_area_m2=123.0,
            vapour_pressure_canopy_pa=2300.0,
            vapour_pressure_air_pa=1700.0,
            leaf_area_index=2.5,
            canopy_irradiance_w_m2=250.0,
            co2_ppm=420.0,
            canopy_temperature_k=298.15,
        )

        self.assertAlmostEqual(result.mv_flow_kg_s, 0.005576013701575037)
        self.assertAlmostEqual(result.e_w_m2, 111.06693958421822)
        self.assertAlmostEqual(result.vec_kg_s_pa_m2, 7.555574121375389e-08)
        self.assertAlmostEqual(result.stomatal_resistance_s_m, 232.43653064885083)

    def test_sign_follows_canopy_air_vapour_pressure_difference(self):
        positive = canopy_transpiration(
            floor_area_m2=100.0,
            vapour_pressure_canopy_pa=2400.0,
            vapour_pressure_air_pa=1600.0,
            leaf_area_index=3.0,
        )
        negative = canopy_transpiration(
            floor_area_m2=100.0,
            vapour_pressure_canopy_pa=1600.0,
            vapour_pressure_air_pa=2400.0,
            leaf_area_index=3.0,
        )

        self.assertGreater(positive.mv_flow_kg_s, 0.0)
        self.assertLess(negative.mv_flow_kg_s, 0.0)
        self.assertEqual(positive.boundary_layer_resistance_s_m, BOUNDARY_LAYER_RESISTANCE_S_M)

    def test_zero_deficit_gives_zero_flow(self):
        result = canopy_transpiration(
            floor_area_m2=100.0,
            vapour_pressure_canopy_pa=1800.0,
            vapour_pressure_air_pa=1800.0,
            leaf_area_index=3.0,
        )

        self.assertEqual(result.mv_flow_kg_s, 0.0)
        self.assertEqual(result.e_kg_m2_s, 0.0)
        self.assertEqual(result.e_w_m2, 0.0)

    def test_more_radiation_lowers_stomatal_resistance_and_raises_flow(self):
        dark = canopy_transpiration(
            floor_area_m2=100.0,
            vapour_pressure_canopy_pa=2200.0,
            vapour_pressure_air_pa=1600.0,
            leaf_area_index=3.0,
            canopy_irradiance_w_m2=0.0,
        )
        bright = canopy_transpiration(
            floor_area_m2=100.0,
            vapour_pressure_canopy_pa=2200.0,
            vapour_pressure_air_pa=1600.0,
            leaf_area_index=3.0,
            canopy_irradiance_w_m2=400.0,
        )

        self.assertLess(bright.stomatal_resistance_s_m, dark.stomatal_resistance_s_m)
        self.assertGreater(bright.mv_flow_kg_s, dark.mv_flow_kg_s)

    def test_leaf_area_index_increases_transfer_capacity(self):
        low_lai = canopy_transpiration(
            floor_area_m2=100.0,
            vapour_pressure_canopy_pa=2200.0,
            vapour_pressure_air_pa=1600.0,
            leaf_area_index=1.0,
            canopy_irradiance_w_m2=300.0,
        )
        high_lai = canopy_transpiration(
            floor_area_m2=100.0,
            vapour_pressure_canopy_pa=2200.0,
            vapour_pressure_air_pa=1600.0,
            leaf_area_index=4.0,
            canopy_irradiance_w_m2=300.0,
        )

        self.assertGreater(high_lai.vec_kg_s_pa_m2, low_lai.vec_kg_s_pa_m2)
        self.assertGreater(high_lai.mv_flow_kg_s, low_lai.mv_flow_kg_s)

    def test_higher_co2_increases_resistance_and_reduces_flow(self):
        ambient = canopy_transpiration(
            floor_area_m2=100.0,
            vapour_pressure_canopy_pa=2200.0,
            vapour_pressure_air_pa=1600.0,
            leaf_area_index=3.0,
            canopy_irradiance_w_m2=300.0,
            co2_ppm=400.0,
        )
        enriched = canopy_transpiration(
            floor_area_m2=100.0,
            vapour_pressure_canopy_pa=2200.0,
            vapour_pressure_air_pa=1600.0,
            leaf_area_index=3.0,
            canopy_irradiance_w_m2=300.0,
            co2_ppm=1000.0,
        )

        self.assertGreater(enriched.co2_resistance, ambient.co2_resistance)
        self.assertLess(enriched.mv_flow_kg_s, ambient.mv_flow_kg_s)

    def test_water_stress_reduces_transpiration_capacity(self):
        unstressed = canopy_transpiration(
            floor_area_m2=100.0,
            vapour_pressure_canopy_pa=2200.0,
            vapour_pressure_air_pa=1600.0,
            leaf_area_index=3.0,
            canopy_irradiance_w_m2=300.0,
            water_stress=1.0,
        )
        stressed = canopy_transpiration(
            floor_area_m2=100.0,
            vapour_pressure_canopy_pa=2200.0,
            vapour_pressure_air_pa=1600.0,
            leaf_area_index=3.0,
            canopy_irradiance_w_m2=300.0,
            water_stress=0.4,
        )

        self.assertAlmostEqual(stressed.vec_kg_s_pa_m2, 0.4 * unstressed.vec_kg_s_pa_m2)
        self.assertAlmostEqual(stressed.mv_flow_kg_s, 0.4 * unstressed.mv_flow_kg_s)

    def test_zero_lai_or_area_gives_zero_flow(self):
        no_canopy = canopy_transpiration(
            floor_area_m2=100.0,
            vapour_pressure_canopy_pa=2200.0,
            vapour_pressure_air_pa=1600.0,
            leaf_area_index=0.0,
        )
        no_area = canopy_transpiration(
            floor_area_m2=0.0,
            vapour_pressure_canopy_pa=2200.0,
            vapour_pressure_air_pa=1600.0,
            leaf_area_index=3.0,
        )

        self.assertEqual(no_canopy.mv_flow_kg_s, 0.0)
        self.assertEqual(no_area.mv_flow_kg_s, 0.0)

    def test_invalid_physical_inputs_raise(self):
        with self.assertRaises(ValueError):
            canopy_transpiration(
                floor_area_m2=-1.0,
                vapour_pressure_canopy_pa=2200.0,
                vapour_pressure_air_pa=1600.0,
            )
        with self.assertRaises(ValueError):
            canopy_transpiration(
                floor_area_m2=100.0,
                vapour_pressure_canopy_pa=2200.0,
                vapour_pressure_air_pa=1600.0,
                leaf_area_index=-0.1,
            )
        with self.assertRaises(ValueError):
            canopy_transpiration(
                floor_area_m2=100.0,
                vapour_pressure_canopy_pa=2200.0,
                vapour_pressure_air_pa=1600.0,
                canopy_irradiance_w_m2=-1.0,
            )
        with self.assertRaises(ValueError):
            canopy_transpiration(
                floor_area_m2=100.0,
                vapour_pressure_canopy_pa=2200.0,
                vapour_pressure_air_pa=1600.0,
                water_stress=1.1,
            )


if __name__ == "__main__":
    unittest.main()
