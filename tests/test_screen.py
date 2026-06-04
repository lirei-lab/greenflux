import unittest

from greenflux.components.screen import (
    AIR_CP_J_KG_K,
    LATENT_HEAT_WATER_J_KG,
    AirTop,
    ThermalScreen,
    air_exchange_rate_through_screen,
    air_through_screen,
    air_through_screen_heat_flow,
    dry_air_density_kg_m3,
    mv_air_through_screen_flow,
)


class ScreenTest(unittest.TestCase):
    def test_thermal_screen_balance_includes_latent_heat_and_view_factors(self):
        screen = ThermalScreen(floor_area_m2=100.0)

        self.assertAlmostEqual(screen.heat_capacity_j_k, 200.0 * 1800.0 * 0.35e-3 * 100.0)
        self.assertEqual(screen.view_factors(0.0), (0.0, 0.0))
        self.assertAlmostEqual(screen.view_factors(0.8)[0], 0.8)
        self.assertAlmostEqual(screen.view_factors(0.8)[1], 0.8 * (1.0 - 0.15))

        derivative = screen.temperature_derivative(
            sensible_heat_flow_w=500.0,
            vapour_mass_flow_kg_s=0.001,
        )
        expected = (500.0 + 0.001 * LATENT_HEAT_WATER_J_KG) / screen.heat_capacity_j_k
        self.assertAlmostEqual(derivative, expected)
        self.assertGreater(screen.step_temperature(293.15, 1.0, sensible_heat_flow_w=0.0), 0.0)

    def test_thermal_screen_rejects_non_physical_inputs(self):
        with self.assertRaises(ValueError):
            ThermalScreen(floor_area_m2=0.0)
        with self.assertRaises(ValueError):
            ThermalScreen(floor_area_m2=100.0).view_factors(1.1)
        with self.assertRaises(ValueError):
            ThermalScreen(floor_area_m2=100.0).step_temperature(
                1.0,
                10.0,
                sensible_heat_flow_w=-1e6,
            )

    def test_air_top_step_and_humidity_match_modelica_balance(self):
        air_top = AirTop(floor_area_m2=100.0, height_m=1.5)
        temperature_k = 293.15
        sensible_heat_flow_w = 1200.0
        density = dry_air_density_kg_m3(temperature_k, pressure_pa=1e5)

        self.assertAlmostEqual(air_top.volume_m3, 150.0)
        expected_derivative = sensible_heat_flow_w / (density * 1000.0 * 150.0)
        self.assertAlmostEqual(
            air_top.temperature_derivative(
                temperature_k=temperature_k,
                sensible_heat_flow_w=sensible_heat_flow_w,
            ),
            expected_derivative,
        )
        self.assertAlmostEqual(
            air_top.step_temperature(temperature_k, 10.0, sensible_heat_flow_w=sensible_heat_flow_w),
            temperature_k + 10.0 * expected_derivative,
        )
        self.assertGreater(air_top.humidity_ratio(1200.0), 0.0)
        self.assertGreater(air_top.relative_humidity(temperature_k=temperature_k, vapour_pressure_pa=1200.0), 0.0)

    def test_air_top_rejects_negative_vapour_pressure_and_impossible_temperature(self):
        air_top = AirTop(floor_area_m2=100.0, height_m=1.0)

        with self.assertRaises(ValueError):
            air_top.humidity_ratio(-1.0)
        with self.assertRaises(ValueError):
            air_top.step_temperature(0.0, 10.0, sensible_heat_flow_w=100.0)

    def test_air_through_screen_heat_flow_has_modelica_sign_and_non_negative_exchange(self):
        q_flow, hec, f_air_top = air_through_screen_heat_flow(
            floor_area_m2=100.0,
            screen_closure=0.9,
            screen_width_m=10.0,
            flow_coefficient_m3_m2_s_k066=0.372e-3,
            temperature_a_k=295.0,
            temperature_b_k=290.0,
        )
        rho_air = dry_air_density_kg_m3(295.0, pressure_pa=1e5)

        self.assertGreaterEqual(f_air_top, 0.0)
        self.assertAlmostEqual(hec, rho_air * AIR_CP_J_KG_K * f_air_top)
        self.assertAlmostEqual(q_flow, 100.0 * hec * 5.0)
        self.assertGreater(q_flow, 0.0)

        reverse_q_flow, _, _ = air_through_screen_heat_flow(
            floor_area_m2=100.0,
            screen_closure=0.9,
            screen_width_m=10.0,
            flow_coefficient_m3_m2_s_k066=0.372e-3,
            temperature_a_k=290.0,
            temperature_b_k=295.0,
        )
        self.assertLess(reverse_q_flow, 0.0)

    def test_air_exchange_increases_when_screen_is_opened_as_a_crack(self):
        closed = air_exchange_rate_through_screen(
            screen_closure=1.0,
            screen_width_m=10.0,
            flow_coefficient_m3_m2_s_k066=0.372e-3,
            temperature_a_k=295.0,
            temperature_b_k=290.0,
        )
        cracked = air_exchange_rate_through_screen(
            screen_closure=0.2,
            screen_width_m=10.0,
            flow_coefficient_m3_m2_s_k066=0.372e-3,
            temperature_a_k=295.0,
            temperature_b_k=290.0,
        )

        self.assertGreater(closed, 0.0)
        self.assertGreater(cracked, closed)

    def test_mv_air_through_screen_flow_has_correct_vapour_sign(self):
        positive_flow, vec, f_air_top = mv_air_through_screen_flow(
            floor_area_m2=100.0,
            vapour_pressure_a_pa=1800.0,
            vapour_pressure_b_pa=1200.0,
            air_exchange_rate_m3_m2_s=0.002,
        )
        negative_flow, _, _ = mv_air_through_screen_flow(
            floor_area_m2=100.0,
            vapour_pressure_a_pa=1200.0,
            vapour_pressure_b_pa=1800.0,
            air_exchange_rate_m3_m2_s=0.002,
        )

        self.assertEqual(f_air_top, 0.002)
        self.assertGreater(vec, 0.0)
        self.assertGreater(positive_flow, 0.0)
        self.assertAlmostEqual(positive_flow, -negative_flow)

    def test_combined_air_through_screen_reuses_same_exchange_rate(self):
        result = air_through_screen(
            floor_area_m2=100.0,
            screen_closure=0.7,
            screen_width_m=10.0,
            flow_coefficient_m3_m2_s_k066=0.372e-3,
            temperature_a_k=296.0,
            temperature_b_k=291.0,
            vapour_pressure_a_pa=1800.0,
            vapour_pressure_b_pa=1300.0,
        )

        self.assertGreaterEqual(result.air_exchange_rate_m3_m2_s, 0.0)
        self.assertGreater(result.sensible_heat_flow_w, 0.0)
        self.assertGreater(result.vapour_mass_flow_kg_s, 0.0)


if __name__ == "__main__":
    unittest.main()
