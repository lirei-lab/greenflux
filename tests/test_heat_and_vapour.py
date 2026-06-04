import unittest
from math import cos

from greenflux.flows import (
    AirThroughScreen,
    ConvectionCondensation,
    ConvectionEvaporation,
    Ventilation,
    air_through_screen,
    convection_condensation,
    convection_evaporation,
    forced_ventilation_rate,
    natural_ventilation_rate_2,
    vapour_condensation_flow,
    ventilation_heat_and_vapour,
)
from greenflux.flows.heat_and_vapour import (
    AIR_CP_J_KG_K,
    AIR_DENSITY_KG_M3,
    HEAT_TO_VAPOUR_COEFFICIENT,
    UNIVERSAL_GAS_CONSTANT_J_KMOL_K,
    WATER_MOLAR_MASS_KG_KMOL,
)


class HeatAndVapourTest(unittest.TestCase):
    def test_air_through_screen_signs_and_balance(self):
        result = air_through_screen(
            floor_area_m2=100.0,
            screen_closure=0.8,
            screen_width_m=4.0,
            flow_coefficient_m3_m2_s_k066=0.203e-3,
            temperature_a_k=300.0,
            temperature_b_k=292.0,
            vapour_pressure_a_pa=2200.0,
            vapour_pressure_b_pa=1600.0,
        )

        self.assertGreater(result.heat_flow_w, 0.0)
        self.assertGreater(result.vapour_mass_flow_kg_s, 0.0)
        self.assertAlmostEqual(
            result.heat_flow_w,
            100.0 * result.heat_exchange_coefficient_w_m2_k * (300.0 - 292.0),
        )
        self.assertAlmostEqual(
            result.vapour_mass_flow_kg_s,
            100.0 * result.vapour_mass_transfer_coefficient_kg_s_pa_m2 * (2200.0 - 1600.0),
        )

        reversed_result = air_through_screen(
            floor_area_m2=100.0,
            screen_closure=0.8,
            screen_width_m=4.0,
            flow_coefficient_m3_m2_s_k066=0.203e-3,
            temperature_a_k=292.0,
            temperature_b_k=300.0,
            vapour_pressure_a_pa=1600.0,
            vapour_pressure_b_pa=2200.0,
        )
        self.assertLess(reversed_result.heat_flow_w, 0.0)
        self.assertLess(reversed_result.vapour_mass_flow_kg_s, 0.0)

    def test_air_through_screen_class_wraps_function(self):
        model = AirThroughScreen(
            floor_area_m2=50.0,
            screen_width_m=3.0,
            flow_coefficient_m3_m2_s_k066=0.372e-3,
        )

        self.assertEqual(
            model.flow(
                screen_closure=1.0,
                temperature_a_k=301.0,
                temperature_b_k=296.0,
                vapour_pressure_a_pa=2000.0,
                vapour_pressure_b_pa=1800.0,
            ),
            air_through_screen(
                floor_area_m2=50.0,
                screen_closure=1.0,
                screen_width_m=3.0,
                flow_coefficient_m3_m2_s_k066=0.372e-3,
                temperature_a_k=301.0,
                temperature_b_k=296.0,
                vapour_pressure_a_pa=2000.0,
                vapour_pressure_b_pa=1800.0,
            ),
        )

    def test_convection_condensation_composes_heat_and_vapour(self):
        result = convection_condensation(
            floor_area_m2=80.0,
            surface_slope_rad=0.4,
            temperature_a_k=300.0,
            temperature_b_k=290.0,
            vapour_pressure_a_pa=2300.0,
            vapour_pressure_b_pa=1700.0,
        )
        expected_hec = 1.7 * abs(10.0) ** 0.33 * cos(0.4) ** (-0.66)

        self.assertAlmostEqual(result.heat_exchange_coefficient_w_m2_k, expected_hec)
        self.assertAlmostEqual(result.heat_flow_w, 80.0 * expected_hec * 10.0)
        self.assertAlmostEqual(
            result.vapour_mass_transfer_coefficient_kg_s_pa_m2,
            HEAT_TO_VAPOUR_COEFFICIENT * expected_hec,
        )
        self.assertAlmostEqual(
            result.vapour_mass_flow_kg_s,
            vapour_condensation_flow(
                floor_area_m2=80.0,
                vapour_pressure_air_pa=2300.0,
                vapour_pressure_surface_pa=1700.0,
                heat_exchange_coefficient_w_m2_k=expected_hec,
            ),
        )

        no_condensation = convection_condensation(
            floor_area_m2=80.0,
            temperature_a_k=290.0,
            temperature_b_k=300.0,
            vapour_pressure_a_pa=1700.0,
            vapour_pressure_b_pa=2300.0,
        )
        self.assertLess(no_condensation.heat_flow_w, 0.0)
        self.assertEqual(no_condensation.vapour_mass_flow_kg_s, 0.0)

    def test_convection_condensation_class_wraps_function(self):
        model = ConvectionCondensation(floor_area_m2=20.0, thermal_screen=True, air_cover=False)

        self.assertEqual(
            model.flow(
                screen_closure=0.7,
                temperature_a_k=299.0,
                temperature_b_k=294.0,
                vapour_pressure_a_pa=2100.0,
                vapour_pressure_b_pa=1900.0,
            ),
            convection_condensation(
                floor_area_m2=20.0,
                thermal_screen=True,
                air_cover=False,
                screen_closure=0.7,
                temperature_a_k=299.0,
                temperature_b_k=294.0,
                vapour_pressure_a_pa=2100.0,
                vapour_pressure_b_pa=1900.0,
            ),
        )

    def test_convection_evaporation_limits_vapour_by_upstream_flow(self):
        result = convection_evaporation(
            floor_area_m2=10.0,
            screen_closure=1.0,
            air_screen_vapour_mass_flow_kg_s=1e-4,
            temperature_a_k=300.0,
            temperature_b_k=290.0,
            vapour_pressure_a_pa=2500.0,
            vapour_pressure_b_pa=1500.0,
        )

        self.assertGreater(result.heat_flow_w, 0.0)
        self.assertAlmostEqual(result.vapour_mass_flow_kg_s, 1e-4)
        self.assertAlmostEqual(
            result.vapour_mass_flow_kg_s,
            10.0 * result.vapour_mass_transfer_coefficient_kg_s_pa_m2 * (2500.0 - 1500.0),
        )

        no_evaporation = convection_evaporation(
            floor_area_m2=10.0,
            screen_closure=1.0,
            air_screen_vapour_mass_flow_kg_s=1e-4,
            temperature_a_k=290.0,
            temperature_b_k=300.0,
            vapour_pressure_a_pa=1500.0,
            vapour_pressure_b_pa=2500.0,
        )
        self.assertLess(no_evaporation.heat_flow_w, 0.0)
        self.assertEqual(no_evaporation.vapour_mass_flow_kg_s, 0.0)

    def test_convection_evaporation_class_wraps_function(self):
        model = ConvectionEvaporation(floor_area_m2=12.0)

        self.assertEqual(
            model.flow(
                screen_closure=0.5,
                air_screen_vapour_mass_flow_kg_s=2e-4,
                temperature_a_k=300.0,
                temperature_b_k=298.0,
                vapour_pressure_a_pa=2100.0,
                vapour_pressure_b_pa=2000.0,
            ),
            convection_evaporation(
                floor_area_m2=12.0,
                screen_closure=0.5,
                air_screen_vapour_mass_flow_kg_s=2e-4,
                temperature_a_k=300.0,
                temperature_b_k=298.0,
                vapour_pressure_a_pa=2100.0,
                vapour_pressure_b_pa=2000.0,
            ),
        )

    def test_ventilation_composes_natural_and_forced_rates(self):
        result = ventilation_heat_and_vapour(
            floor_area_m2=100.0,
            temperature_a_k=300.0,
            temperature_b_k=285.0,
            vapour_pressure_a_pa=2100.0,
            vapour_pressure_b_pa=900.0,
            thermal_screen=True,
            screen_closure=0.25,
            roof_opening=0.5,
            wind_speed_m_s=2.0,
            forced_ventilation=True,
            forced_flow_m3_s=20.0,
            forced_control=0.5,
        )
        natural = natural_ventilation_rate_2(
            thermal_screen=True,
            screen_closure=0.25,
            roof_opening=0.5,
            wind_speed_m_s=2.0,
            delta_t_k=15.0,
            temperature_a_k=300.0,
            temperature_b_k=285.0,
        )
        forced = forced_ventilation_rate(floor_area_m2=100.0, forced_flow_m3_s=20.0, control=0.5)
        total = natural.f_vent_air + forced

        self.assertAlmostEqual(result.natural_air_exchange_rate_m3_m2_s, natural.f_vent_air)
        self.assertAlmostEqual(result.forced_air_exchange_rate_m3_m2_s, forced)
        self.assertAlmostEqual(result.total_air_exchange_rate_m3_m2_s, total)
        self.assertAlmostEqual(result.heat_exchange_coefficient_w_m2_k, AIR_DENSITY_KG_M3 * AIR_CP_J_KG_K * total)
        self.assertAlmostEqual(result.heat_flow_w, 100.0 * AIR_DENSITY_KG_M3 * AIR_CP_J_KG_K * total * 15.0)
        self.assertAlmostEqual(
            result.vapour_mass_flow_kg_s,
            100.0
            * WATER_MOLAR_MASS_KG_KMOL
            * total
            / UNIVERSAL_GAS_CONSTANT_J_KMOL_K
            * (2100.0 / 300.0 - 900.0 / 285.0),
        )

    def test_ventilation_top_air_ignores_forced_ventilation(self):
        model = Ventilation(
            floor_area_m2=100.0,
            thermal_screen=True,
            top_air=True,
            forced_ventilation=True,
            forced_flow_m3_s=20.0,
        )

        result = model.flow(
            temperature_a_k=300.0,
            temperature_b_k=285.0,
            vapour_pressure_a_pa=2100.0,
            vapour_pressure_b_pa=900.0,
            screen_closure=0.25,
            roof_opening=0.5,
            wind_speed_m_s=2.0,
            forced_control=1.0,
        )

        self.assertGreater(result.natural_air_exchange_rate_m3_m2_s, 0.0)
        self.assertEqual(result.forced_air_exchange_rate_m3_m2_s, 0.0)
        self.assertEqual(result.total_air_exchange_rate_m3_m2_s, result.natural_air_exchange_rate_m3_m2_s)


if __name__ == "__main__":
    unittest.main()
