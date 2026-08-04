"""The split must preserve the public surface exactly.

103 files import greenlight_validation. The split is done behind a facade precisely so none of
them has to change, so the test that matters is not "does the new module exist" but "is the old
import path still identical".
"""

import unittest


class FacadeSurfaceTest(unittest.TestCase):
    def test_every_public_name_still_resolves_from_the_original_module(self):
        from greenflux.analysis import greenlight_validation as facade

        missing = [name for name in facade.__all__ if not hasattr(facade, name)]

        self.assertEqual(missing, [])

    def test_metrics_live_in_their_own_module(self):
        from greenflux.analysis import greenlight_metrics
        from greenflux.analysis import greenlight_validation as facade

        self.assertIs(facade.greenlight_dynamic_metrics, greenlight_metrics.greenlight_dynamic_metrics)
        self.assertIs(facade.greenlight_regime_metrics, greenlight_metrics.greenlight_regime_metrics)

    def test_the_types_live_in_their_own_module_now(self):
        from greenflux.analysis import greenlight_types
        from greenflux.analysis import greenlight_validation as facade

        # Same object, not a copy: the facade re-exports rather than redefining.
        self.assertIs(facade.GreenLightCalibrationParameters, greenlight_types.GreenLightCalibrationParameters)
        self.assertIs(facade.GreenLightSimulationSample, greenlight_types.GreenLightSimulationSample)
        self.assertIs(facade.GreenLightValidationResult, greenlight_types.GreenLightValidationResult)

    def test_replay_simulation_lives_in_its_own_module(self):
        from greenflux.analysis import greenlight_replay
        from greenflux.analysis import greenlight_validation as facade

        self.assertIs(facade.simulate_greenlight_open_loop, greenlight_replay.simulate_greenlight_open_loop)
        self.assertIs(facade.build_greenlight_project, greenlight_replay.build_greenlight_project)

    def test_calibration_lives_in_its_own_module(self):
        from greenflux.analysis import greenlight_calibration
        from greenflux.analysis import greenlight_validation as facade

        self.assertIs(facade.calibrate_greenlight_environment, greenlight_calibration.calibrate_greenlight_environment)
        self.assertIs(facade.split_calibration_records, greenlight_calibration.split_calibration_records)

    def test_reports_live_in_their_own_module(self):
        from greenflux.analysis import greenlight_reports
        from greenflux.analysis import greenlight_validation as facade

        self.assertIs(
            facade.write_greenlight_validation_outputs,
            greenlight_reports.write_greenlight_validation_outputs,
        )

    def test_the_facade_is_now_only_a_facade(self):
        """The point of the split was size. Assert it, so the module cannot silently regrow."""
        import pathlib

        source = pathlib.Path("src/greenflux/analysis/greenlight_validation.py").read_text()

        self.assertLess(len(source.splitlines()), 200)
