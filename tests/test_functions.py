import unittest

from greenflux.equations.functions import (
    Discretization,
    PressureDrop,
    multilayer_tau_rho,
    pressure_drop_correlation_hp,
    pressure_drop_correlation_lp,
    transition_factor,
    transition_factor_alt,
)


class FunctionsTest(unittest.TestCase):
    def test_multilayer_tau_rho_matches_modelica_formula(self):
        tau, rho = multilayer_tau_rho(0.8, 0.7, 0.1, 0.2)

        self.assertAlmostEqual(tau, 0.8 * 0.7 / (1 - 0.1 * 0.2))
        self.assertAlmostEqual(rho, 0.1 + 0.8**2 * 0.2 / (1 - 0.1 * 0.2))

    def test_transition_factor_edges_and_midpoint(self):
        self.assertAlmostEqual(transition_factor(position=0.0), 0.0)
        self.assertAlmostEqual(transition_factor(position=0.5), 0.5)
        self.assertAlmostEqual(transition_factor(position=1.0), 1.0)

    def test_transition_factor_is_bounded_and_monotone_for_all_orders(self):
        positions = [0.25, 0.35, 0.5, 0.65, 0.75]
        for order in range(6):
            values = [transition_factor(position=position, order=order) for position in positions]
            self.assertAlmostEqual(values[0], 0.0, places=3)
            self.assertAlmostEqual(values[2], 0.5, places=3)
            self.assertAlmostEqual(values[-1], 1.0, places=3)
            self.assertTrue(all(0.0 <= value <= 1.0 for value in values))
            self.assertEqual(values, sorted(values))

    def test_transition_factor_alt_uses_switch_and_duration(self):
        self.assertAlmostEqual(transition_factor_alt(switch=10.0, trans=2.0, position=10.0), 0.5)

    def test_pressure_drop_correlations_match_modelica_formula(self):
        self.assertAlmostEqual(pressure_drop_correlation_hp(0.5), 11857.8 * 0.5 + 77609.9 * 0.5**2)
        self.assertAlmostEqual(pressure_drop_correlation_lp(0.5), 38453.9 * 0.5 + 23282.7 * 0.5**2)

    def test_enumerations_preserve_modelica_names(self):
        self.assertEqual(Discretization.UPWIND_ALLOW_FLOW_REVERSAL.value, "upwind_AllowFlowReversal")
        self.assertEqual(PressureDrop.ORC_NEXT_HP.value, "ORCnextHP")


if __name__ == "__main__":
    unittest.main()
