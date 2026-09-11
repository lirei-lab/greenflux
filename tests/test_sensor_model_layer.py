"""The sensor model layer: the error chain, its determinism, and what the plant sees.

Covers the design's test plan. The byte-identity guarantee is the one that protects every existing
result, so it is pinned against a hash computed from ``simulate_forward`` BEFORE the layer existed
(2026-09-11), on a scenario exercising all three control sites -- heating, ventilation and CO2
dosing -- rather than against a second call of the new code, which could only prove the new code
agrees with itself.
"""

import hashlib
import importlib.util
import math
import struct
import unittest

import numpy as np

from greenflux.constants import celsius_to_kelvin
from greenflux.control.climate_setpoint import (
    ConstantCO2Setpoint,
    ConstantHumiditySetpoint,
    ConstantVentilationSetpoint,
)
from greenflux.control.co2_actuator import CO2Actuator
from greenflux.control.heating_actuator import HeatingActuator
from greenflux.control.heating_setpoint import ConstantSetpoint
from greenflux.control.pi_controller import PIControllerParameters
from greenflux.control.ventilation_actuator import VentilationActuator
from greenflux.crop import StagedTomatoCropModel
from greenflux.equipment.co2 import CO2Tank
from greenflux.sensors.models import SensorModel, SensorState
from greenflux.sensors.seeding import SensorRNGBundle, channel_rng
from greenflux.sensors.suite import SensorSuite
from greenflux.simulators.forward import simulate_forward
from greenflux.systems.greenhouse_unit import (
    GreenhouseUnit,
    GreenhouseUnitInputs,
    GreenhouseUnitState,
)

HAS_SCIPY = importlib.util.find_spec("scipy") is not None

#: SHA-256 of the three-controller scenario below, computed with simulate_forward as it stood
#: before the sensor layer (commit 7b8c5b3's tree). IVP, because the fixed-step solver drives this
#: stiff, vented scenario to -1.9 C air -- a trajectory not worth pinning. IVP numerics can move
#: with a scipy upgrade: if this hash moves on such an upgrade alone, re-pin it and say why.
PRE_SENSOR_TRAJECTORY_SHA256 = "42ddb4ca36e2297e0fd7dafb7200e66fddb432fb9c7ab857ff2b95bf4ffc5f4b"


def _three_controller_run(**sensor_kwargs):
    unit = GreenhouseUnit()
    state0 = GreenhouseUnitState(
        air_temperature_k=celsius_to_kelvin(21.0),
        vapour_pressure_pa=1500.0,
        co2_mg_m3=700.0,
        crop=StagedTomatoCropModel().initial_state(),
    )

    def schedule(time_s, state):
        return GreenhouseUnitInputs(
            outside_temperature_k=celsius_to_kelvin(6.0),
            outside_relative_humidity_percent=70.0,
            global_radiation_w_m2=350.0,
        )

    return simulate_forward(
        unit,
        input_schedule=schedule,
        setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(18.0)),
        heating_actuator=HeatingActuator(
            rated_capacity_w_m2=300.0,
            controller=PIControllerParameters(proportional_gain=80.0, integral_gain=0.2, output_max=300.0),
        ),
        ventilation_actuator=VentilationActuator(
            temperature_controller=PIControllerParameters(proportional_gain=1.0, integral_gain=0.02, output_max=2.0),
            humidity_controller=PIControllerParameters(proportional_gain=0.1, integral_gain=0.0, output_max=2.0),
        ),
        ventilation_setpoint=ConstantVentilationSetpoint(temperature_k=celsius_to_kelvin(20.0)),
        humidity_setpoint=ConstantHumiditySetpoint(relative_humidity_percent=80.0),
        co2_actuator=CO2Actuator(
            controller=PIControllerParameters(proportional_gain=0.02, integral_gain=0.0, output_max=1.0),
            source=CO2Tank(capacity_mg_m2_s=1.0),
            ventilation_dose_reduction=1.0,
        ),
        co2_setpoint=ConstantCO2Setpoint(co2_ppm=900.0),
        initial_state=state0,
        start_s=0.0,
        stop_s=8 * 3600.0,
        dt_s=300.0,
        solver="ivp",
        **sensor_kwargs,
    )


def _trajectory_hash(result):
    digest = hashlib.sha256()
    for record in result.records:
        state, inputs = record.state, record.inputs
        digest.update(
            struct.pack(
                "<ddddddd",
                record.time_s,
                state.air_temperature_k,
                state.vapour_pressure_pa,
                state.co2_mg_m3,
                -1.0 if inputs is None else inputs.heating_power_w_m2,
                -1.0 if inputs is None else inputs.roof_opening,
                -1.0 if inputs is None else inputs.co2_injection_mg_m2_s,
            )
        )
    return digest.hexdigest()


HEATING_DT_S = 300.0


def _heating_only_run(**sensor_kwargs):
    """Cold, dark exterior, heating the only lever -- in a loop that actually regulates.

    The gains are the point of this fixture. At the proportional gain used elsewhere in the suite
    (80 W/m2/K) and a 300 s control interval, this loop does not regulate: it limit-cycles between
    roughly 16 and 31 C. It does so under the IVP solver as well, so the instability is the 300 s
    zero-order hold on a fast air node, not the integrator -- and it does so on the simulator as it
    stood before the sensor layer, so it is not introduced here. Measured 2026-09-11. A claim about
    where a biased controller settles means nothing on such a trajectory, so this uses gains an
    order of magnitude lower, starts at the setpoint, and runs long enough to settle.
    """

    unit = GreenhouseUnit()
    state0 = GreenhouseUnitState(
        air_temperature_k=celsius_to_kelvin(19.0),
        vapour_pressure_pa=1200.0,
        co2_mg_m3=700.0,
        crop=StagedTomatoCropModel().initial_state(),
    )
    return simulate_forward(
        unit,
        input_schedule=lambda time_s, state: GreenhouseUnitInputs(
            outside_temperature_k=celsius_to_kelvin(5.0), outside_relative_humidity_percent=80.0
        ),
        setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(19.0)),
        heating_actuator=HeatingActuator(
            rated_capacity_w_m2=300.0,
            controller=PIControllerParameters(proportional_gain=10.0, integral_gain=0.01, output_max=300.0),
        ),
        initial_state=state0,
        start_s=0.0,
        stop_s=16 * 3600.0,
        dt_s=HEATING_DT_S,
        solver="fixed",
        **sensor_kwargs,
    )


def _settled_air_temperature_k(result, hours=4.0):
    """Mean true air temperature over the final ``hours`` -- where the loop has settled."""

    count = int(hours * 3600.0 / HEATING_DT_S)
    temperatures = [record.state.air_temperature_k for record in result.records[-count:]]
    return sum(temperatures) / len(temperatures)


def _series(model, true_values, *, seed=None, dt_s=60.0):
    rng = None if seed is None else channel_rng(seed, model.channel)
    state, out = SensorState(), []
    for index, true_value in enumerate(true_values):
        reading = model.measure(true_value, state=state, elapsed_s=index * dt_s, dt_s=dt_s, rng=rng)
        out.append(reading)
        state = reading.state
    return out


# --- compatibility -------------------------------------------------------------------------------


@unittest.skipUnless(HAS_SCIPY, "scipy (greenflux[simulation]) is not installed")
class CompatibilityTest(unittest.TestCase):
    def test_no_suite_is_byte_identical_to_the_pre_sensor_simulator(self):
        self.assertEqual(_trajectory_hash(_three_controller_run()), PRE_SENSOR_TRAJECTORY_SHA256)

    def test_an_identity_monitor_suite_leaves_the_plant_byte_identical(self):
        suite = SensorSuite(
            air_temperature=SensorModel(channel="air_temperature_k"),
            vapour_pressure=SensorModel(channel="vapour_pressure_pa"),
            co2=SensorModel(channel="co2_mg_m3"),
        )
        result = _three_controller_run(sensor_suite=suite)
        self.assertEqual(_trajectory_hash(result), PRE_SENSOR_TRAJECTORY_SHA256)

    def test_a_noisy_monitor_suite_still_leaves_the_plant_byte_identical(self):
        suite = SensorSuite(
            air_temperature=SensorModel(channel="air_temperature_k", noise_sigma=0.5, bias=3.0),
            co2=SensorModel(channel="co2_mg_m3", dropout_probability=0.3, noise_sigma=40.0),
        )
        result = _three_controller_run(sensor_suite=suite, sensor_seed=11)
        self.assertEqual(_trajectory_hash(result), PRE_SENSOR_TRAJECTORY_SHA256)


# --- the chain -----------------------------------------------------------------------------------


class ErrorChainTest(unittest.TestCase):
    def test_a_default_model_is_the_identity_map(self):
        truth = [293.15, 294.0, 291.7, 300.2]
        for reading, true_value in zip(_series(SensorModel(channel="air_temperature_k"), truth), truth):
            self.assertEqual(reading.value, true_value)
            self.assertEqual(reading.error, 0.0)
            self.assertTrue(reading.valid)
            self.assertFalse(reading.frozen)

    def test_lag_is_the_exact_first_order_response(self):
        model = SensorModel(channel="air_temperature_k", time_constant_s=120.0)
        readings = _series(model, [290.0, 300.0, 300.0], dt_s=60.0)
        weight = 1.0 - math.exp(-60.0 / 120.0)
        self.assertEqual(readings[0].value, 290.0)  # starts in equilibrium
        self.assertAlmostEqual(readings[1].value, 290.0 + weight * 10.0)
        self.assertAlmostEqual(readings[2].value, readings[1].value + weight * (300.0 - readings[1].value))

    def test_lag_does_not_ring_when_the_step_exceeds_the_time_constant(self):
        model = SensorModel(channel="air_temperature_k", time_constant_s=10.0)
        readings = _series(model, [290.0, 300.0], dt_s=600.0)
        self.assertLessEqual(readings[1].value, 300.0)

    def test_gain_and_bias(self):
        model = SensorModel(channel="vapour_pressure_pa", gain=1.1, bias=-20.0)
        self.assertAlmostEqual(_series(model, [1000.0])[0].value, 1080.0)

    def test_drift_is_zero_before_onset_and_linear_after(self):
        model = SensorModel(channel="air_temperature_k", drift_per_hour=0.5, drift_onset_hour=1.0)
        truth = [290.0] * 5
        readings = _series(model, truth, dt_s=1800.0)  # 0, 0.5, 1.0, 1.5, 2.0 h
        self.assertEqual([r.value for r in readings[:3]], [290.0, 290.0, 290.0])
        self.assertAlmostEqual(readings[3].value, 290.25)
        self.assertAlmostEqual(readings[4].value, 290.5)

    def test_noise_draws_from_the_channel_stream(self):
        model = SensorModel(channel="co2_mg_m3", noise_sigma=25.0)
        reading = _series(model, [800.0], seed=3)[0]
        expected = 800.0 + float(channel_rng(3, "co2_mg_m3").normal(0.0, 25.0))
        self.assertEqual(reading.value, expected)

    def test_quantization(self):
        model = SensorModel(channel="air_temperature_k", resolution=0.5)
        self.assertEqual(_series(model, [293.37])[0].value, 293.5)

    def test_range_clips(self):
        model = SensorModel(channel="co2_mg_m3", range_min=0.0, range_max=2000.0)
        self.assertEqual([r.value for r in _series(model, [-5.0, 3000.0])], [0.0, 2000.0])

    def test_bias_is_applied_before_quantization(self):
        model = SensorModel(channel="air_temperature_k", bias=0.03, resolution=0.1)
        value = _series(model, [293.04])[0].value
        self.assertAlmostEqual(value, 293.1)  # bias then quantize: 293.07 -> 293.1
        self.assertNotAlmostEqual(value, 293.03)  # quantize then bias would give 293.0 + 0.03

    def test_dropout_holds_the_last_valid_value_and_flags_it(self):
        model = SensorModel(channel="air_temperature_k", dropout_probability=0.5)
        truth = [290.0 + index for index in range(40)]
        readings = _series(model, truth, seed=5)
        self.assertTrue(any(not r.valid for r in readings[1:]), "seed produced no dropout")
        last_valid = None
        for reading, true_value in zip(readings, truth):
            if reading.valid:
                last_valid = reading.value
                self.assertEqual(reading.value, true_value)
            elif last_valid is not None:
                self.assertEqual(reading.value, last_valid)
                self.assertEqual(reading.error, last_valid - true_value)

    def test_a_frozen_sensor_keeps_reporting_its_last_value(self):
        model = SensorModel(channel="air_temperature_k", freeze_onset_hour=1.0)
        truth = [290.0, 291.0, 292.0, 293.0]
        readings = _series(model, truth, dt_s=1800.0)  # 0, 0.5, 1.0, 1.5 h
        self.assertEqual([r.value for r in readings], [290.0, 291.0, 291.0, 291.0])
        self.assertEqual([r.frozen for r in readings], [False, False, True, True])
        self.assertTrue(all(r.valid for r in readings))


# --- determinism ---------------------------------------------------------------------------------


class DeterminismTest(unittest.TestCase):
    def _noisy(self):
        return SensorModel(channel="air_temperature_k", noise_sigma=0.4, dropout_probability=0.2)

    def test_the_same_seed_gives_the_same_series(self):
        truth = [293.0] * 50
        a = [r.value for r in _series(self._noisy(), truth, seed=9)]
        b = [r.value for r in _series(self._noisy(), truth, seed=9)]
        self.assertEqual(a, b)
        c = [r.value for r in _series(self._noisy(), truth, seed=10)]
        self.assertNotEqual(a, c)

    def test_adding_a_sensor_does_not_change_another_channels_stream(self):
        state = GreenhouseUnitState(
            air_temperature_k=293.0, vapour_pressure_pa=1500.0, co2_mg_m3=800.0,
            crop=StagedTomatoCropModel().initial_state(),
        )
        alone = SensorSuite(air_temperature=self._noisy())
        together = SensorSuite(
            air_temperature=self._noisy(), co2=SensorModel(channel="co2_mg_m3", noise_sigma=30.0)
        )

        def air_series(suite):
            bundle = SensorRNGBundle.from_seed(21, suite.channels())
            sensor_state, values = suite.initial_state(), []
            for index in range(30):
                sample = suite.measure(state, sensor_state=sensor_state, elapsed_s=index * 60.0, dt_s=60.0, rng_bundle=bundle)
                values.append(sample.air_temperature.value)
                sensor_state = sample.sensor_state()
            return values

        self.assertEqual(air_series(alone), air_series(together))

    def test_a_deterministic_model_never_advances_its_generator(self):
        rng = channel_rng(4, "air_temperature_k")
        before = rng.bit_generator.state
        model = SensorModel(channel="air_temperature_k", time_constant_s=60.0, bias=0.2, resolution=0.1)
        state = SensorState()
        for index in range(20):
            state = model.measure(293.0, state=state, elapsed_s=index * 60.0, dt_s=60.0, rng=rng).state
        self.assertEqual(rng.bit_generator.state, before)

    def test_a_deterministic_suite_needs_no_seed(self):
        suite = SensorSuite(air_temperature=SensorModel(channel="air_temperature_k", bias=0.5))
        _heating_only_run(sensor_suite=suite)  # must not raise


# --- the plant -----------------------------------------------------------------------------------


class RoleTest(unittest.TestCase):
    def _suite(self, role):
        return SensorSuite(air_temperature=SensorModel(channel="air_temperature_k", role=role, bias=1.5))

    def test_a_monitor_sensor_leaves_the_plant_exactly_as_it_was(self):
        baseline = [r.state.air_temperature_k for r in _heating_only_run().records]
        monitor = [r.state.air_temperature_k for r in _heating_only_run(sensor_suite=self._suite("monitor")).records]
        self.assertEqual(monitor, baseline)

    def test_a_control_sensor_settles_the_true_temperature_one_bias_below_the_setpoint(self):
        baseline = _settled_air_temperature_k(_heating_only_run())
        control = _settled_air_temperature_k(_heating_only_run(sensor_suite=self._suite("control")))
        # the loop genuinely regulates: without a sensor error it holds the setpoint
        self.assertAlmostEqual(baseline, celsius_to_kelvin(19.0), places=2)
        # integral action drives the READING to the setpoint, so a sensor reading 1.5 K warm
        # leaves the house 1.5 K cold -- the textbook steady-state offset, reproduced exactly
        self.assertAlmostEqual(control, baseline - 1.5, places=2)

    def test_the_measurement_travels_on_the_record_it_controlled(self):
        result = _heating_only_run(sensor_suite=self._suite("control"))
        self.assertIsNone(result.records[0].measurement)
        for previous, record in zip(result.records, result.records[1:]):
            reading = record.measurement.air_temperature
            # taken at the start of the interval, on the state that interval started from
            self.assertEqual(reading.true_value, previous.state.air_temperature_k)
            self.assertAlmostEqual(reading.error, 1.5)


# --- validation ----------------------------------------------------------------------------------


class ValidationTest(unittest.TestCase):
    def test_a_stochastic_suite_without_a_seed_is_rejected(self):
        suite = SensorSuite(air_temperature=SensorModel(channel="air_temperature_k", noise_sigma=0.1))
        with self.assertRaisesRegex(ValueError, "sensor_seed"):
            _heating_only_run(sensor_suite=suite)

    def test_a_sensor_in_the_wrong_slot_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "must measure"):
            SensorSuite(air_temperature=SensorModel(channel="co2_mg_m3")).validate()

    def test_bad_parameters_are_rejected(self):
        for kwargs, message in (
            ({"channel": "leaf_temperature_k"}, "channel"),
            ({"channel": "co2_mg_m3", "role": "actuator"}, "role"),
            ({"channel": "co2_mg_m3", "noise_sigma": -1.0}, "non-negative"),
            ({"channel": "co2_mg_m3", "dropout_probability": 1.0}, r"\[0, 1\)"),
            ({"channel": "co2_mg_m3", "range_min": 10.0, "range_max": 5.0}, "range_min"),
            ({"channel": "co2_mg_m3", "gain": math.inf}, "finite"),
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaisesRegex(ValueError, message):
                    SensorModel(**kwargs).validate()

    def test_a_negative_seed_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "non-negative"):
            channel_rng(-1, "co2_mg_m3")

    def test_the_bundle_hands_out_one_generator_per_declared_channel(self):
        bundle = SensorRNGBundle.from_seed(1, ("air_temperature_k", "co2_mg_m3"))
        self.assertIsInstance(bundle.for_channel("air_temperature_k"), np.random.Generator)
        self.assertIsNone(bundle.for_channel("vapour_pressure_pa"))


if __name__ == "__main__":
    unittest.main()
