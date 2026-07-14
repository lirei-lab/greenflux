import unittest

import numpy as np

from greenflux.analysis.anomaly.classify import classify_anomaly
from greenflux.analysis.anomaly.residuals import ResidualBundle


def _bundle(temp, vp, co2, roof, exp_sat=0, obs_sat=0):
    n = len(temp)
    return ResidualBundle(
        times_s=tuple(float(i * 3600) for i in range(n)),
        residual={
            "air_temperature_k": np.array(temp, dtype=float),
            "vapour_pressure_pa": np.array(vp, dtype=float),
            "co2_mg_m3": np.array(co2, dtype=float),
        },
        roof_opening=np.array(roof, dtype=float),
        expected_saturation=exp_sat,
        observed_saturation=obs_sat,
    )


class ClassifyTest(unittest.TestCase):
    def test_clean_is_none(self):
        z = [0.0] * 20
        diag = classify_anomaly(_bundle(z, z, z, z))
        self.assertEqual(diag.anomaly_type, "none")

    def test_sensor_drift_single_channel(self):
        ramp = list(np.linspace(0, 5, 20))
        z = [0.0] * 20
        diag = classify_anomaly(_bundle(ramp, z, z, z, exp_sat=0, obs_sat=0))
        self.assertEqual(diag.anomaly_type, "sensor_drift")
        self.assertEqual(diag.subject, "air_temperature_k")

    def test_equipment_degradation_multichannel_with_saturation(self):
        drop = list(np.linspace(0, -4, 20))
        vp = list(np.linspace(0, -150, 20))
        diag = classify_anomaly(_bundle(drop, vp, drop, [0.0] * 20, exp_sat=1, obs_sat=40))
        self.assertEqual(diag.anomaly_type, "equipment_degradation")

    def test_vent_overexchange_correlated_with_roof(self):
        roof = list(np.tile([0.0, 0.8], 10))
        temp = list(-2.0 * np.tile([0.0, 1.0], 10))  # cold when roof open
        vp = list(-100.0 * np.tile([0.0, 1.0], 10))
        z = [0.0] * 20
        diag = classify_anomaly(_bundle(temp, vp, z, roof, exp_sat=0, obs_sat=0))
        self.assertEqual(diag.anomaly_type, "ventilation_overexchange")


if __name__ == "__main__":
    unittest.main()
