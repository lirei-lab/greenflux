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
            light_w_to_mol_m2_day=0.05, boiler_efficiency=0.9,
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
            light_w_to_mol_m2_day=0.05, boiler_efficiency=0.9,
        )
        self.assertAlmostEqual(gas, 0.0, places=9)

    def test_no_light_no_heat_when_at_base_and_dark(self):
        biomass, gas, dd = macro_week_outcome(
            temperature_c=10.0, light_w_m2=0.0, co2_ppm=0.0,
            outdoor_temperature_c=[10.0, 12.0], solar_dli=[0.0, 0.0],
            coefficients=self._coeffs(), base_temperature_c=10.0,
            light_w_to_mol_m2_day=0.05, boiler_efficiency=0.9,
        )
        self.assertAlmostEqual(biomass, 0.0, places=6)
        self.assertAlmostEqual(gas, 0.0, places=6)
        self.assertAlmostEqual(dd, 0.0, places=6)


if __name__ == "__main__":
    unittest.main()
