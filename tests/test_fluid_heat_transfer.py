import unittest

from greenflux.equations.fluid_heat_transfer import (
    FluidProperties,
    PipeGeometry,
    PlateHeatExchangerGeometry,
    constant_heat_transfer_per_area,
    constant_single_phase_heat_transfer,
    dittus_boelter_1930,
    gnielinski_2010,
    heat_flows_per_area,
    ideal_fluid_temperatures,
    martin_2010,
    mass_flow_dependence_coefficient,
    mass_flow_dependence_heat_transfer_per_area,
    muley_manglik_1999,
    nominal_average_heat_transfer,
    single_phase_heat_transfer_per_area,
    smoothed_heat_transfer_coefficient,
    smoothed_heat_transfer_per_area,
    smoothed_nominal_heat_transfer,
)


class FluidHeatTransferTest(unittest.TestCase):
    def setUp(self):
        self.water = FluidProperties(
            density_kg_m3=997.0,
            dynamic_viscosity_pa_s=0.00089,
            thermal_conductivity_w_m_k=0.6,
            specific_heat_j_kg_k=4180.0,
            prandtl_number=6.2,
        )
        self.water_from_cp = FluidProperties(
            density_kg_m3=997.0,
            dynamic_viscosity_pa_s=0.00089,
            thermal_conductivity_w_m_k=0.6,
            specific_heat_j_kg_k=4180.0,
        )

    def assert_close_relative(self, value, expected, rel_tol=1e-6):
        self.assertLessEqual(abs(value - expected), rel_tol * abs(expected))

    def test_constant_and_ideal_heat_transfer_helpers(self):
        self.assertEqual(constant_single_phase_heat_transfer(750.0), 750.0)
        self.assertEqual(ideal_fluid_temperatures((300.0, 305.0)), (300.0, 305.0))

        result = heat_flows_per_area(
            heat_transfer_coefficients_w_m2_k=100.0,
            wall_temperatures_k=(310.0, 295.0),
            fluid_temperatures_k=(300.0, 300.0),
        )

        self.assertEqual(result.heat_transfer_coefficients_w_m2_k, (100.0, 100.0))
        self.assertEqual(result.heat_flows_w_m2, (1000.0, -500.0))
        self.assertEqual(result.total_heat_flow_w_m2, 500.0)

    def test_model_wrappers_apply_zone_heat_fluxes(self):
        constant = constant_heat_transfer_per_area(
            liquid_w_m2_k=100.0,
            two_phase_w_m2_k=1000.0,
            vapor_w_m2_k=50.0,
            wall_temperatures_k=(310.0, 295.0),
            fluid_temperatures_k=(300.0, 300.0),
        )
        mass_flow = mass_flow_dependence_heat_transfer_per_area(
            liquid_w_m2_k=100.0,
            two_phase_w_m2_k=1000.0,
            vapor_w_m2_k=50.0,
            mass_flow_kg_s=2.0,
            nominal_mass_flow_kg_s=2.0,
            wall_temperatures_k=(310.0, 295.0),
            fluid_temperatures_k=(300.0, 300.0),
        )
        single_phase = single_phase_heat_transfer_per_area(
            correlation=100.0,
            wall_temperatures_k=(310.0, 295.0),
            fluid_temperatures_k=(300.0, 300.0),
        )
        smoothed = smoothed_heat_transfer_per_area(
            vapor_quality=0.5,
            liquid_w_m2_k=100.0,
            two_phase_w_m2_k=1000.0,
            vapor_w_m2_k=50.0,
            mass_flow_kg_s=2.0,
            nominal_mass_flow_kg_s=2.0,
            wall_temperatures_k=(310.0, 295.0),
            fluid_temperatures_k=(300.0, 300.0),
        )

        self.assertAlmostEqual(constant.heat_flows_w_m2[0], 3833.333333333333)
        self.assertAlmostEqual(mass_flow.heat_flows_w_m2[0], 3833.333333333333 * 1.00001)
        self.assertEqual(single_phase.heat_flows_w_m2, (1000.0, -500.0))
        self.assertEqual(smoothed.heat_flows_w_m2, (10000.0, -5000.0))

    def test_mass_flow_dependence_matches_modelica_scaling(self):
        nominal = nominal_average_heat_transfer(100.0, 1000.0, 50.0)
        no_flow = mass_flow_dependence_coefficient(
            nominal_heat_transfer_w_m2_k=nominal,
            mass_flow_kg_s=0.0,
            nominal_mass_flow_kg_s=2.0,
        )
        nominal_flow = mass_flow_dependence_coefficient(
            nominal_heat_transfer_w_m2_k=nominal,
            mass_flow_kg_s=2.0,
            nominal_mass_flow_kg_s=2.0,
        )
        high_flow = mass_flow_dependence_coefficient(
            nominal_heat_transfer_w_m2_k=nominal,
            mass_flow_kg_s=-4.0,
            nominal_mass_flow_kg_s=2.0,
        )

        self.assertAlmostEqual(nominal, 383.3333333333333)
        self.assertAlmostEqual(no_flow, nominal * 1e-5)
        self.assertAlmostEqual(nominal_flow, nominal * 1.00001)
        self.assertGreater(high_flow, nominal_flow)

    def test_smoothed_nominal_heat_transfer_transitions_between_phases(self):
        liquid = smoothed_nominal_heat_transfer(
            vapor_quality=-0.2,
            liquid_w_m2_k=100.0,
            two_phase_w_m2_k=1000.0,
            vapor_w_m2_k=50.0,
        )
        at_liquid_boundary = smoothed_nominal_heat_transfer(
            vapor_quality=0.0,
            liquid_w_m2_k=100.0,
            two_phase_w_m2_k=1000.0,
            vapor_w_m2_k=50.0,
        )
        two_phase = smoothed_nominal_heat_transfer(
            vapor_quality=0.5,
            liquid_w_m2_k=100.0,
            two_phase_w_m2_k=1000.0,
            vapor_w_m2_k=50.0,
        )
        at_vapor_boundary = smoothed_nominal_heat_transfer(
            vapor_quality=1.0,
            liquid_w_m2_k=100.0,
            two_phase_w_m2_k=1000.0,
            vapor_w_m2_k=50.0,
        )
        vapor = smoothed_nominal_heat_transfer(
            vapor_quality=1.2,
            liquid_w_m2_k=100.0,
            two_phase_w_m2_k=1000.0,
            vapor_w_m2_k=50.0,
        )

        self.assertAlmostEqual(liquid, 100.0)
        self.assertAlmostEqual(at_liquid_boundary, 550.0)
        self.assertAlmostEqual(two_phase, 1000.0)
        self.assertAlmostEqual(at_vapor_boundary, 525.0)
        self.assertAlmostEqual(vapor, 50.0)

    def test_smoothed_coefficient_uses_force_phase_and_mass_flow_factor(self):
        forced_vapor = smoothed_heat_transfer_coefficient(
            vapor_quality=0.0,
            liquid_w_m2_k=100.0,
            two_phase_w_m2_k=1000.0,
            vapor_w_m2_k=50.0,
            mass_flow_kg_s=0.5,
            nominal_mass_flow_kg_s=2.0,
            force_phase=3,
        )

        self.assertAlmostEqual(forced_vapor, 50.0 * 0.25**0.8)

    def test_dittus_boelter_returns_reasonable_pipe_values_and_trend(self):
        pipe = PipeGeometry(0.02)
        result = dittus_boelter_1930(mass_flow_kg_s=0.1, properties=self.water, geometry=pipe)
        doubled = dittus_boelter_1930(mass_flow_kg_s=0.2, properties=self.water, geometry=pipe)

        self.assert_close_relative(result.reynolds_number, 7153.031150197546)
        self.assert_close_relative(result.nusselt_number, 57.84643576778089)
        self.assert_close_relative(result.heat_transfer_coefficient_w_m2_k, 1735.3930730334266)
        self.assertAlmostEqual(
            doubled.heat_transfer_coefficient_w_m2_k / result.heat_transfer_coefficient_w_m2_k,
            2.0**0.8,
        )

    def test_gnielinski_blends_laminar_transition_and_turbulent_regions(self):
        pipe = PipeGeometry(0.02)
        low = gnielinski_2010(
            mass_flow_kg_s=0.005,
            properties=self.water_from_cp,
            geometry=pipe,
            length_m=1.0,
        )
        transition = gnielinski_2010(
            mass_flow_kg_s=0.05,
            properties=self.water_from_cp,
            geometry=pipe,
            length_m=1.0,
        )
        high = gnielinski_2010(
            mass_flow_kg_s=0.2,
            properties=self.water_from_cp,
            geometry=pipe,
            length_m=1.0,
        )

        self.assertLess(low.reynolds_number, 2300.0)
        self.assertGreater(transition.reynolds_number, 2300.0)
        self.assertGreater(high.reynolds_number, 1e4)
        self.assertLess(low.heat_transfer_coefficient_w_m2_k, transition.heat_transfer_coefficient_w_m2_k)
        self.assertLess(transition.heat_transfer_coefficient_w_m2_k, high.heat_transfer_coefficient_w_m2_k)
        self.assertAlmostEqual(low.heat_transfer_coefficient_w_m2_k, 178.67284538522117)
        self.assertAlmostEqual(high.heat_transfer_coefficient_w_m2_k, 3588.268033373969)

    def test_plate_geometry_matches_modelica_defaults(self):
        geometry = PlateHeatExchangerGeometry()

        self.assertAlmostEqual(geometry.phi_area, 1.217825410973735)
        self.assertAlmostEqual(geometry.d_h_m, 0.006569086116870768)
        self.assertAlmostEqual(geometry.area_m2, 0.0004)

    def test_martin_plate_correlation_has_positive_monotone_values(self):
        geometry = PlateHeatExchangerGeometry()
        low = martin_2010(mass_flow_kg_s=0.005, properties=self.water, geometry=geometry)
        medium = martin_2010(mass_flow_kg_s=0.02, properties=self.water, geometry=geometry)
        high = martin_2010(mass_flow_kg_s=0.05, properties=self.water, geometry=geometry)

        self.assertLess(low.heat_transfer_coefficient_w_m2_k, medium.heat_transfer_coefficient_w_m2_k)
        self.assertLess(medium.heat_transfer_coefficient_w_m2_k, high.heat_transfer_coefficient_w_m2_k)
        self.assertAlmostEqual(low.heat_transfer_coefficient_w_m2_k, 1025.6162772058628)
        self.assertAlmostEqual(high.heat_transfer_coefficient_w_m2_k, 3998.616501638404)

    def test_muley_manglik_plate_correlation_has_transition_boost(self):
        geometry = PlateHeatExchangerGeometry()
        low = muley_manglik_1999(mass_flow_kg_s=0.005, properties=self.water, geometry=geometry)
        medium = muley_manglik_1999(mass_flow_kg_s=0.02, properties=self.water, geometry=geometry)
        high = muley_manglik_1999(mass_flow_kg_s=0.05, properties=self.water, geometry=geometry)

        self.assertLess(low.heat_transfer_coefficient_w_m2_k, medium.heat_transfer_coefficient_w_m2_k)
        self.assertLess(medium.heat_transfer_coefficient_w_m2_k, high.heat_transfer_coefficient_w_m2_k)
        self.assertAlmostEqual(low.heat_transfer_coefficient_w_m2_k, 1007.4922771423064)
        self.assertAlmostEqual(high.heat_transfer_coefficient_w_m2_k, 13582.633790562762)


if __name__ == "__main__":
    unittest.main()
