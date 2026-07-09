import unittest

from greenflux.constants import celsius_to_kelvin
from greenflux.control import (
    ConstantSetpoint,
    HeatingActuator,
    PIControllerParameters,
)
from greenflux.crop import StagedTomatoCropModel
from greenflux.simulators.forward import simulate_forward
from greenflux.systems.greenhouse_unit import (
    GreenhouseUnit,
    GreenhouseUnitInputs,
    GreenhouseUnitState,
)


def _base_inputs(time_s, state):
    # Cold, still, dark exterior so heating is the only way to raise temperature.
    return GreenhouseUnitInputs(
        outside_temperature_k=celsius_to_kelvin(5.0),
        outside_relative_humidity_percent=80.0,
    )


def _actuator(rated=300.0):
    return HeatingActuator(
        rated_capacity_w_m2=rated,
        controller=PIControllerParameters(
            proportional_gain_w_m2_per_k=80.0,
            integral_gain_w_m2_per_k_s=0.2,
            output_max_w_m2=rated,
        ),
    )


class ForwardSimulatorFixedTest(unittest.TestCase):
    def _initial_state(self):
        unit = GreenhouseUnit()
        crop = StagedTomatoCropModel().initial_state()
        return unit, GreenhouseUnitState(
            air_temperature_k=celsius_to_kelvin(12.0),
            vapour_pressure_pa=1200.0,
            co2_mg_m3=700.0,
            crop=crop,
        )

    def test_temperature_rises_toward_setpoint(self):
        unit, state0 = self._initial_state()
        result = simulate_forward(
            unit,
            input_schedule=_base_inputs,
            setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(19.0)),
            heating_actuator=_actuator(),
            initial_state=state0,
            start_s=0.0,
            stop_s=6 * 3600.0,
            dt_s=300.0,
            solver="fixed",
        )
        final_c = result.records[-1].state.air_temperature_k - 273.15
        self.assertGreater(final_c, 15.0)
        self.assertGreater(result.ledger.heat_delivered_kwh_m2, 0.0)
        self.assertGreater(result.ledger.fuel_gas_kwh_m2, result.ledger.heat_delivered_kwh_m2)

    def test_undercapacity_reports_capacity_saturation(self):
        unit, state0 = self._initial_state()
        result = simulate_forward(
            unit,
            input_schedule=_base_inputs,
            setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(40.0)),
            heating_actuator=_actuator(rated=5.0),
            initial_state=state0,
            start_s=0.0,
            stop_s=3600.0,
            dt_s=300.0,
            solver="fixed",
        )
        # Capacity is far too small to reach 40°C: the actuator pins at capacity and
        # this is reported via saturation (not a boiler-level unmet, which the PI
        # clamp makes unreachable by construction).
        self.assertGreater(result.saturated_step_count, 0)
        self.assertGreater(result.ledger.hours_at_capacity, 0.0)
        # Setpoint is never reached with this tiny capacity.
        final_c = result.records[-1].state.air_temperature_k - 273.15
        self.assertLess(final_c, 40.0)

    def test_deterministic(self):
        unit, state0 = self._initial_state()
        kwargs = dict(
            input_schedule=_base_inputs,
            setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(19.0)),
            heating_actuator=_actuator(),
            initial_state=state0,
            start_s=0.0,
            stop_s=3600.0,
            dt_s=300.0,
            solver="fixed",
        )
        a = simulate_forward(unit, **kwargs)
        b = simulate_forward(unit, **kwargs)
        self.assertEqual(
            [r.state.air_temperature_k for r in a.records],
            [r.state.air_temperature_k for r in b.records],
        )
        self.assertEqual(a.ledger.fuel_gas_kwh_m2, b.ledger.fuel_gas_kwh_m2)

    def test_nonpositive_dt_rejected(self):
        unit, state0 = self._initial_state()
        with self.assertRaises(ValueError):
            simulate_forward(
                unit,
                input_schedule=_base_inputs,
                setpoint=ConstantSetpoint(temperature_k=290.0),
                heating_actuator=_actuator(),
                initial_state=state0,
                start_s=0.0,
                stop_s=3600.0,
                dt_s=0.0,
                solver="fixed",
            )

    def test_unknown_solver_rejected(self):
        unit, state0 = self._initial_state()
        with self.assertRaises(ValueError):
            simulate_forward(
                unit,
                input_schedule=_base_inputs,
                setpoint=ConstantSetpoint(temperature_k=290.0),
                heating_actuator=_actuator(),
                initial_state=state0,
                start_s=0.0,
                stop_s=3600.0,
                dt_s=300.0,
                solver="bogus",
            )


class ForwardSimulatorIVPTest(unittest.TestCase):
    def _setup(self):
        unit = GreenhouseUnit()
        crop = StagedTomatoCropModel().initial_state()
        state0 = GreenhouseUnitState(
            air_temperature_k=celsius_to_kelvin(12.0),
            vapour_pressure_pa=1200.0,
            co2_mg_m3=700.0,
            crop=crop,
        )
        return unit, state0

    def test_ivp_runs_and_tracks_setpoint(self):
        unit, state0 = self._setup()
        result = simulate_forward(
            unit,
            input_schedule=_base_inputs,
            setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(19.0)),
            heating_actuator=_actuator(),
            initial_state=state0,
            start_s=0.0,
            stop_s=6 * 3600.0,
            dt_s=300.0,
            solver="ivp",
        )
        final_c = result.records[-1].state.air_temperature_k - 273.15
        self.assertGreater(final_c, 15.0)
        self.assertGreater(result.ledger.fuel_gas_kwh_m2, 0.0)

    def test_ivp_and_fixed_agree_within_tolerance(self):
        unit, state0 = self._setup()
        common = dict(
            input_schedule=_base_inputs,
            setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(19.0)),
            heating_actuator=_actuator(),
            initial_state=state0,
            start_s=0.0,
            stop_s=3 * 3600.0,
            dt_s=300.0,
        )
        fixed = simulate_forward(unit, solver="fixed", **common)
        ivp = simulate_forward(unit, solver="ivp", **common)
        fixed_c = fixed.records[-1].state.air_temperature_k
        ivp_c = ivp.records[-1].state.air_temperature_k
        # Same ZOH control + same physics: the two integrators track each other
        # closely but not identically. The residual is the expected difference
        # between a 300 s explicit-Euler step (fixed) and adaptive RK45 (ivp) over
        # 3 h of warm-up — broad agreement, not bit-identity.
        self.assertAlmostEqual(fixed_c, ivp_c, delta=1.5)
        self.assertAlmostEqual(
            fixed.ledger.fuel_gas_kwh_m2, ivp.ledger.fuel_gas_kwh_m2, delta=0.1
        )


if __name__ == "__main__":
    unittest.main()
