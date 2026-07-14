import unittest

from greenflux.analysis.anomaly.residuals import ResidualBundle, build_residuals
from greenflux.simulators.forward import ForwardRecord
from greenflux.systems.greenhouse_unit import GreenhouseUnitInputs, GreenhouseUnitState


def _state(t_k, vp=1200.0, co2=700.0):
    return GreenhouseUnitState(
        air_temperature_k=t_k, vapour_pressure_pa=vp, co2_mg_m3=co2, crop=None
    )


def _record(time_s, t_k, roof=0.0):
    inputs = GreenhouseUnitInputs(
        outside_temperature_k=283.0, outside_relative_humidity_percent=70.0, roof_opening=roof
    )
    return ForwardRecord(time_s=time_s, state=_state(t_k), actuator=None, inputs=inputs)


class BuildResidualsTest(unittest.TestCase):
    def test_temperature_residual_matches_difference(self):
        expected = tuple(_record(i * 3600.0, 293.0) for i in range(5))
        observed = tuple(_record(i * 3600.0, 293.0 + i) for i in range(5))  # +0,+1,...
        bundle = build_residuals(expected=expected, observed=observed)
        self.assertIsInstance(bundle, ResidualBundle)
        self.assertAlmostEqual(bundle.residual["air_temperature_k"][3], 3.0)
        self.assertAlmostEqual(bundle.residual["vapour_pressure_pa"][3], 0.0)

    def test_channel_drift_magnitude(self):
        expected = tuple(_record(i * 3600.0, 293.0) for i in range(5))
        observed = tuple(_record(i * 3600.0, 293.0 + 2.0 * i) for i in range(5))
        bundle = build_residuals(expected=expected, observed=observed)
        self.assertGreater(bundle.channel_drift_magnitude("air_temperature_k"), 0.0)
        self.assertAlmostEqual(bundle.channel_drift_magnitude("co2_mg_m3"), 0.0)


if __name__ == "__main__":
    unittest.main()
