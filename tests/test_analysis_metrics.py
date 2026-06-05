import unittest

from greenflux.analysis.metrics import RegressionMetrics, bias, mae, rmse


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


if __name__ == "__main__":
    unittest.main()
