import unittest

from greenflux.components.solar import SolarModel, SolarModelInputs, SolarModelParameters, solar_model


class SolarModelTest(unittest.TestCase):
    def test_default_case_matches_modelica_equations(self):
        result = SolarModel(SolarModelParameters(floor_area_m2=100.0)).compute(
            600.0,
            leaf_area_index=3.0,
            thermal_screen_closure=0.0,
        )

        self.assertAlmostEqual(result.cover_global_w_m2, 12.0)
        self.assertAlmostEqual(result.air_global_w_m2, 46.95843735823373)
        self.assertAlmostEqual(result.canopy_global_w_m2, 283.0928047915582)
        self.assertAlmostEqual(result.floor_global_w_m2, 125.07364491033017)
        self.assertAlmostEqual(result.transmitted_par_w_m2, 229.5)
        self.assertAlmostEqual(result.incident_nir_w_m2, 270.0)
        self.assertAlmostEqual(result.canopy_sun_par_w_m2, 187.29851223582477)
        self.assertAlmostEqual(result.canopy_floor_reflected_par_w_m2, 1.605513477784758)
        self.assertAlmostEqual(result.canopy_par_w_m2, 188.90402571360954)
        self.assertAlmostEqual(result.canopy_par_umol_m2_s, 868.9585182826038)
        self.assertAlmostEqual(result.cover_global_w, 1200.0)
        self.assertAlmostEqual(result.canopy_global_w, result.canopy_global_w_m2 * 100.0)

    def test_zero_irradiance_returns_zero_fluxes(self):
        result = SolarModel().compute(0.0, leaf_area_index=2.0, thermal_screen_closure=0.5)

        self.assertAlmostEqual(result.cover_global_w_m2, 0.0)
        self.assertAlmostEqual(result.air_global_w_m2, 0.0)
        self.assertAlmostEqual(result.canopy_global_w_m2, 0.0)
        self.assertAlmostEqual(result.floor_global_w_m2, 0.0)
        self.assertAlmostEqual(result.canopy_par_umol_m2_s, 0.0)
        result.validate_non_negative_radiation()

    def test_par_conversion_uses_solar_modelica_factor(self):
        parameters = SolarModelParameters(eta_global_par=0.5, eta_global_to_par_umol_per_j=2.3)
        result = SolarModel(parameters).compute(500.0, leaf_area_index=2.0)

        self.assertAlmostEqual(
            result.canopy_par_umol_m2_s,
            result.canopy_par_w_m2 / parameters.eta_global_par * parameters.eta_global_to_par_umol_per_j,
        )

    def test_radiation_outputs_are_non_negative_and_absorption_is_bounded(self):
        model = SolarModel()

        for irradiance in (1.0, 250.0, 900.0):
            for lai in (0.0, 0.5, 3.0, 6.0):
                for screen in (0.0, 0.5, 1.0):
                    result = model.compute(
                        irradiance,
                        leaf_area_index=lai,
                        thermal_screen_closure=screen,
                    )
                    result.validate_non_negative_radiation()
                    self.assertGreaterEqual(result.absorbed_global_w_m2, 0.0)
                    self.assertLessEqual(result.absorbed_global_w_m2, irradiance)

    def test_canopy_receives_more_par_with_more_leaf_area_until_floor_is_shaded(self):
        model = SolarModel()

        bare = model.compute(600.0, leaf_area_index=0.0)
        medium = model.compute(600.0, leaf_area_index=2.0)
        dense = model.compute(600.0, leaf_area_index=5.0)

        self.assertAlmostEqual(bare.canopy_par_w_m2, 0.0)
        self.assertGreater(medium.canopy_par_w_m2, bare.canopy_par_w_m2)
        self.assertGreater(dense.canopy_par_w_m2, medium.canopy_par_w_m2)
        self.assertLess(dense.floor_sun_par_w_m2, medium.floor_sun_par_w_m2)

    def test_closed_thermal_screen_reduces_transmitted_par(self):
        model = SolarModel()

        open_screen = model.compute(600.0, leaf_area_index=2.0, thermal_screen_closure=0.0)
        closed_screen = model.compute(600.0, leaf_area_index=2.0, thermal_screen_closure=1.0)

        self.assertLess(closed_screen.transmitted_par_w_m2, open_screen.transmitted_par_w_m2)
        self.assertLess(closed_screen.floor_global_w_m2, open_screen.floor_global_w_m2)

    def test_function_api_accepts_explicit_inputs(self):
        parameters = SolarModelParameters(floor_area_m2=12.0)
        inputs = SolarModelInputs(
            global_irradiance_w_m2=400.0,
            leaf_area_index=1.5,
            thermal_screen_closure=0.25,
        )

        result = solar_model(parameters, inputs)

        self.assertGreater(result.canopy_global_w_m2, 0.0)
        self.assertAlmostEqual(result.floor_global_w, result.floor_global_w_m2 * 12.0)

    def test_rejects_invalid_inputs(self):
        model = SolarModel()

        with self.assertRaises(ValueError):
            model.compute(-1.0)
        with self.assertRaises(ValueError):
            model.compute(100.0, leaf_area_index=-0.1)
        with self.assertRaises(ValueError):
            model.compute(100.0, thermal_screen_closure=1.1)
        with self.assertRaises(ValueError):
            SolarModel(SolarModelParameters(floor_area_m2=0.0))


if __name__ == "__main__":
    unittest.main()
