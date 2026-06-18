"""Unit tests for the shared scalar flux primitives (Phase 2, Plan 01).

Covers ``linear_exchange`` (equations/fluid_heat_transfer.py) and
``saturation_relaxation_flux`` (equations/psychrometrics.py) — the two pure
primitives that both the explicit fixed-step path and the IVP derivative call,
so the two solvers cannot drift apart (D-01).
"""

import unittest

from greenflux.equations.fluid_heat_transfer import linear_exchange
from greenflux.equations.psychrometrics import saturation_relaxation_flux


class LinearExchangeTests(unittest.TestCase):
    def test_linear_exchange_sign_and_units(self) -> None:
        # Positive when the driver exceeds the local node (source into local).
        self.assertEqual(linear_exchange(coefficient=3.0, driver=300.0, local=290.0), 30.0)
        # Negative when the driver is below the local node.
        self.assertEqual(linear_exchange(coefficient=3.0, driver=290.0, local=300.0), -30.0)
        # Units follow the coefficient: a kg/m2/s/Pa coef yields a kg/m2/s flux.
        self.assertAlmostEqual(linear_exchange(coefficient=2.0e-8, driver=2000.0, local=1800.0), 4.0e-6)

    def test_linear_exchange_zero_at_equal(self) -> None:
        # Zero driving force => zero flux.
        self.assertEqual(linear_exchange(coefficient=5.0, driver=295.0, local=295.0), 0.0)


class SaturationRelaxationFluxTests(unittest.TestCase):
    def test_saturation_relaxation_flux_zero_at_or_below_saturation(self) -> None:
        # Exactly at saturation => no condensation.
        self.assertEqual(saturation_relaxation_flux(1800.0, 1800.0, 60.0), 0.0)
        # Below saturation => one-directional sink stays at zero.
        self.assertEqual(saturation_relaxation_flux(1500.0, 1800.0, 60.0), 0.0)

    def test_saturation_relaxation_flux_positive_rate_above_saturation(self) -> None:
        # Above saturation => positive removal rate (vp - svp) / tau_sat_s.
        self.assertAlmostEqual(saturation_relaxation_flux(2000.0, 1800.0, 60.0), 200.0 / 60.0)

    def test_saturation_relaxation_flux_scales_inversely_with_tau(self) -> None:
        # Halving tau_sat_s doubles the removal rate.
        self.assertAlmostEqual(
            saturation_relaxation_flux(2000.0, 1800.0, 30.0),
            2.0 * saturation_relaxation_flux(2000.0, 1800.0, 60.0),
        )


if __name__ == "__main__":
    unittest.main()
