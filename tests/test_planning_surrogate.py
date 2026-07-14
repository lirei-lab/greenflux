import unittest

import numpy as np

from greenflux.analysis.planning_surrogate import (
    MacroCoefficients,
    MacroObservation,
    fit_macro_coefficients,
)


class FitMacroCoefficientsTest(unittest.TestCase):
    def _synthetic(self, u_dd, lue, b_c, eta_boiler):
        # Build observations from a known linear ground truth, then check recovery.
        obs = []
        rng = np.random.default_rng(0)
        for _ in range(30):
            t_target = rng.uniform(16.0, 24.0)
            t_out = rng.uniform(4.0, 14.0)
            dli = rng.uniform(5.0, 30.0)
            co2_ppm = rng.uniform(0.0, 400.0)
            days = 7.0
            deficit = max(t_target - t_out, 0.0)
            gas = u_dd * deficit * days / eta_boiler
            biomass = (lue * dli + b_c * co2_ppm) * days
            obs.append(
                MacroObservation(
                    target_temperature_c=t_target,
                    outdoor_temperature_c=t_out,
                    light_sum_mol_m2_day=dli,
                    co2_ppm_above_ambient=co2_ppm,
                    days=days,
                    gas_kwh_m2=gas,
                    biomass_gain_kg_m2=biomass,
                )
            )
        return obs

    def test_recovers_known_coefficients(self):
        obs = self._synthetic(u_dd=0.5, lue=0.002, b_c=1e-5, eta_boiler=0.9)
        coeffs = fit_macro_coefficients(obs, boiler_efficiency=0.9)
        self.assertIsInstance(coeffs, MacroCoefficients)
        self.assertAlmostEqual(coeffs.gas_kwh_per_degreeday_m2, 0.5 / 0.9, places=3)
        self.assertGreater(coeffs.biomass_kg_per_light_mol, 0.0)
        self.assertGreaterEqual(coeffs.biomass_kg_per_co2_ppm, 0.0)

    def test_rejects_empty_observations(self):
        with self.assertRaises(ValueError):
            fit_macro_coefficients([], boiler_efficiency=0.9)


if __name__ == "__main__":
    unittest.main()
