import unittest

from greenflux.constants import celsius_to_kelvin
from greenflux.flows.mass_transfer import (
    cover_condensation_vapour_sink_kg_m2_s,
    vapour_condensation_flow,
)


class CoverCondensationSinkTest(unittest.TestCase):
    def _sink(self, **overrides):
        base = dict(
            floor_area_m2=144.0,
            air_temperature_k=celsius_to_kelvin(20.0),
            vapour_pressure_air_pa=1800.0,
            outside_temperature_c=5.0,
            wind_speed_m_s=3.0,
            multiplier=1.0,
        )
        base.update(overrides)
        return cover_condensation_vapour_sink_kg_m2_s(**base)

    def test_zero_or_negative_multiplier_is_no_sink(self):
        self.assertEqual(self._sink(multiplier=0.0), 0.0)
        self.assertEqual(self._sink(multiplier=-1.0), 0.0)

    def test_matches_manual_computation(self):
        # cover_temp = 0.65*5 + 0.35*20 = 10.25 C ; hxc = 2.8 + 1.2*3 = 6.4
        from greenflux.equations.psychrometrics import saturated_vapour_pressure

        surface = saturated_vapour_pressure(10.25)
        flow = vapour_condensation_flow(
            floor_area_m2=144.0,
            vapour_pressure_air_pa=1800.0,
            vapour_pressure_surface_pa=surface,
            heat_exchange_coefficient_w_m2_k=6.4,
        )
        expected = 0.5 * flow / 144.0
        self.assertAlmostEqual(self._sink(multiplier=0.5), expected)

    def test_scales_linearly_with_multiplier(self):
        self.assertAlmostEqual(self._sink(multiplier=0.32), 2.0 * self._sink(multiplier=0.16))

    def test_no_sink_when_air_drier_than_cover(self):
        self.assertEqual(self._sink(vapour_pressure_air_pa=1.0), 0.0)


if __name__ == "__main__":
    unittest.main()
