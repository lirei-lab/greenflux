import unittest

import numpy as np

from greenflux.analysis.anomaly.detectors import cusum_first_alarm, windowed_zscore_first_alarm


class CusumTest(unittest.TestCase):
    def test_fires_on_ramp(self):
        series = np.concatenate([np.zeros(50), np.linspace(0.0, 5.0, 50)])
        alarm = cusum_first_alarm(series, slack=0.1, threshold=2.0)
        self.assertIsNotNone(alarm)
        self.assertGreaterEqual(alarm, 50)

    def test_silent_on_zero_mean_noise(self):
        rng = np.random.default_rng(0)
        series = rng.normal(0.0, 0.2, size=200)
        alarm = cusum_first_alarm(series, slack=0.5, threshold=5.0)
        self.assertIsNone(alarm)


class WindowedZScoreTest(unittest.TestCase):
    def test_flags_step(self):
        series = np.concatenate([np.zeros(40), np.full(40, 3.0)])
        alarm = windowed_zscore_first_alarm(series, window=10, threshold=3.0)
        self.assertIsNotNone(alarm)
        self.assertGreaterEqual(alarm, 40)

    def test_silent_on_flat(self):
        series = np.full(80, 1.5)
        alarm = windowed_zscore_first_alarm(series, window=10, threshold=3.0)
        self.assertIsNone(alarm)


if __name__ == "__main__":
    unittest.main()
