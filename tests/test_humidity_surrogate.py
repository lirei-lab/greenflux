import unittest

import numpy as np

from greenflux.analysis.humidity_surrogate import (
    HumidityObservation,
    fit_humidity_model,
    predict_next_vapour_pressure,
)


def _synthetic(c_transp, c0, k, k0=0.3, n=300, seed=0, dt_s=3600.0):
    """Observations from a KNOWN relaxation model, to check the fit recovers it.

    The plant relaxes toward an equilibrium fast enough that a linear increment form breaks
    down, which is why the surrogate models the relaxation explicitly.
    """

    rng = np.random.default_rng(seed)
    obs = []
    for _ in range(n):
        vp = float(rng.uniform(800.0, 2600.0))
        vp_out = float(rng.uniform(300.0, 900.0))
        light = float(rng.uniform(0.0, 300.0))
        roof = float(rng.choice([0.0, 0.05, 0.15, 0.3, 0.6]))
        rate = k0 + k * roof
        vp_eq = vp_out + (c_transp * light + c0) / rate
        decay = np.exp(-rate * dt_s / 3600.0)
        obs.append(
            HumidityObservation(
                vapour_pressure_pa=vp,
                outdoor_vapour_pressure_pa=vp_out,
                light_w_m2=light,
                roof_opening=roof,
                next_vapour_pressure_pa=vp_eq + (vp - vp_eq) * decay,
            )
        )
    return obs


class FitHumidityModelTest(unittest.TestCase):
    def test_recovers_known_coefficients(self):
        model = fit_humidity_model(_synthetic(c_transp=0.8, c0=15.0, k=0.9, k0=0.3))
        self.assertAlmostEqual(model.transpiration_pa_per_w, 0.8, delta=0.05)
        self.assertAlmostEqual(model.baseline_pa_per_hour, 15.0, delta=2.0)
        self.assertAlmostEqual(model.ventilation_rate_per_hour, 0.9, delta=0.05)
        self.assertAlmostEqual(model.base_exchange_rate_per_hour, 0.3, delta=0.05)

    def test_prediction_matches_the_generating_model(self):
        model = fit_humidity_model(_synthetic(c_transp=0.5, c0=10.0, k=1.2, k0=0.4))
        got = predict_next_vapour_pressure(
            model, vapour_pressure_pa=1500.0, outdoor_vapour_pressure_pa=600.0,
            light_w_m2=100.0, roof_opening=0.2,
        )
        rate = 0.4 + 1.2 * 0.2
        vp_eq = 600.0 + (0.5 * 100.0 + 10.0) / rate
        want = vp_eq + (1500.0 - vp_eq) * np.exp(-rate)
        self.assertAlmostEqual(got, want, delta=25.0)

    def test_ventilation_only_removes_vapour(self):
        """Sign convention: opening the roof cannot ADD vapour when it is drier outside."""

        model = fit_humidity_model(_synthetic(c_transp=0.5, c0=10.0, k=1.2, k0=0.4))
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
