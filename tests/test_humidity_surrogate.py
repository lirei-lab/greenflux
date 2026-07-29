import unittest

import numpy as np

from greenflux.analysis.humidity_surrogate import (
    HumidityObservation,
    fit_humidity_model,
    predict_next_vapour_pressure,
)


def _synthetic(c_transp, c0, k, n=200, seed=0):
    """Observations generated from a KNOWN model, to check the fit recovers it."""

    rng = np.random.default_rng(seed)
    obs = []
    for _ in range(n):
        vp = float(rng.uniform(800.0, 2000.0))
        vp_out = float(rng.uniform(300.0, 900.0))
        light = float(rng.uniform(0.0, 300.0))
        roof = float(rng.choice([0.0, 0.05, 0.15, 0.3, 0.6]))
        delta = c_transp * light + c0 - k * roof * (vp - vp_out)
        obs.append(
            HumidityObservation(
                vapour_pressure_pa=vp,
                outdoor_vapour_pressure_pa=vp_out,
                light_w_m2=light,
                roof_opening=roof,
                next_vapour_pressure_pa=vp + delta,
            )
        )
    return obs


class FitHumidityModelTest(unittest.TestCase):
    def test_recovers_known_coefficients(self):
        model = fit_humidity_model(_synthetic(c_transp=0.8, c0=15.0, k=0.9))
        self.assertAlmostEqual(model.transpiration_pa_per_w, 0.8, places=3)
        self.assertAlmostEqual(model.baseline_pa_per_step, 15.0, places=2)
        self.assertAlmostEqual(model.ventilation_gain_per_step, 0.9, places=3)

    def test_prediction_matches_the_generating_model(self):
        model = fit_humidity_model(_synthetic(c_transp=0.5, c0=10.0, k=1.2))
        got = predict_next_vapour_pressure(
            model, vapour_pressure_pa=1500.0, outdoor_vapour_pressure_pa=600.0,
            light_w_m2=100.0, roof_opening=0.2,
        )
        want = 1500.0 + 0.5 * 100.0 + 10.0 - 1.2 * 0.2 * (1500.0 - 600.0)
        self.assertAlmostEqual(got, want, places=2)

    def test_ventilation_only_removes_vapour(self):
        """Sign convention: opening the roof cannot ADD vapour when it is drier outside."""

        model = fit_humidity_model(_synthetic(c_transp=0.5, c0=10.0, k=1.2))
        closed = predict_next_vapour_pressure(
            model, vapour_pressure_pa=1500.0, outdoor_vapour_pressure_pa=600.0,
            light_w_m2=0.0, roof_opening=0.0,
        )
        open_ = predict_next_vapour_pressure(
            model, vapour_pressure_pa=1500.0, outdoor_vapour_pressure_pa=600.0,
            light_w_m2=0.0, roof_opening=0.5,
        )
        self.assertLess(open_, closed)

    def test_rejects_empty(self):
        with self.assertRaises(ValueError):
            fit_humidity_model([])


if __name__ == "__main__":
    unittest.main()
