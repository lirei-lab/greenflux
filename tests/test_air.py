import unittest

from greenflux.components import AirState, GreenhouseAir, GreenhouseAirParameters
from greenflux.equations.psychrometrics import saturated_vapour_pressure, water_vapour_pressure
from greenflux.simulators.air import simulate_air_temperature_euler
from greenflux.validation import validate_air_state


class AirTest(unittest.TestCase):
    def test_air_temperature_derivative_matches_modelica_balance(self):
        air = GreenhouseAir(GreenhouseAirParameters(floor_area_m2=100.0, height_m=4.0))

        derivative = air.temperature_derivative(
            sensible_heat_flow_w=1000.0,
            radiation_fluxes_w_m2=[10.0, 5.0],
        )

        self.assertAlmostEqual(derivative, 2500.0 / (1.2 * 1000.0 * 400.0))

    def test_air_relative_humidity_from_state(self):
        air = GreenhouseAir(GreenhouseAirParameters(floor_area_m2=100.0))
        state = AirState(temperature_k=293.15, vapour_pressure_pa=water_vapour_pressure(20.0, 60.0))

        self.assertAlmostEqual(air.relative_humidity(state), 0.6)

    def test_air_rejects_negative_vapour_pressure_and_flags_supersaturation(self):
        air = GreenhouseAir(GreenhouseAirParameters(floor_area_m2=100.0))

        with self.assertRaises(ValueError):
            air.humidity_ratio(-1.0)

        p_sat = saturated_vapour_pressure(20.0)
        issues = validate_air_state(AirState(temperature_k=293.15, vapour_pressure_pa=1.01 * p_sat))
        self.assertTrue(any(issue.message == "exceeds saturation pressure" for issue in issues))

    def test_humidity_ratio_is_monotone(self):
        air = GreenhouseAir(GreenhouseAirParameters(floor_area_m2=100.0))

        self.assertLess(air.humidity_ratio(500.0), air.humidity_ratio(1500.0))

    def test_euler_simulation_reaches_expected_temperature(self):
        air = GreenhouseAir(GreenhouseAirParameters(floor_area_m2=100.0, height_m=4.0))

        result = simulate_air_temperature_euler(
            air,
            initial_temperature_k=293.15,
            start_s=0.0,
            stop_s=10.0,
            dt_s=5.0,
            sensible_heat_flow_w=lambda _time_s: 480.0,
        )

        self.assertEqual(result.time_s, [0.0, 5.0, 10.0])
        self.assertAlmostEqual(result.temperature_k[-1], 293.16)


if __name__ == "__main__":
    unittest.main()
