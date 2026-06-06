import unittest
from math import isclose

from greenflux.constants import co2_ppm_to_mg_m3
from greenflux.flows import (
    CO2Air,
    SoilConductionParameters,
    canopy_co2_flow,
    co2_setpoint,
    co2_ventilation2_flow,
    co2_ventilation_flow,
    fixed_co2_flow,
    fixed_heat_flow,
    forced_ventilation_rate,
    free_convection_heat_flow,
    free_ventilation_heat_flow,
    natural_ventilation_rate_1,
    natural_ventilation_rate_2,
    outside_air_convection_heat_flow,
    pipe_free_convection_n_heat_flow,
    pipe_free_convection_heat_flow,
    radiation_n_heat_flows,
    radiation_t4_heat_flow,
    soil_conduction_geometry,
    soil_conduction_steady_heat_flow,
    thermal_conductor_heat_flow,
    vapour_ventilation_flow,
)
from greenflux.flows.heat_transfer import STEFAN_BOLTZMANN


class FlowsTest(unittest.TestCase):
    def test_thermal_conductor_heat_flow(self):
        self.assertEqual(
            thermal_conductor_heat_flow(conductance_w_k=10.0, temperature_a_k=300.0, temperature_b_k=290.0),
            100.0,
        )

    def test_radiation_t4_heat_flow(self):
        result = radiation_t4_heat_flow(
            floor_area_m2=2.0,
            epsilon_a=0.8,
            epsilon_b=0.9,
            temperature_a_k=300.0,
            temperature_b_k=290.0,
            intermediate_view_factors=(0.1,),
        )
        expected = 2.0 * 0.8 * 0.9 * 0.9 * STEFAN_BOLTZMANN * (300.0**4 - 290.0**4)
        self.assertAlmostEqual(result, expected)

    def test_heat_flows_are_antisymmetric_and_zero_at_equal_temperature(self):
        self.assertAlmostEqual(
            thermal_conductor_heat_flow(conductance_w_k=10.0, temperature_a_k=300.0, temperature_b_k=290.0),
            -thermal_conductor_heat_flow(conductance_w_k=10.0, temperature_a_k=290.0, temperature_b_k=300.0),
        )
        self.assertAlmostEqual(
            radiation_t4_heat_flow(
                floor_area_m2=2.0,
                epsilon_a=0.8,
                epsilon_b=0.9,
                temperature_a_k=300.0,
                temperature_b_k=290.0,
            ),
            -radiation_t4_heat_flow(
                floor_area_m2=2.0,
                epsilon_a=0.8,
                epsilon_b=0.9,
                temperature_a_k=290.0,
                temperature_b_k=300.0,
            ),
        )
        self.assertEqual(thermal_conductor_heat_flow(conductance_w_k=10.0, temperature_a_k=300.0, temperature_b_k=300.0), 0.0)

    def test_new_heat_transfer_ports_are_logical(self):
        flows, total = radiation_n_heat_flows(
            floor_area_m2=3.0,
            epsilon_a=0.8,
            epsilon_b=0.9,
            temperatures_a_k=[300.0, 310.0],
            temperature_b_k=290.0,
        )
        self.assertAlmostEqual(sum(flows), total)
        self.assertGreater(total, 0)
        self.assertGreater(
            outside_air_convection_heat_flow(
                floor_area_m2=10.0,
                surface_temperature_k=300.0,
                outside_temperature_k=290.0,
                roof_slope_rad=0.4,
                wind_speed_m_s=5.0,
            ),
            0,
        )
        self.assertGreater(
            pipe_free_convection_heat_flow(
                floor_area_m2=10.0,
                pipe_diameter_m=0.05,
                pipe_length_per_floor_area_m_m2=2.0,
                pipe_temperature_k=330.0,
                air_temperature_k=300.0,
            ),
            0,
        )

    def test_free_convection_matches_modelica_branches(self):
        cover = free_convection_heat_flow(
            floor_area_m2=10.0,
            temperature_a_k=300.0,
            temperature_b_k=290.0,
            surface_slope_rad=0.4,
        )
        self.assertAlmostEqual(
            cover.heat_exchange_coefficient_w_m2_k,
            1.7 * 10.0**0.33 * __import__("math").cos(0.4) ** (-0.66),
        )
        screen = free_convection_heat_flow(
            floor_area_m2=10.0,
            temperature_a_k=300.0,
            temperature_b_k=290.0,
            surface_slope_rad=0.0,
            thermal_screen=True,
            air_cover=False,
            screen_closure=0.5,
        )
        self.assertAlmostEqual(screen.heat_exchange_coefficient_w_m2_k, 0.5 * 1.7 * 10.0**0.33)
        blocked = free_convection_heat_flow(
            floor_area_m2=10.0,
            temperature_a_k=300.0,
            temperature_b_k=290.0,
            surface_slope_rad=0.4,
            thermal_screen=True,
            air_cover=True,
            top_air=False,
        )
        self.assertEqual(blocked.heat_flow_w, 0.0)

    def test_pipe_free_convection_n_sums_segments(self):
        result = pipe_free_convection_n_heat_flow(
            floor_area_m2=100.0,
            pipe_diameter_m=0.05,
            pipe_length_m=50.0,
            parallel_pipes=10,
            pipe_temperatures_k=(330.0, 320.0),
            air_temperature_k=300.0,
            free_pipe=True,
        )

        self.assertAlmostEqual(result.total_heat_flow_w, sum(result.heat_flows_w))
        self.assertGreater(result.heat_flows_w[0], result.heat_flows_w[1])
        self.assertEqual(len(result.heat_exchange_coefficients_w_m2_k), 2)

    def test_soil_conduction_geometry_matches_modelica_setup(self):
        geometry = soil_conduction_geometry(SoilConductionParameters(floor_area_m2=100.0, concrete_layers=2, soil_layers=3))

        self.assertEqual(geometry.concrete_thickness_m, (0.02,))
        self.assertEqual(geometry.soil_thickness_m, (0.04, 0.08, 0.16))
        self.assertAlmostEqual(geometry.concrete_conductance_w_k[0], 1.7 / (0.02 / 4 * 3) * 100.0)
        self.assertGreater(
            soil_conduction_steady_heat_flow(
                parameters=SoilConductionParameters(floor_area_m2=100.0),
                floor_temperature_k=290.0,
                deep_soil_temperature_k=276.15,
            ),
            0.0,
        )

    def test_natural_ventilation_rate_1_no_screen_routes_to_air(self):
        result = natural_ventilation_rate_1(
            length_m=1.0,
            width_m=0.5,
            wind_speed_m_s=2.0,
            theta_l=0.2,
            theta_w=0.1,
            delta_t_k=5.0,
        )

        self.assertGreater(result.f_vent_air, 0)
        self.assertEqual(result.f_vent_top, 0)

    def test_natural_ventilation_rate_2_with_screen_splits_air_and_top(self):
        result = natural_ventilation_rate_2(
            thermal_screen=True,
            screen_closure=0.25,
            roof_opening=0.5,
            wind_speed_m_s=2.0,
            delta_t_k=5.0,
        )

        self.assertGreater(result.f_vent_air, result.f_vent_top)
        self.assertGreater(result.f_vent_top, 0)

    def test_natural_ventilation_rate_2_flow_resistance_reduces_exchange(self):
        unrestricted = natural_ventilation_rate_2(
            roof_opening=0.5,
            wind_speed_m_s=2.0,
            delta_t_k=5.0,
        )
        restricted = natural_ventilation_rate_2(
            roof_opening=0.5,
            wind_speed_m_s=2.0,
            delta_t_k=5.0,
            flow_resistance_coefficient=8.0,
        )

        self.assertLess(restricted.f_vent_air, unrestricted.f_vent_air)
        self.assertLess(restricted.flow_reduction_factor, unrestricted.flow_reduction_factor)

    def test_natural_ventilation_rate_2_screen_resistance_depends_on_closure(self):
        open_screen = natural_ventilation_rate_2(
            thermal_screen=True,
            screen_closure=0.0,
            roof_opening=0.5,
            wind_speed_m_s=2.0,
            screen_flow_resistance_coefficient=8.0,
        )
        closed_screen = natural_ventilation_rate_2(
            thermal_screen=True,
            screen_closure=0.8,
            roof_opening=0.5,
            wind_speed_m_s=2.0,
            screen_flow_resistance_coefficient=8.0,
        )

        self.assertLess(closed_screen.flow_reduction_factor, open_screen.flow_reduction_factor)

    def test_forced_ventilation_rate(self):
        self.assertAlmostEqual(
            forced_ventilation_rate(floor_area_m2=100.0, forced_flow_m3_s=20.0, control=0.5),
            0.1,
        )

        with self.assertRaises(ValueError):
            forced_ventilation_rate(floor_area_m2=100.0, forced_flow_m3_s=20.0, control=-0.1)

    def test_free_ventilation_heat_flow_uses_air_heat_capacity(self):
        result = free_ventilation_heat_flow(
            floor_area_m2=10.0,
            temperature_a_k=300.0,
            temperature_b_k=290.0,
            window_length_m=1.0,
            window_width_m=0.5,
            wind_speed_m_s=0.0,
        )

        self.assertGreater(result, 0)

        with self.assertRaises(ValueError):
            natural_ventilation_rate_2(roof_opening=-0.5)

    def test_co2_ventilation_flow_scales_with_concentration_delta(self):
        result = co2_ventilation_flow(
            concentration_a_mg_m3=1000.0,
            concentration_b_mg_m3=400.0,
            roof_opening=0.5,
            wind_speed_m_s=2.0,
        )

        self.assertGreater(result, 0)

    def test_co2_air_balance_and_ppm_conversion(self):
        air = CO2Air(capacity_m=4.0)

        self.assertAlmostEqual(air.derivative(8.0), 2.0)
        self.assertAlmostEqual(air.step(400.0, 8.0, 10.0), 420.0)
        self.assertAlmostEqual(CO2Air.ppm(1940.0), 1000.0)

    def test_co2_setpoint_and_simple_sources(self):
        self.assertGreater(co2_setpoint(global_irradiance_w_m2=500.0, vent_opening=0.0), co2_ppm_to_mg_m3(365.0))
        self.assertGreaterEqual(
            co2_setpoint(global_irradiance_w_m2=500.0, vent_opening=1.0),
            co2_ppm_to_mg_m3(365.0),
        )
        self.assertAlmostEqual(
            co2_ventilation2_flow(f_vent=0.2, concentration_a_mg_m3=1000, concentration_b_mg_m3=400),
            120.0,
        )
        self.assertAlmostEqual(canopy_co2_flow(3.0), 3.0)
        self.assertAlmostEqual(fixed_co2_flow(12.0), -12.0)
        self.assertAlmostEqual(fixed_heat_flow(100.0), -100.0)

    def test_vapour_ventilation_flow_zero_when_vapour_ratio_equal(self):
        result = vapour_ventilation_flow(
            floor_area_m2=100.0,
            vapour_pressure_a_pa=2000.0,
            vapour_pressure_b_pa=1000.0,
            temperature_a_k=300.0,
            temperature_b_k=150.0,
            window_length_m=1.0,
            window_width_m=0.5,
            theta_l=0.2,
            theta_w=0.1,
            wind_speed_m_s=1.0,
        )

        self.assertTrue(isclose(result, 0.0, abs_tol=1e-12))


if __name__ == "__main__":
    unittest.main()
