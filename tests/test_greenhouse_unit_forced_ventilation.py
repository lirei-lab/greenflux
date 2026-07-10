import unittest

from greenflux.constants import celsius_to_kelvin
from greenflux.crop import StagedTomatoCropModel
from greenflux.systems.greenhouse_unit import (
    GreenhouseUnit,
    GreenhouseUnitInputs,
    GreenhouseUnitParameters,
    GreenhouseUnitState,
)


def _state(temp_c=28.0):
    return GreenhouseUnitState(
        air_temperature_k=celsius_to_kelvin(temp_c),
        vapour_pressure_pa=2000.0,
        co2_mg_m3=700.0,
        crop=StagedTomatoCropModel().initial_state(),
    )


def _inputs(**over):
    base = dict(
        outside_temperature_k=celsius_to_kelvin(15.0),
        outside_relative_humidity_percent=60.0,
        roof_opening=1.0,
    )
    base.update(over)
    return GreenhouseUnitInputs(**base)


class ForcedVentilationWiringTest(unittest.TestCase):
    def test_zero_fan_is_identical_to_default(self):
        # A unit with no fan (default params) and one with a fan flow but zero control
        # must produce identical next states — the forced term is 0 either way.
        no_fan = GreenhouseUnit()
        with_fan = GreenhouseUnit(
            parameters=GreenhouseUnitParameters(forced_ventilation_flow_m3_s=5.0)
        )
        a = no_fan.step(_state(), _inputs(forced_ventilation_control=0.0), dt_s=300.0, time_s=0.0).state
        b = with_fan.step(_state(), _inputs(forced_ventilation_control=0.0), dt_s=300.0, time_s=0.0).state
        self.assertEqual(a.air_temperature_k, b.air_temperature_k)
        self.assertEqual(a.vapour_pressure_pa, b.vapour_pressure_pa)

    def test_fan_increases_cooling(self):
        # Hot inside, cool outside: engaging the fan removes more heat than roof alone.
        unit = GreenhouseUnit(
            parameters=GreenhouseUnitParameters(forced_ventilation_flow_m3_s=5.0)
        )
        no_fan = unit.step(_state(), _inputs(forced_ventilation_control=0.0), dt_s=300.0, time_s=0.0).state
        fan = unit.step(_state(), _inputs(forced_ventilation_control=1.0), dt_s=300.0, time_s=0.0).state
        self.assertLess(fan.air_temperature_k, no_fan.air_temperature_k)


if __name__ == "__main__":
    unittest.main()
