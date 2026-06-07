import unittest

from greenflux.analysis.clipping_stress import select_high_humidity_windows
from greenflux.io.calibration_data import CalibrationClimateRecord


def _record(index: int, *, indoor_rh: float) -> CalibrationClimateRecord:
    return CalibrationClimateRecord(
        time_s=300.0 * index,
        timestamp=None,
        source="test",
        outside_temperature_c=5.0,
        outside_relative_humidity_percent=80.0,
        indoor_temperature_c=20.0,
        indoor_relative_humidity_percent=indoor_rh,
        indoor_co2_ppm=450.0,
    )


class ClippingStressTest(unittest.TestCase):
    def test_selects_non_overlapping_high_humidity_windows(self):
        records = tuple(
            _record(index, indoor_rh=value)
            for index, value in enumerate(
                (
                    70.0,
                    72.0,
                    71.0,
                    73.0,
                    93.0,
                    94.0,
                    95.0,
                    92.0,
                    75.0,
                    76.0,
                    74.0,
                    75.0,
                    88.0,
                    89.0,
                    90.0,
                    87.0,
                )
            )
        )

        windows = select_high_humidity_windows(
            records,
            period_days=900.0 / 86400.0,
            stride_days=900.0 / 86400.0,
            top_n=2,
        )

        self.assertEqual([window.label for window in windows], ["humidity_stress_01", "humidity_stress_02"])
        self.assertAlmostEqual(windows[0].start_s, 900.0)
        self.assertAlmostEqual(windows[0].mean_indoor_relative_humidity_percent, 88.75)
        self.assertAlmostEqual(windows[0].initial_indoor_relative_humidity_percent, 73.0)
        self.assertAlmostEqual(windows[1].start_s, 3600.0)
        self.assertAlmostEqual(windows[1].max_indoor_relative_humidity_percent, 90.0)

    def test_rejects_invalid_selection_inputs(self):
        with self.assertRaises(ValueError):
            select_high_humidity_windows((), period_days=0.0)
        with self.assertRaises(ValueError):
            select_high_humidity_windows((), top_n=0)
        with self.assertRaises(ValueError):
            select_high_humidity_windows((), min_coverage_fraction=1.5)


if __name__ == "__main__":
    unittest.main()
