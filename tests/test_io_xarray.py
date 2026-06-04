import importlib.util
import math
import unittest
from dataclasses import dataclass

from greenflux.equipment import EnvelopeBoundaryHeatLoss
from greenflux.io import records_to_dataset, vector_result_to_dataset
from greenflux.simulators import simulate_fixed_step
from greenflux.simulators.scipy import ScipyIVPResult


class _Step:
    def __init__(self, state):
        self.state = state


@dataclass(frozen=True)
class _Fluxes:
    envelope_boundary_losses: tuple[EnvelopeBoundaryHeatLoss, ...]


class _FluxStep:
    def __init__(self, state):
        self.state = state
        self.fluxes = _Fluxes(
            envelope_boundary_losses=(
                EnvelopeBoundaryHeatLoss(
                    name="Roof cover",
                    heat_loss_w=120.0,
                    heat_loss_w_m2=1.2,
                    conductance_w_k=12.0,
                    outdoor_exposure_fraction=1.0,
                ),
            )
        )


class XarrayExportTest(unittest.TestCase):
    def test_records_to_dataset_handles_optional_dependency(self):
        result = simulate_fixed_step(
            lambda state, _inputs, dt_s, _time_s: _Step(state + dt_s),
            initial_state=0.0,
            input_schedule=lambda _time_s, _state: 1.0,
            start_s=0.0,
            stop_s=2.0,
            dt_s=1.0,
        )

        if importlib.util.find_spec("xarray") is None:
            with self.assertRaisesRegex(ModuleNotFoundError, "greenflux\\[data\\]"):
                records_to_dataset(result)
            return

        dataset = records_to_dataset(result)
        self.assertEqual(tuple(dataset.coords["time"].values), (0.0, 1.0, 2.0))
        self.assertEqual(tuple(dataset["state"].values), (0.0, 1.0, 2.0))
        self.assertEqual(tuple(dataset["inputs"].values), (1.0, 1.0, 1.0))

    def test_records_to_dataset_flattens_named_dataclass_sequences(self):
        result = simulate_fixed_step(
            lambda state, _inputs, dt_s, _time_s: _FluxStep(state + dt_s),
            initial_state=0.0,
            input_schedule=lambda _time_s, _state: 1.0,
            start_s=0.0,
            stop_s=1.0,
            dt_s=1.0,
        )

        if importlib.util.find_spec("xarray") is None:
            self.skipTest("xarray is not installed")

        dataset = records_to_dataset(result)
        exported = tuple(dataset["fluxes.envelope_boundary_losses.roof_cover.heat_loss_w_m2"].values)

        self.assertIn("fluxes.envelope_boundary_losses.roof_cover.heat_loss_w_m2", dataset)
        self.assertTrue(math.isnan(exported[0]))
        self.assertEqual(exported[1], 1.2)

    def test_vector_result_to_dataset_validates_names(self):
        import numpy as np

        result = ScipyIVPResult(
            time_s=(0.0, 1.0),
            states=np.array([[1.0, 0.5], [2.0, 1.5]]),
            success=True,
            message="ok",
            solver_result=None,
        )

        if importlib.util.find_spec("xarray") is None:
            with self.assertRaisesRegex(ModuleNotFoundError, "greenflux\\[data\\]"):
                vector_result_to_dataset(result, state_names=("a", "b"))
            return

        dataset = vector_result_to_dataset(result, state_names=("temperature", "co2"))
        self.assertEqual(tuple(dataset["temperature"].values), (1.0, 0.5))
        self.assertEqual(tuple(dataset["co2"].values), (2.0, 1.5))

        with self.assertRaises(ValueError):
            vector_result_to_dataset(result, state_names=("only_one",))


if __name__ == "__main__":
    unittest.main()
