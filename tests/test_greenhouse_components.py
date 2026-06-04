import unittest
from math import cos, isclose

from greenflux.components.greenhouse import (
    AirVapourPressure,
    Canopy,
    Cover,
    Floor,
    LATENT_HEAT_WATER_J_KG,
    ThermalLayer,
    surface_vapour_pressure,
)


class GreenhouseComponentsTest(unittest.TestCase):
    def test_thermal_layer_balance(self):
        layer = ThermalLayer(density_kg_m3=2.0, specific_heat_j_kg_k=1000.0, volume_m3=5.0)

        self.assertAlmostEqual(layer.derivative(1000.0), 0.1)
        self.assertAlmostEqual(layer.step(300.0, 1000.0, 10.0), 301.0)

    def test_air_vapour_pressure_balance(self):
        air_vp = AirVapourPressure(volume_m3=1000.0, temperature_k=291.0)

        self.assertGreater(air_vp.capacitance_kg_pa, 0)
        self.assertGreater(air_vp.derivative(0.001), 0)

    def test_surface_vapour_pressure_is_monotonic(self):
        self.assertGreater(surface_vapour_pressure(303.15), surface_vapour_pressure(293.15))

    def test_cover_capacity_and_latent_heat(self):
        cover = Cover(floor_area_m2=100.0, roof_slope_rad=0.4, thickness_m=0.001)

        self.assertAlmostEqual(cover.volume_m3, 0.001 * 100.0 / cos(0.4))
        derivative = cover.derivative(
            sensible_heat_flow_w=100.0,
            solar_radiation_w_m2=10.0,
            vapour_mass_flow_kg_s=0.001,
        )
        expected = (100.0 + 1000.0 + LATENT_HEAT_WATER_J_KG * 0.001) / cover.heat_capacity_j_k
        self.assertAlmostEqual(derivative, expected)

    def test_floor_balance(self):
        floor = Floor(floor_area_m2=100.0, density_kg_m3=1.0, specific_heat_j_kg_k=2e6, volume_m3=1.0)

        self.assertAlmostEqual(
            floor.derivative(sensible_heat_flow_w=100.0, radiation_fluxes_w_m2=(1.0, 2.0)),
            400.0 / 2e6,
        )

    def test_canopy_balance_and_view_factor(self):
        canopy = Canopy(floor_area_m2=100.0, leaf_area_index=2.0)

        self.assertGreater(canopy.view_factor, 0)
        self.assertLess(canopy.view_factor, 1)
        self.assertTrue(isclose(canopy.heat_capacity_j_k, 1200.0 * 2.0 * 100.0))
        self.assertGreater(
            canopy.derivative(
                sensible_heat_flow_w=100.0,
                radiation_fluxes_w_m2=(1.0,),
                vapour_mass_flow_kg_s=0.001,
            ),
            0,
        )


if __name__ == "__main__":
    unittest.main()
