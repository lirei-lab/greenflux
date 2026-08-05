import unittest

from greenflux.analysis.macro_plant import macro_week_outcome
from greenflux.analysis.planning_surrogate import MacroCoefficients


class MacroPlantTest(unittest.TestCase):
    def _coeffs(self):
        return MacroCoefficients(
            gas_kwh_per_degreeday_m2=0.5,
            biomass_kg_per_light_mol=0.01,
            biomass_kg_per_co2_ppm=0.0,
        )

    def test_matches_closed_form(self):
        biomass, gas, dd = macro_week_outcome(
            temperature_c=16.0, light_w_m2=100.0, co2_ppm=0.0,
            outdoor_temperature_c=[8.0, 6.0], solar_dli=[4.0, 6.0],
            coefficients=self._coeffs(), base_temperature_c=10.0,
            light_w_to_mol_m2_day=0.05,
        )
        # biomass = 0.01 * ((4+5) + (6+5)) = 0.20
        self.assertAlmostEqual(biomass, 0.20, places=6)
        # gas = 0.5 * ((16-8)+(16-6)) = 9.0
        # (the fitted coefficient is already FUEL kWh per degree-day; dividing by the boiler
        # efficiency here as well double-counted it)
        self.assertAlmostEqual(gas, 9.0, places=6)
        # degree_days = (16-10)*2 = 12
        self.assertAlmostEqual(dd, 12.0, places=6)

    def test_lamp_heat_credit_can_zero_the_gas(self):
        """Observed on the plant: while lamps run the boiler never fires."""

        coeffs = MacroCoefficients(
            gas_kwh_per_degreeday_m2=0.5,
            biomass_kg_per_light_mol=0.01,
            biomass_kg_per_co2_ppm=0.0,
            heating_offset_c_per_light_w=0.1,  # 120 W -> 12 C of "free" lift
        )
        _biomass, gas, _dd = macro_week_outcome(
            temperature_c=16.0, light_w_m2=120.0, co2_ppm=0.0,
            outdoor_temperature_c=[8.0, 6.0], solar_dli=[4.0, 6.0],
            coefficients=coeffs, base_temperature_c=10.0,
            light_w_to_mol_m2_day=0.05,
        )
        self.assertAlmostEqual(gas, 0.0, places=9)

    def test_no_light_no_heat_when_at_base_and_dark(self):
        biomass, gas, dd = macro_week_outcome(
            temperature_c=10.0, light_w_m2=0.0, co2_ppm=0.0,
            outdoor_temperature_c=[10.0, 12.0], solar_dli=[0.0, 0.0],
            coefficients=self._coeffs(), base_temperature_c=10.0,
            light_w_to_mol_m2_day=0.05,
        )
        self.assertAlmostEqual(biomass, 0.0, places=6)
        self.assertAlmostEqual(gas, 0.0, places=6)
        self.assertAlmostEqual(dd, 0.0, places=6)


if __name__ == "__main__":
    unittest.main()


class MacroPlantFollowsTheMeasuredResponseTest(unittest.TestCase):
    """When the planner gets a measured response, the macro plant must follow the SAME model.

    The macro sweep's whole claim is that planner and plant share a model, so it measures the
    value of information rather than a model mismatch. If the planner saturates and this plant
    stays linear, the sweep measures neither.
    """

    def _response(self):
        from greenflux.analysis.yield_response import response_from_constant_level_runs

        return response_from_constant_level_runs(
            cumulative_solar_mol=(0.0, 100.0, 200.0, 300.0),
            lamp_levels_w_m2=(0.0, 100.0),
            # concave: the second level buys less than proportionally more
            daily_yield_kg_m2=((0.0, 0.10, 0.20, 0.30), (0.0, 0.15, 0.30, 0.45)),
            light_w_to_mol_m2_day=0.2,
        )

    def test_gain_is_the_curve_increment_from_the_banked_position(self):
        from greenflux.analysis.macro_plant import macro_yield_gain_from_response

        response = self._response()
        at_100 = response.curve_for_day(2).evaluate(100.0)
        gain = macro_yield_gain_from_response(
            response=response, day=2, cumulative_light_mol=100.0, banked_yield_kg_m2=0.04
        )
        self.assertAlmostEqual(gain, at_100 - 0.04)

    def test_a_plant_already_at_the_curve_gains_nothing_more(self):
        from greenflux.analysis.macro_plant import macro_yield_gain_from_response

        response = self._response()
        here = response.curve_for_day(3).evaluate(250.0)
        self.assertAlmostEqual(
            macro_yield_gain_from_response(
                response=response, day=3, cumulative_light_mol=250.0,
                banked_yield_kg_m2=here),
            0.0,
        )

    def test_saturation_is_visible_as_a_smaller_gain_per_extra_mol(self):
        from greenflux.analysis.macro_plant import macro_yield_gain_from_response

        response = self._response()
        low = macro_yield_gain_from_response(
            response=response, day=3, cumulative_light_mol=200.0, banked_yield_kg_m2=0.0)
        high = macro_yield_gain_from_response(
            response=response, day=3, cumulative_light_mol=300.0, banked_yield_kg_m2=0.0)
        per_mol_low = low / 200.0
        per_mol_high = (high - low) / 100.0
        self.assertLess(per_mol_high, per_mol_low)   # concave: marginal return falls

    def test_it_is_not_silently_floored(self):
        """Querying off the measured support must surface, not be clipped to zero."""

        from greenflux.analysis.macro_plant import macro_yield_gain_from_response

        gain = macro_yield_gain_from_response(
            response=self._response(), day=1, cumulative_light_mol=0.0,
            banked_yield_kg_m2=99.0)
        self.assertLess(gain, 0.0)
