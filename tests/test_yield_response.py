"""The concave yield surrogate, and the two diagnostics that keep its limits visible."""

import unittest

from greenflux.analysis.yield_response import (
    YieldCurve,
    YieldResponse,
    path_dependence_bias,
    profile_departure,
    response_from_constant_level_runs,
)


def _saturating(day=60):
    """Marginal return falling with light, as measured on the plant."""

    return YieldCurve(
        day=day,
        cumulative_light_mol=(1000.0, 2000.0, 3000.0, 4000.0),
        cumulative_yield_kg_m2=(0.10, 0.30, 0.42, 0.48),
    )


class YieldCurveTest(unittest.TestCase):
    def test_a_saturating_sample_is_concave(self):
        curve = _saturating()
        self.assertTrue(curve.is_concave())
        for got, want in zip(curve.segment_slopes(), (2e-4, 1.2e-4, 6e-5)):
            self.assertAlmostEqual(got, want)

    def test_a_convex_sample_is_rejected_as_non_concave(self):
        curve = YieldCurve(
            day=1,
            cumulative_light_mol=(1.0, 2.0, 3.0),
            cumulative_yield_kg_m2=(0.0, 0.1, 0.4),  # accelerating
        )
        self.assertFalse(curve.is_concave())

    def test_the_segment_minimum_reproduces_the_interpolant(self):
        """This identity is what makes the constraint LP-representable."""

        curve = _saturating()
        pieces = curve.segments()
        for x, y in zip(curve.cumulative_light_mol, curve.cumulative_yield_kg_m2):
            self.assertAlmostEqual(min(m * x + c for m, c in pieces), y, places=9)
        # and midway along a segment
        self.assertAlmostEqual(min(m * 2500.0 + c for m, c in pieces), 0.36, places=9)

    def test_evaluation_is_clamped_rather_than_extrapolated(self):
        curve = _saturating()
        self.assertAlmostEqual(curve.evaluate(500.0), 0.10)
        self.assertAlmostEqual(curve.evaluate(9000.0), 0.48)

    def test_non_increasing_light_rejected(self):
        with self.assertRaises(ValueError):
            YieldCurve(day=1, cumulative_light_mol=(2.0, 1.0),
                       cumulative_yield_kg_m2=(0.1, 0.2))

    def test_mismatched_sample_lengths_rejected(self):
        with self.assertRaises(ValueError):
            YieldCurve(day=1, cumulative_light_mol=(1.0, 2.0),
                       cumulative_yield_kg_m2=(0.1,))


class YieldResponseTest(unittest.TestCase):
    def _response(self):
        return YieldResponse(curves=(_saturating(30), _saturating(60)))

    def test_curves_are_addressed_by_day(self):
        self.assertEqual(self._response().curve_for_day(60).day, 60)
        with self.assertRaises(KeyError):
            self._response().curve_for_day(45)

    def test_non_concave_days_are_reported(self):
        bad = YieldCurve(day=10, cumulative_light_mol=(1.0, 2.0, 3.0),
                         cumulative_yield_kg_m2=(0.0, 0.1, 0.4))
        self.assertEqual(YieldResponse(curves=(bad,)).non_concave_days(), (10,))
        self.assertEqual(self._response().non_concave_days(), ())

    def test_unordered_or_duplicate_days_rejected(self):
        with self.assertRaises(ValueError):
            YieldResponse(curves=(_saturating(60), _saturating(30)))
        with self.assertRaises(ValueError):
            YieldResponse(curves=(_saturating(30), _saturating(30)))

    def test_anchoring_shifts_the_curve_onto_the_realized_state(self):
        """A plant ahead of the curve keeps its lead; the curve supplies only the increment."""

        response = self._response()
        # at replan the curve predicts 0.30 for 2000 mol, but the plant actually has 0.35
        pieces = response.anchored_segments(
            day=60, realized_yield_kg_m2=0.35, realized_light_mol=2000.0, replan_day=30
        )
        raw = response.curve_for_day(60).segments()
        for (m_a, c_a), (m_r, c_r) in zip(pieces, raw):
            self.assertAlmostEqual(m_a, m_r)
            self.assertAlmostEqual(c_a - c_r, 0.05)

    def test_day_zero_anchors_on_zero_yield_since_no_curve_exists_there(self):
        """At transplant the cumulative yield is zero by definition, not a measured value."""

        response = self._response()
        pieces = response.anchored_segments(
            day=60, realized_yield_kg_m2=0.0, realized_light_mol=0.0, replan_day=0
        )
        self.assertEqual(pieces, response.curve_for_day(60).segments())

    def test_anchoring_is_a_no_op_when_the_plant_is_on_the_curve(self):
        response = self._response()
        pieces = response.anchored_segments(
            day=60, realized_yield_kg_m2=0.30, realized_light_mol=2000.0, replan_day=30
        )
        self.assertEqual(pieces, response.curve_for_day(60).segments())

    def test_anchored_bound_still_reproduces_a_shifted_interpolant(self):
        response = self._response()
        pieces = response.anchored_segments(
            day=60, realized_yield_kg_m2=0.40, realized_light_mol=1000.0, replan_day=30
        )
        # offset = 0.40 - 0.10 = 0.30
        self.assertAlmostEqual(min(m * 3000.0 + c for m, c in pieces), 0.42 + 0.30, places=9)


class BuildFromMeasuredRunsTest(unittest.TestCase):
    """Constructing the response from constant-level trajectories, as measured on the plant."""

    def _build(self, **over):
        kwargs = dict(
            cumulative_solar_mol=(0.0, 10.0, 25.0),
            lamp_levels_w_m2=(0.0, 100.0),
            daily_yield_kg_m2=((0.0, 0.01, 0.03), (0.0, 0.05, 0.12)),
            light_w_to_mol_m2_day=0.2,
        )
        kwargs.update(over)
        return response_from_constant_level_runs(**kwargs)

    def test_day_zero_is_skipped_and_the_rest_are_built(self):
        response = self._build()
        self.assertEqual([c.day for c in response.curves], [1, 2])

    def test_lamp_light_accumulates_with_the_day_index(self):
        curve = self._build().curve_for_day(2)
        # solar 25 + 0.2 * 100 W * 2 days = 65
        self.assertAlmostEqual(curve.cumulative_light_mol[0], 25.0)
        self.assertAlmostEqual(curve.cumulative_light_mol[1], 65.0)
        self.assertEqual(curve.cumulative_yield_kg_m2, (0.03, 0.12))

    def test_unordered_lamp_levels_rejected(self):
        with self.assertRaises(ValueError):
            self._build(lamp_levels_w_m2=(100.0, 0.0))

    def test_one_trajectory_is_not_a_response(self):
        with self.assertRaises(ValueError):
            self._build(lamp_levels_w_m2=(0.0,), daily_yield_kg_m2=((0.0, 0.01, 0.03),))

    def test_mismatched_counts_rejected(self):
        with self.assertRaises(ValueError):
            self._build(daily_yield_kg_m2=((0.0, 0.01, 0.03),))

    def test_trajectories_are_truncated_to_the_shortest(self):
        response = self._build(
            daily_yield_kg_m2=((0.0, 0.01, 0.03), (0.0, 0.05)),
        )
        self.assertEqual([c.day for c in response.curves], [1])

    def test_concavity_is_reported_not_assumed(self):
        """A plant whose response accelerates must be flagged, not silently accepted."""

        accelerating = self._build(
            lamp_levels_w_m2=(0.0, 100.0, 200.0),
            daily_yield_kg_m2=((0.0, 0.01), (0.0, 0.02), (0.0, 0.10)),
        )
        self.assertEqual(accelerating.non_concave_days(), (1,))


class SurrogateLimitDiagnosticsTest(unittest.TestCase):
    """The two numbers that stop the surrogate being trusted further than it was measured."""

    def test_path_dependence_bias_is_the_relative_spread(self):
        # constant / front-loaded / back-loaded, identical total light
        self.assertAlmostEqual(
            path_dependence_bias([0.6013, 0.5322, 0.3814]), (0.6013 - 0.3814) / 0.3814
        )

    def test_identical_trajectories_have_no_bias(self):
        self.assertAlmostEqual(path_dependence_bias([0.5, 0.5]), 0.0)

    def test_a_single_trajectory_cannot_show_a_spread(self):
        with self.assertRaises(ValueError):
            path_dependence_bias([0.5])

    def test_a_constant_profile_does_not_depart_from_the_fitted_family(self):
        self.assertAlmostEqual(profile_departure([60.0] * 12), 0.0)

    def test_a_swinging_profile_departs(self):
        # the back-loaded arm that lost 37 % of its yield
        self.assertGreater(profile_departure([0.0] * 6 + [120.0] * 6), 0.9)

    def test_departure_is_scale_free(self):
        self.assertAlmostEqual(
            profile_departure([10.0, 30.0]), profile_departure([100.0, 300.0])
        )

    def test_an_all_zero_profile_is_reported_as_no_departure(self):
        self.assertAlmostEqual(profile_departure([0.0, 0.0]), 0.0)


if __name__ == "__main__":
    unittest.main()
