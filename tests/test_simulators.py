import unittest

from greenflux.crop import StagedTomatoCropModel
from greenflux.systems.greenhouse_unit import (
    GreenhouseUnit,
    GreenhouseUnitInputs,
    GreenhouseUnitParameters,
    GreenhouseUnitState,
)
from greenflux.simulators import simulate_fixed_step


class SimulatorsTest(unittest.TestCase):
    def test_fixed_step_simulates_greenhouse_unit(self):
        unit = GreenhouseUnit(GreenhouseUnitParameters(floor_area_m2=100.0, height_m=4.0))
        crop = StagedTomatoCropModel().initial_state()
        initial = GreenhouseUnitState(
            air_temperature_k=293.15,
            vapour_pressure_pa=1800.0,
            co2_mg_m3=1000.0,
            crop=crop,
        )

        result = simulate_fixed_step(
            unit,
            initial_state=initial,
            input_schedule=lambda _time_s, _state: GreenhouseUnitInputs(
                outside_temperature_k=293.15,
                outside_relative_humidity_percent=70.0,
                global_radiation_w_m2=300.0,
                heating_power_w_m2=20.0,
            ),
            start_s=0.0,
            stop_s=300.0,
            dt_s=60.0,
        )

        self.assertEqual(len(result.records), 6)
        self.assertEqual(result.times_s, (0.0, 60.0, 120.0, 180.0, 240.0, 300.0))
        self.assertGreater(result.final_state.air_temperature_k, initial.air_temperature_k)
        self.assertEqual(len(result.steps()), 5)

    def test_fixed_step_rejects_invalid_time_step(self):
        with self.assertRaises(ValueError):
            simulate_fixed_step(
                lambda state, _inputs, _dt_s, _time_s: state,
                initial_state=1,
                input_schedule=lambda _time_s, _state: None,
                start_s=0.0,
                stop_s=1.0,
                dt_s=0.0,
            )


if __name__ == "__main__":
    unittest.main()
