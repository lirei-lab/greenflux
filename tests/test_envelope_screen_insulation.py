"""Screen-dependent envelope loss (envelope_screen_insulation_factor).

Credits the thermal screen's insulation in the lumped scalar-U envelope loss:
U_eff = envelope_u * (1 - factor * screen_closure). Default 0 is byte-stable.
Root cause / motivation: docs/heat_balance_milestone.md.
"""

import unittest

from greenflux.crop import StagedTomatoCropModel
from greenflux.systems.greenhouse_unit import (
    GreenhouseUnit,
    GreenhouseUnitInputs,
    GreenhouseUnitParameters,
    GreenhouseUnitState,
)


def _state() -> GreenhouseUnitState:
    return GreenhouseUnitState(
        air_temperature_k=293.15,
        vapour_pressure_pa=1800.0,
        co2_mg_m3=1200.0,
        crop=StagedTomatoCropModel().initial_state(),
    )


def _loss(factor: float, screen_closure: float) -> float:
    unit = GreenhouseUnit(
        GreenhouseUnitParameters(floor_area_m2=100.0, envelope_screen_insulation_factor=factor)
    )
    inputs = GreenhouseUnitInputs(
        outside_temperature_k=273.15,  # 20 K gradient below the 293.15 K air
        outside_relative_humidity_percent=70.0,
        screen_closure=screen_closure,
    )
    return unit.step(_state(), inputs, dt_s=300.0).fluxes.envelope_loss_w_m2


class EnvelopeScreenInsulationTest(unittest.TestCase):
    def test_default_factor_is_byte_stable(self):
        # Screen fully closed but factor 0 → identical to the screen-independent loss.
        self.assertAlmostEqual(_loss(0.0, 1.0), 5.5 * 20.0, places=9)

    def test_screen_open_leaves_loss_unchanged(self):
        # No screen → the insulation factor cannot apply, any factor is inert.
        self.assertAlmostEqual(_loss(0.6, 0.0), _loss(0.0, 0.0), places=9)

    def test_closed_screen_reduces_loss_by_factor(self):
        # screen_closure 1.0, factor 0.5 → U halved → loss halved.
        base = _loss(0.0, 1.0)
        insulated = _loss(0.5, 1.0)
        self.assertLess(insulated, base)
        self.assertAlmostEqual(insulated, 0.5 * base, places=9)

    def test_partial_closure_scales_linearly(self):
        # factor 0.5, screen 0.5 → U_eff = U*(1 - 0.25) = 0.75 U.
        self.assertAlmostEqual(_loss(0.5, 0.5), 0.75 * _loss(0.0, 0.0), places=9)

    def test_out_of_range_factor_raises(self):
        with self.assertRaises(ValueError):
            GreenhouseUnitParameters(envelope_screen_insulation_factor=1.5)
        with self.assertRaises(ValueError):
            GreenhouseUnitParameters(envelope_screen_insulation_factor=-0.1)


if __name__ == "__main__":
    unittest.main()
