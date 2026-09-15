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
            proportional_gain=80.0,
            integral_gain=0.2,
            output_max=rated,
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
        self.assertGreater(result.ledger.heating_hours_at_capacity, 0.0)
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


class ForwardVentilationTest(unittest.TestCase):
    def _setup(self, start_c):
        unit = GreenhouseUnit()
        state0 = GreenhouseUnitState(
            air_temperature_k=celsius_to_kelvin(start_c),
            vapour_pressure_pa=1500.0,
            co2_mg_m3=700.0,
            crop=StagedTomatoCropModel().initial_state(),
        )
        return unit, state0

    def _vent(self, rated_fan=5.0):
        from greenflux.control import PIControllerParameters, VentilationActuator

        return VentilationActuator(
            temperature_controller=PIControllerParameters(
                proportional_gain=1.0, integral_gain=0.02, output_max=2.0
            ),
            humidity_controller=PIControllerParameters(
                proportional_gain=0.1, integral_gain=0.0, output_max=2.0
            ),
            forced_ventilation_flow_m3_s=rated_fan,
            fan_specific_power_w_per_m3_s=600.0,
        )

    def _warm_outside_schedule(self, outside_c):
        def sched(time_s, state):
            return GreenhouseUnitInputs(
                outside_temperature_k=celsius_to_kelvin(outside_c),
                outside_relative_humidity_percent=50.0,
                global_radiation_w_m2=0.0,
            )

        return sched

    def test_ventilation_cools_toward_setpoint(self):
        from greenflux.control import (
            ConstantHumiditySetpoint,
            ConstantVentilationSetpoint,
        )

        unit, state0 = self._setup(start_c=30.0)  # hot inside
        result = simulate_forward(
            unit,
            input_schedule=self._warm_outside_schedule(15.0),  # cool outside
            setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(18.0)),
            heating_actuator=_actuator(),
            ventilation_actuator=self._vent(),
            ventilation_setpoint=ConstantVentilationSetpoint(temperature_k=celsius_to_kelvin(24.0)),
            humidity_setpoint=ConstantHumiditySetpoint(relative_humidity_percent=85.0),
            initial_state=state0,
            start_s=0.0,
            stop_s=4 * 3600.0,
            dt_s=300.0,
            solver="ivp",  # ventilation cooling is stiff; the adaptive solver is required
        )
        final_c = result.records[-1].state.air_temperature_k - 273.15
        self.assertLess(final_c, 26.0)  # cooled toward the 24 C ventilation setpoint
        self.assertGreater(result.ledger.ventilation_open_hours, 0.0)

    def test_ventilation_actuator_requires_setpoints(self):
        unit, state0 = self._setup(start_c=25.0)
        with self.assertRaises(ValueError):
            simulate_forward(
                unit,
                input_schedule=self._warm_outside_schedule(15.0),
                setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(18.0)),
                heating_actuator=_actuator(),
                ventilation_actuator=self._vent(),  # no setpoints given
                initial_state=state0,
                start_s=0.0,
                stop_s=600.0,
                dt_s=300.0,
                solver="fixed",
            )

    def test_ventilation_none_matches_heating_only(self):
        unit, state0 = self._setup(start_c=12.0)
        common = dict(
            input_schedule=_base_inputs,
            setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(19.0)),
            heating_actuator=_actuator(),
            initial_state=state0,
            start_s=0.0,
            stop_s=3600.0,
            dt_s=300.0,
            solver="fixed",
        )
        with_none = simulate_forward(unit, ventilation_actuator=None, **common)
        without = simulate_forward(unit, **common)
        self.assertEqual(
            [r.state.air_temperature_k for r in with_none.records],
            [r.state.air_temperature_k for r in without.records],
        )


class ForwardCO2Test(unittest.TestCase):
    def _setup(self):
        unit = GreenhouseUnit()
        state0 = GreenhouseUnitState(
            air_temperature_k=celsius_to_kelvin(20.0),
            vapour_pressure_pa=1500.0,
            co2_mg_m3=735.0,  # ~400 ppm
            crop=StagedTomatoCropModel().initial_state(),
        )
        return unit, state0

    def _co2(self):
        from greenflux.control import CO2Actuator, PIControllerParameters
        from greenflux.equipment.co2 import CO2Tank

        return CO2Actuator(
            controller=PIControllerParameters(
                proportional_gain=0.02, integral_gain=0.0, output_max=1.0
            ),
            source=CO2Tank(capacity_mg_m2_s=1.0),
            ventilation_dose_reduction=1.0,
        )

    def _sched(self, time_s, state):
        return GreenhouseUnitInputs(
            outside_temperature_k=celsius_to_kelvin(10.0),
            outside_relative_humidity_percent=70.0,
        )

    def test_dosing_raises_co2_and_ledger(self):
        from greenflux.control import ConstantCO2Setpoint

        unit, state0 = self._setup()
        result = simulate_forward(
            unit,
            input_schedule=self._sched,
            setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(19.0)),
            heating_actuator=_actuator(),
            co2_actuator=self._co2(),
            co2_setpoint=ConstantCO2Setpoint(co2_ppm=800.0),
            initial_state=state0,
            start_s=0.0,
            stop_s=3600.0,
            dt_s=300.0,
            solver="fixed",
        )
        first = result.records[0].state.co2_mg_m3
        last = result.records[-1].state.co2_mg_m3
        self.assertGreater(last, first)  # dosing raised CO2
        self.assertGreater(result.ledger.co2_dosed_kg_m2, 0.0)

    def test_co2_actuator_requires_setpoint(self):
        unit, state0 = self._setup()
        with self.assertRaises(ValueError):
            simulate_forward(
                unit,
                input_schedule=self._sched,
                setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(19.0)),
                heating_actuator=_actuator(),
                co2_actuator=self._co2(),  # no co2_setpoint
                initial_state=state0,
                start_s=0.0,
                stop_s=600.0,
                dt_s=300.0,
                solver="fixed",
            )

    def test_co2_none_matches_prior(self):
        unit, state0 = self._setup()
        common = dict(
            input_schedule=self._sched,
            setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(19.0)),
            heating_actuator=_actuator(),
            initial_state=state0,
            start_s=0.0,
            stop_s=1800.0,
            dt_s=300.0,
            solver="fixed",
        )
        a = simulate_forward(unit, co2_actuator=None, **common)
        b = simulate_forward(unit, **common)
        self.assertEqual(
            [r.state.co2_mg_m3 for r in a.records],
            [r.state.co2_mg_m3 for r in b.records],
        )


class ForwardRecordInputsTest(unittest.TestCase):
    def test_records_carry_inputs(self):
        unit = GreenhouseUnit()
        state0 = GreenhouseUnitState(
            air_temperature_k=celsius_to_kelvin(12.0),
            vapour_pressure_pa=1200.0,
            co2_mg_m3=700.0,
            crop=StagedTomatoCropModel().initial_state(),
        )
        result = simulate_forward(
            unit,
            input_schedule=_base_inputs,
            setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(19.0)),
            heating_actuator=_actuator(),
            initial_state=state0,
            start_s=0.0,
            stop_s=900.0,
            dt_s=300.0,
            solver="fixed",
        )
        self.assertIsNone(result.records[0].inputs)  # initial record
        self.assertIsNotNone(result.records[1].inputs)
        self.assertAlmostEqual(
            result.records[1].inputs.heating_power_w_m2,
            result.records[1].actuator.delivered_heat_w_m2,
        )


class ForwardControlIntervalTest(unittest.TestCase):
    """``control_dt_s``: controllers acting faster than the physics is recorded.

    The single-step loop holds each command for a whole recording step. At a proportional gain of
    80 W/m2/K and 300 s that limit-cycles on the bare unit instead of regulating -- measured
    2026-09-11, under IVP as well, and on the shipped forward configuration too. These tests assert
    REGULATION QUALITY (step-to-step variability and where the loop settles), never a final value:
    an oscillating trajectory ends at a plausible temperature as easily as a regulating one.
    """

    DT_S = 300.0

    def _run(self, **kwargs):
        unit = GreenhouseUnit()
        state0 = GreenhouseUnitState(
            air_temperature_k=celsius_to_kelvin(19.0),
            vapour_pressure_pa=1200.0,
            co2_mg_m3=700.0,
            crop=StagedTomatoCropModel().initial_state(),
        )
        return simulate_forward(
            unit,
            input_schedule=_base_inputs,
            setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(19.0)),
            heating_actuator=_actuator(),
            initial_state=state0,
            start_s=0.0,
            stop_s=16 * 3600.0,
            dt_s=self.DT_S,
            solver="fixed",
            **kwargs,
        )

    @staticmethod
    def _variability(result, hours=4.0, dt_s=300.0):
        """Step-to-step stdev of air temperature, and its mean, over the final ``hours``."""

        count = int(hours * 3600.0 / dt_s)
        temps = [r.state.air_temperature_k for r in result.records[-count:]]
        steps = [b - a for a, b in zip(temps, temps[1:])]
        mean_step = sum(steps) / len(steps)
        spread = (sum((x - mean_step) ** 2 for x in steps) / len(steps)) ** 0.5
        return spread, sum(temps) / len(temps)

    def test_without_the_option_the_loop_is_unchanged(self):
        baseline = self._run()
        explicit = self._run(control_dt_s=None)
        one_interval = self._run(control_dt_s=self.DT_S)
        for other in (explicit, one_interval):
            self.assertEqual(
                [r.state.air_temperature_k for r in other.records],
                [r.state.air_temperature_k for r in baseline.records],
            )
            self.assertEqual(other.ledger, baseline.ledger)

    def test_sub_stepped_control_regulates_where_the_single_step_loop_limit_cycles(self):
        single_spread, _ = self._variability(self._run())
        spread, mean_k = self._variability(self._run(control_dt_s=30.0))
        # the control arm: this scenario really does exercise the defect
        self.assertGreater(single_spread, 1.0)
        self.assertLess(spread, 0.05)
        self.assertAlmostEqual(mean_k, celsius_to_kelvin(19.0), delta=0.1)

    def test_records_stay_on_the_recording_grid(self):
        result = self._run(control_dt_s=30.0)
        self.assertEqual(len(result.records), len(self._run().records))
        for record in result.records:
            self.assertAlmostEqual(record.time_s % self.DT_S, 0.0)

    def test_recorded_heat_integrates_to_the_ledger(self):
        result = self._run(control_dt_s=30.0)
        recorded_kwh = sum(
            r.actuator.delivered_heat_w_m2 * self.DT_S / 3600.0 / 1000.0 for r in result.records[1:]
        )
        self.assertAlmostEqual(recorded_kwh, result.ledger.heat_delivered_kwh_m2, places=9)
        self.assertEqual(
            [r.inputs.heating_power_w_m2 for r in result.records[1:]],
            [r.actuator.delivered_heat_w_m2 for r in result.records[1:]],
        )

    def test_an_invalid_control_interval_is_rejected(self):
        for bad in (0.0, -30.0, self.DT_S + 1.0):
            with self.subTest(control_dt_s=bad):
                with self.assertRaisesRegex(ValueError, "control_dt_s"):
                    self._run(control_dt_s=bad)


if __name__ == "__main__":
    unittest.main()
