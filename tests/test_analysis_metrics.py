import unittest

from greenflux.analysis.metrics import (
    DynamicRegressionMetrics,
    RegressionMetrics,
    bias,
    dynamic_metrics,
    mae,
    rmse,
)


class RegressionMetricsTest(unittest.TestCase):
    def test_metrics_from_series(self):
        observed = (1.0, 2.0, 3.0)
        predicted = (1.0, 2.5, 2.5)

        metrics = RegressionMetrics.from_series(observed, predicted)

        self.assertEqual(metrics.count, 3)
        self.assertAlmostEqual(metrics.rmse, (0.5 / 3.0) ** 0.5)
        self.assertAlmostEqual(metrics.mae, 1.0 / 3.0)
        self.assertAlmostEqual(metrics.bias, 0.0)
        self.assertAlmostEqual(rmse(observed, predicted), metrics.rmse)
        self.assertAlmostEqual(mae(observed, predicted), metrics.mae)
        self.assertAlmostEqual(bias(observed, predicted), metrics.bias)

    def test_metrics_reject_empty_series(self):
        with self.assertRaises(ValueError):
            RegressionMetrics.from_series((), ())

    def test_dynamic_metrics_measure_increment_error(self):
        metrics = DynamicRegressionMetrics.from_time_series(
            time_s=(0.0, 10.0, 20.0),
            observed=(0.0, 1.0, 3.0),
            predicted=(0.0, 2.0, 3.0),
            window_s=15.0,
        )

        self.assertEqual(metrics.level.count, 3)
        self.assertEqual(metrics.increments.count, 2)
        self.assertAlmostEqual(metrics.increments.rmse, 1.0)
        self.assertAlmostEqual(metrics.increments.bias, 0.0)
        self.assertAlmostEqual(metrics.increment_rates_per_s.rmse, 0.1)
        self.assertAlmostEqual(metrics.drift.initial_error, 0.0)
        self.assertAlmostEqual(metrics.drift.final_error, 0.0)
        self.assertAlmostEqual(metrics.drift.max_abs_error, 1.0)
        self.assertEqual(tuple(window.metrics.count for window in metrics.windows), (2, 1))
        self.assertAlmostEqual(
            dynamic_metrics((0.0, 10.0, 20.0), (0.0, 1.0, 3.0), (0.0, 2.0, 3.0)).increments.rmse,
            metrics.increments.rmse,
        )

    def test_dynamic_metrics_reject_too_short_or_non_monotonic_time(self):
        with self.assertRaises(ValueError):
            DynamicRegressionMetrics.from_time_series((0.0,), (1.0,), (1.0,))
        with self.assertRaises(ValueError):
            DynamicRegressionMetrics.from_time_series((0.0, 0.0), (1.0, 2.0), (1.0, 2.0))


if __name__ == "__main__":
    unittest.main()
