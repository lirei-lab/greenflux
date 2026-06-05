import unittest

from greenflux.analysis.sensitivity import dataclass_parameter_sweep, parameter_grid
from greenflux.crop import TomatoCropParameters


class SensitivityTest(unittest.TestCase):
    def test_parameter_grid_is_deterministic(self):
        cases = parameter_grid({"b": (2.0, 3.0), "a": (1.0,)})

        self.assertEqual(cases, ({"a": 1.0, "b": 2.0}, {"a": 1.0, "b": 3.0}))

    def test_parameter_grid_rejects_empty_values(self):
        with self.assertRaises(ValueError):
            parameter_grid({"lai_max": ()})

    def test_dataclass_parameter_sweep_collects_metrics(self):
        base = TomatoCropParameters()
        cases = dataclass_parameter_sweep(
            base,
            {"lai_max": (2.5, 3.0)},
            simulate=lambda parameters: parameters,
            metrics={
                "lai_max": lambda parameters: parameters.lai_max,
                "leaf_max_mg_m2": lambda parameters: parameters.lai_max / parameters.specific_leaf_area_m2_mg,
            },
        )

        self.assertEqual(len(cases), 2)
        self.assertEqual(cases[0].overrides, {"lai_max": 2.5})
        self.assertEqual(cases[1].metrics["lai_max"], 3.0)
        self.assertGreater(cases[1].metrics["leaf_max_mg_m2"], cases[0].metrics["leaf_max_mg_m2"])

    def test_dataclass_parameter_sweep_requires_metrics(self):
        with self.assertRaises(ValueError):
            dataclass_parameter_sweep(TomatoCropParameters(), {}, simulate=lambda parameters: parameters, metrics={})


if __name__ == "__main__":
    unittest.main()
