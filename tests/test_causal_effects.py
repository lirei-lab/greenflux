"""Graph-based effect estimation through DoWhy.

Tested first where the truth is known -- a synthetic frame with a planted effect and a planted
confounder -- and only then on a real closed-loop simulation, where the truth is not known and the
test can only check that the machinery runs and the sign is physical.
"""

import importlib.util
import math
import subprocess
import sys
import unittest
import warnings
from unittest import mock

from greenflux.analysis.causal_effects import (
    CO2_DOSING_QUESTION,
    DEFAULT_REFUTERS,
    CausalQuestion,
    estimate_effect,
)

HAS_DOWHY = importlib.util.find_spec("dowhy") is not None
HAS_PANDAS = importlib.util.find_spec("pandas") is not None
HAS_SCIPY = importlib.util.find_spec("scipy") is not None

PLANTED = CausalQuestion(
    name="planted", treatment="t", outcome="y", edges=(("w", "t"), ("w", "y"), ("t", "y"))
)
TRUE_EFFECT = 2.0


def _synthetic(n=3000, seed=0):
    import numpy as np
    import pandas as pd

    rng = np.random.default_rng(seed)
    w = rng.normal(size=n)  # confounder
    t = 0.8 * w + rng.normal(size=n)  # treatment, partly driven by the confounder
    y = TRUE_EFFECT * t + 1.5 * w + rng.normal(size=n)
    frame = pd.DataFrame({"w": w, "t": t, "y": y})
    frame.attrs["causal_roles"] = {"w": "confounder", "t": "treatment", "y": "outcome"}
    frame.attrs["observable_in_field"] = {"w": False, "t": True, "y": True}
    return frame


class CausalQuestionValidationTest(unittest.TestCase):
    def test_the_shipped_co2_question_is_valid(self):
        CO2_DOSING_QUESTION.validate()

    def test_a_cycle_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "cycle"):
            CausalQuestion(name="q", treatment="t", outcome="y", edges=(("t", "y"), ("y", "t"))).validate()

    def test_the_treatment_must_be_in_the_graph(self):
        with self.assertRaisesRegex(ValueError, "treatment"):
            CausalQuestion(name="q", treatment="z", outcome="y", edges=(("t", "y"),)).validate()

    def test_treatment_and_outcome_must_differ(self):
        with self.assertRaisesRegex(ValueError, "differ"):
            CausalQuestion(name="q", treatment="t", outcome="t", edges=(("t", "y"),)).validate()

    def test_a_self_edge_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "invalid edge"):
            CausalQuestion(name="q", treatment="t", outcome="y", edges=(("t", "t"), ("t", "y"))).validate()


class CoreImportIsolationTest(unittest.TestCase):
    def test_the_core_package_never_imports_dowhy(self):
        code = (
            "import sys, greenflux, greenflux.analysis.causal_schema, "
            "greenflux.analysis.causal_effects, greenflux.simulators.forward; "
            "print('dowhy' in sys.modules)"
        )
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
        self.assertEqual(out.stdout.strip(), "False")


@unittest.skipUnless(HAS_PANDAS, "pandas (greenflux[data]) is not installed")
class MissingDoWhyTest(unittest.TestCase):
    def test_the_install_hint_names_the_extra(self):
        with mock.patch.dict(sys.modules, {"dowhy": None}):
            with self.assertRaisesRegex(ImportError, r"greenflux\[causal\]"):
                estimate_effect(_synthetic(n=50), PLANTED)


@unittest.skipUnless(HAS_DOWHY and HAS_PANDAS, "DoWhy (greenflux[causal]) is not installed")
class PlantedEffectTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.frame = _synthetic()
        cls.estimate = estimate_effect(cls.frame, PLANTED, num_simulations=20)

    def test_the_planted_effect_is_recovered(self):
        self.assertAlmostEqual(self.estimate.value, TRUE_EFFECT, delta=0.1)

    def test_the_adjustment_set_is_the_one_the_graph_implies(self):
        self.assertEqual(self.estimate.adjustment_set, ("w",))

    def test_every_refutation_ran_and_passed_on_the_correct_graph(self):
        self.assertEqual([r.method for r in self.estimate.refutations], list(DEFAULT_REFUTERS))
        for refutation in self.estimate.refutations:
            self.assertIsNotNone(refutation.p_value, msg=refutation.method)
            self.assertIs(refutation.passed, True, msg=refutation.method)
        self.assertTrue(self.estimate.robust)

    def test_a_graph_that_omits_the_confounder_gives_a_biased_answer(self):
        # the same data, a graph that forgets w: the estimate is the naive, confounded slope
        naive = CausalQuestion(name="naive", treatment="t", outcome="y", edges=(("t", "y"),))
        biased = estimate_effect(self.frame, naive, refuters=(), num_simulations=20)
        self.assertGreater(biased.value, TRUE_EFFECT + 0.4)

    def test_nodes_a_greenhouse_cannot_measure_are_reported(self):
        self.assertEqual(self.estimate.unobservable_in_field, ("w",))

    def test_incomplete_rows_are_dropped_and_counted(self):
        frame = self.frame.copy()
        frame.attrs = dict(self.frame.attrs)
        frame.loc[0, "w"] = math.nan
        estimate = estimate_effect(frame, PLANTED, refuters=())
        self.assertEqual(estimate.n_rows_dropped, 1)
        self.assertEqual(estimate.n_rows, len(frame) - 1)

    def test_a_frame_declaring_the_treatment_an_outcome_is_rejected(self):
        frame = self.frame.copy()
        frame.attrs = {"causal_roles": {"w": "confounder", "t": "outcome", "y": "outcome"}}
        with self.assertRaisesRegex(ValueError, "declares 't' a outcome"):
            estimate_effect(frame, PLANTED)

    def test_a_missing_column_is_rejected(self):
        question = CausalQuestion(name="q", treatment="t", outcome="y", edges=(("absent", "y"), ("t", "y")))
        with self.assertRaisesRegex(ValueError, "absent"):
            estimate_effect(self.frame, question)

    def test_an_unknown_refuter_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "unknown refuters"):
            estimate_effect(self.frame, PLANTED, refuters=("bootstrap_everything",))


@unittest.skipUnless(HAS_DOWHY and HAS_PANDAS, "DoWhy (greenflux[causal]) is not installed")
class DegenerateDesignTest(unittest.TestCase):
    """Designs that let a regression return a confident number which means nothing."""

    def test_a_constant_variable_is_set_aside_recorded_and_left_out_of_the_regression(self):
        frame = _synthetic()
        frame["c"] = 5.0
        question = CausalQuestion(
            name="with_constant",
            treatment="t",
            outcome="y",
            edges=(("w", "t"), ("w", "y"), ("c", "t"), ("c", "y"), ("t", "y")),
        )
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            estimate = estimate_effect(frame, question, refuters=())
        self.assertEqual(estimate.constant_nodes, ("c",))
        self.assertNotIn("c", estimate.adjustment_set)
        self.assertAlmostEqual(estimate.value, TRUE_EFFECT, delta=0.1)
        self.assertFalse([w for w in caught if "rank-deficient" in str(w.message)])

    def test_a_treatment_its_adjusters_determine_is_refused_not_estimated(self):
        frame = _synthetic()
        frame["t"] = 0.8 * frame["w"] + 1.0  # no variation of its own
        frame["y"] = TRUE_EFFECT * frame["t"] + 1.5 * frame["w"]
        with self.assertRaisesRegex(ValueError, "no variation of its own"):
            estimate_effect(frame, PLANTED, refuters=())

    def test_a_constant_treatment_is_refused(self):
        frame = _synthetic()
        frame["t"] = 1.0
        with self.assertRaisesRegex(ValueError, "never varies"):
            estimate_effect(frame, PLANTED, refuters=())

    def test_the_treatments_own_share_of_variation_is_reported(self):
        estimate = estimate_effect(_synthetic(), PLANTED, refuters=())
        # t = 0.8 w + e with var(w) = var(e) = 1: the unexplained share is 1 / sqrt(1.64)
        self.assertAlmostEqual(estimate.treatment_independent_variation, 1.0 / math.sqrt(1.64), delta=0.03)


@unittest.skipUnless(HAS_DOWHY and HAS_PANDAS and HAS_SCIPY, "needs greenflux[causal], [data] and [simulation]")
class ClosedLoopCO2DosingTest(unittest.TestCase):
    """The shipped CO2 question on real closed-loop runs, scored against the plant's own truth.

    The truth is the plant's response of end-of-interval CO2 to the dose, by finite difference on the
    simulator itself -- about 74 mg/m3 per mg/m2/s here. Three designs, measured 2026-09-15:

    * a SATURATED dosing controller makes the dose a linear function of vent opening, so it has no
      variation of its own (unexplained share ~1e-14). An earlier version of this test estimated it
      anyway, asserted the result was positive, and passed: the number was a pseudo-inverse artefact.
      It must be refused.
    * a REGULATING controller with no sensor noise passes the linear check -- its dose is a NONLINEAR
      function of what it reads -- and every refutation passes. The estimate is about half the truth.
      ``robust`` means stable given the graph, not right, and this design is the evidence.
    * the same loop reading a CONTROL-role CO2 sensor with 60 mg/m3 of noise has exogenous variation,
      and the estimate lands within about 12 % of the truth.

    The ratio bounds were set after those numbers were seen. The runs are seeded and deterministic and
    the bounds keep a margin, but an estimate drifting toward a bound should be re-examined, not
    re-tuned.
    """

    @staticmethod
    def _run(*, capacity, gain, setpoint_ppm, noise_mg_m3=0.0, heating_gains=(10.0, 0.01), control_dt_s=None):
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
        from greenflux.sensors.models import SensorModel
        from greenflux.sensors.suite import SensorSuite
        from greenflux.simulators.forward import simulate_forward
        from greenflux.systems.greenhouse_unit import (
            GreenhouseUnit,
            GreenhouseUnitInputs,
            GreenhouseUnitState,
        )

        def schedule(time_s, state):
            daylight = max(0.0, math.sin(math.pi * (time_s % 86400.0) / 86400.0))
            return GreenhouseUnitInputs(
                outside_temperature_k=celsius_to_kelvin(8.0),
                outside_relative_humidity_percent=70.0,
                global_radiation_w_m2=500.0 * daylight,
            )

        sensors = {}
        if noise_mg_m3:
            sensors = {
                "sensor_suite": SensorSuite(
                    co2=SensorModel(channel="co2_mg_m3", role="control", noise_sigma=noise_mg_m3)
                ),
                "sensor_seed": 7,
            }
        unit = GreenhouseUnit()
        result = simulate_forward(
            unit,
            input_schedule=schedule,
            setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(18.0)),
            heating_actuator=HeatingActuator(
                rated_capacity_w_m2=300.0,
                controller=PIControllerParameters(
                    proportional_gain=heating_gains[0], integral_gain=heating_gains[1], output_max=300.0
                ),
            ),
            ventilation_actuator=VentilationActuator(
                temperature_controller=PIControllerParameters(proportional_gain=1.0, integral_gain=0.02, output_max=2.0),
                humidity_controller=PIControllerParameters(proportional_gain=0.1, integral_gain=0.0, output_max=2.0),
            ),
            ventilation_setpoint=ConstantVentilationSetpoint(temperature_k=celsius_to_kelvin(22.0)),
            humidity_setpoint=ConstantHumiditySetpoint(relative_humidity_percent=85.0),
            co2_actuator=CO2Actuator(
                controller=PIControllerParameters(proportional_gain=gain, integral_gain=0.0, output_max=1.0),
                source=CO2Tank(capacity_mg_m2_s=capacity),
                ventilation_dose_reduction=1.0,
            ),
            co2_setpoint=ConstantCO2Setpoint(co2_ppm=setpoint_ppm),
            initial_state=GreenhouseUnitState(
                air_temperature_k=celsius_to_kelvin(18.0),
                vapour_pressure_pa=1300.0,
                co2_mg_m3=700.0,
                crop=StagedTomatoCropModel().initial_state(),
            ),
            start_s=0.0,
            stop_s=24 * 3600.0,
            dt_s=300.0,
            solver="ivp",
            control_dt_s=control_dt_s,
            **sensors,
        )
        return unit, result

    @staticmethod
    def _truth(unit, result, delta=0.01):
        """Mean finite-difference response of end-of-interval CO2 to the interval's dose."""

        from dataclasses import replace

        from greenflux.simulators.forward import _advance_state

        responses = []
        for index in range(12, len(result.records), 24):
            previous, record = result.records[index - 1], result.records[index]
            dose = record.inputs.co2_injection_mg_m2_s
            ends = [
                _advance_state(
                    unit,
                    previous.state,
                    replace(record.inputs, co2_injection_mg_m2_s=dose + step),
                    dt_s=300.0,
                    time_s=previous.time_s,
                    solver="ivp",
                    ivp_options=None,
                ).co2_mg_m3
                for step in (0.0, delta)
            ]
            responses.append((ends[1] - ends[0]) / delta)
        return sum(responses) / len(responses)

    @classmethod
    def setUpClass(cls):
        from greenflux.analysis.causal_schema import causal_frame

        cls.causal_frame = staticmethod(causal_frame)
        _, cls.saturated = cls._run(
            capacity=1.0, gain=0.02, setpoint_ppm=900.0, heating_gains=(80.0, 0.2), control_dt_s=60.0
        )
        unit, noiseless = cls._run(capacity=3.0, gain=0.005, setpoint_ppm=600.0)
        cls.noiseless_truth = cls._truth(unit, noiseless)
        cls.noiseless = estimate_effect(causal_frame(noiseless), CO2_DOSING_QUESTION, num_simulations=10)
        unit, noisy = cls._run(capacity=3.0, gain=0.005, setpoint_ppm=600.0, noise_mg_m3=60.0)
        cls.noisy_records = len(noisy.records)
        cls.noisy_truth = cls._truth(unit, noisy)
        cls.noisy = estimate_effect(causal_frame(noisy), CO2_DOSING_QUESTION, num_simulations=10)

    def test_a_saturated_dosing_controller_is_refused(self):
        with self.assertRaisesRegex(ValueError, "no variation of its own"):
            estimate_effect(self.causal_frame(self.saturated), CO2_DOSING_QUESTION, refuters=())

    def test_the_plant_truth_has_a_physical_scale(self):
        # dose held for 300 s over a few metres of air column, less what the vents exchange
        self.assertTrue(60.0 < self.noiseless_truth < 90.0, msg=self.noiseless_truth)

    def test_without_exogenous_variation_the_estimate_is_wrong_yet_looks_robust(self):
        self.assertTrue(self.noiseless.robust)
        self.assertLess(self.noiseless.value / self.noiseless_truth, 0.7)

    def test_control_sensor_noise_brings_the_estimate_near_the_truth(self):
        ratio = self.noisy.value / self.noisy_truth
        self.assertTrue(0.75 < ratio < 1.25, msg=f"estimate/truth = {ratio:.3f}")
        self.assertTrue(self.noisy.robust)

    def test_noise_is_what_gives_the_dose_variation_of_its_own(self):
        self.assertGreater(
            self.noisy.treatment_independent_variation, 2.0 * self.noiseless.treatment_independent_variation
        )

    def test_the_adjustment_set_comes_from_the_declared_graph(self):
        self.assertIn("previous_co2_mg_m3", self.noisy.adjustment_set)
        self.assertLessEqual(set(self.noisy.adjustment_set), set(CO2_DOSING_QUESTION.nodes()))
        self.assertEqual(self.noisy.constant_nodes, ("outside_co2_mg_m3",))

    def test_only_the_lag_less_first_row_is_dropped(self):
        self.assertEqual(self.noisy.n_rows_dropped, 1)
        self.assertEqual(self.noisy.n_rows, self.noisy_records - 1)

    def test_the_co2_question_uses_only_field_observable_variables(self):
        self.assertEqual(self.noisy.unobservable_in_field, ())


if __name__ == "__main__":
    unittest.main()
