import importlib.util
import unittest

import numpy as np

from greenflux.crop import TomatoCropRecord, TomatoStagedCropState
from greenflux.crop.fruit_development import FruitDevelopmentState
from greenflux.io import staged_crop_state_to_dataset, staged_crop_states_to_dataset, tomato_records_to_dataset


class CropXarrayExportTest(unittest.TestCase):
    def test_tomato_records_to_dataset_handles_optional_dependency(self):
        records = (
            TomatoCropRecord(0.0, 20.0, 800.0, 400.0, 1.0, 1.0, 2.0, 3.0, 4.0, 5.0, 0.1, 0.2, 0.3),
            TomatoCropRecord(60.0, 21.0, 810.0, 450.0, 1.1, 2.0, 3.0, 4.0, 5.0, 6.0, 0.2, 0.3, 0.4),
        )

        if importlib.util.find_spec("xarray") is None:
            with self.assertRaisesRegex(ModuleNotFoundError, "greenflux\\[data\\]"):
                tomato_records_to_dataset(records)
            return

        dataset = tomato_records_to_dataset(records)
        self.assertEqual(tuple(dataset.coords["time"].values), (0.0, 60.0))
        self.assertEqual(tuple(dataset["lai"].values), (1.0, 1.1))
        self.assertEqual(dataset.attrs["crop"], "tomato")

    def test_staged_crop_states_to_dataset_exports_stage_dimension(self):
        states = (
            TomatoStagedCropState(
                buffer_mg_m2=1.0,
                leaf_mg_m2=2.0,
                stem_mg_m2=3.0,
                fruit=FruitDevelopmentState(
                    fruit_count_m2=np.array([1.0, 2.0, 3.0]),
                    fruit_biomass_mg_m2=np.array([10.0, 20.0, 30.0]),
                    potential_stage_one_mg=4.0,
                ),
                harvested_mg_m2=5.0,
            ),
            TomatoStagedCropState(
                buffer_mg_m2=2.0,
                leaf_mg_m2=3.0,
                stem_mg_m2=4.0,
                fruit=FruitDevelopmentState(
                    fruit_count_m2=np.array([2.0, 3.0, 4.0]),
                    fruit_biomass_mg_m2=np.array([20.0, 30.0, 40.0]),
                    potential_stage_one_mg=5.0,
                ),
                harvested_mg_m2=6.0,
            ),
        )

        if importlib.util.find_spec("xarray") is None:
            with self.assertRaisesRegex(ModuleNotFoundError, "greenflux\\[data\\]"):
                staged_crop_states_to_dataset(states, times_s=(0.0, 60.0))
            return

        dataset = staged_crop_states_to_dataset(states, times_s=(0.0, 60.0))
        self.assertEqual(dataset.sizes["time"], 2)
        self.assertEqual(dataset.sizes["stage"], 3)
        self.assertEqual(tuple(dataset.coords["stage"].values), (1, 2, 3))
        self.assertEqual(tuple(dataset["fruit_total_mg_m2"].values), (60.0, 90.0))

        one = staged_crop_state_to_dataset(states[0], time_s=10.0)
        self.assertEqual(one.sizes["time"], 1)
        self.assertEqual(tuple(one.coords["time"].values), (10.0,))

    def test_staged_crop_states_validate_shapes(self):
        state_a = TomatoStagedCropState.initial(n_dev=2)
        state_b = TomatoStagedCropState.initial(n_dev=3)

        if importlib.util.find_spec("xarray") is None:
            self.skipTest("xarray is not installed")

        with self.assertRaises(ValueError):
            staged_crop_states_to_dataset((state_a, state_b))

        with self.assertRaises(ValueError):
            staged_crop_states_to_dataset((state_a,), times_s=(0.0, 1.0))


if __name__ == "__main__":
    unittest.main()
