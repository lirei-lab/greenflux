import unittest

from greenflux.analysis.anomaly.faults import ActuatorDegradation, SensorDrift


class SensorDriftTest(unittest.TestCase):
    def test_no_offset_before_start(self):
        fault = SensorDrift(channel="air_temperature_k", rate_per_hour=1.0, start_hour=2.0)
        self.assertEqual(fault.offset_at(time_s=3600.0), 0.0)  # 1 h < start 2 h

    def test_ramps_after_start(self):
        fault = SensorDrift(channel="air_temperature_k", rate_per_hour=1.0, start_hour=2.0)
        # at 5 h: 3 h past start * 1.0/h = 3.0
        self.assertAlmostEqual(fault.offset_at(time_s=5 * 3600.0), 3.0)


class ActuatorDegradationTest(unittest.TestCase):
    def test_capacity_fraction_ramps(self):
        fault = ActuatorDegradation(capacity_fraction=0.4, onset_hour=1.0, ramp_hours=2.0)
        self.assertAlmostEqual(fault.capacity_multiplier_at(time_s=0.0), 1.0)         # healthy
        self.assertAlmostEqual(fault.capacity_multiplier_at(time_s=3 * 3600.0), 0.4)  # fully degraded
        self.assertAlmostEqual(fault.capacity_multiplier_at(time_s=2 * 3600.0), 0.7)  # mid-ramp


if __name__ == "__main__":
    unittest.main()
