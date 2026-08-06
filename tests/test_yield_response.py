"""The concave yield surrogate, and the two diagnostics that keep its limits visible."""

import unittest
from math import exp, isfinite

from greenflux.analysis.yield_response import (
    DailyYieldCurve,
    DailyYieldResponse,
    YieldCurve,
    YieldResponse,
    daily_response_from_constant_level_runs,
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


class StageGainTest(unittest.TestCase):
    """The per-stage transition ``gain_t = f_{t+1}(L_t + l_t) - f_t(L_t)`` SDDP needs."""

    def _response(self):
        """Two adjacent days, because the gain reads curve ``day + 1``.

        The cumulative fixture pairs days 30 and 60; a *stage* is one day, so the stage form needs
        consecutive curves or ``curve_for_day(day + 1)`` has nothing to read. Same ``_saturating``
        shape, so every number below is the one the cumulative fixture would have given.
        """

        return YieldResponse(curves=(_saturating(30), _saturating(31)))

    def test_the_gain_is_the_increment_between_two_days(self):
        """Curve 31 at 3000 mol minus curve 30 at 2000 mol."""

        self.assertAlmostEqual(
            self._response().stage_gain(
                day=30, cumulative_light_mol=2000.0, stage_light_mol=1000.0
            ),
            0.42 - 0.30,
        )

    def test_a_zero_stage_control_still_gains_what_the_next_day_adds(self):
        """Zero here is a property of the fixture — both days share a curve — not of the plant."""

        self.assertEqual(
            self._response().stage_gain(
                day=30, cumulative_light_mol=2000.0, stage_light_mol=0.0
            ),
            0.0,
        )

    def test_day_zero_is_the_transplant_and_carries_no_base(self):
        """At transplant cumulative yield is zero by definition, so no curve is looked up."""

        response = YieldResponse(curves=(_saturating(1),))
        self.assertAlmostEqual(
            response.stage_gain(
                day=0, cumulative_light_mol=1000.0, stage_light_mol=1500.0
            ),
            response.curve_for_day(1).evaluate(2500.0),
        )

    def test_a_missing_next_day_curve_raises(self):
        """The stage cannot be formed without the day it ends on."""

        with self.assertRaises(KeyError):
            self._response().stage_gain(
                day=31, cumulative_light_mol=2000.0, stage_light_mol=100.0
            )

    def test_the_segment_minimum_reproduces_the_stage_gain(self):
        """This identity is what keeps the stage transition LP-representable."""

        response = self._response()
        pieces = response.stage_gain_segments(day=30, cumulative_light_mol=1000.0)
        for stage_light_mol in (0.0, 1000.0, 1500.0, 2000.0, 3000.0):
            self.assertAlmostEqual(
                min(m * stage_light_mol + c for m, c in pieces),
                response.stage_gain(
                    day=30,
                    cumulative_light_mol=1000.0,
                    stage_light_mol=stage_light_mol,
                ),
                places=9,
            )

    def test_the_pieces_are_affine_in_the_stage_control_not_in_cumulative_light(self):
        """The gain is curve 31 translated by the two constants of the stage."""

        response = self._response()
        pieces = response.stage_gain_segments(day=30, cumulative_light_mol=1000.0)
        raw = response.curve_for_day(31).segments()
        base = response.curve_for_day(30).evaluate(1000.0)
        self.assertAlmostEqual(base, 0.10)
        self.assertEqual(
            tuple(m for m, _ in pieces), response.curve_for_day(31).segment_slopes()
        )
        for (m, c), (_, c_raw) in zip(pieces, raw):
            self.assertAlmostEqual(c - c_raw, m * 1000.0 - base, places=12)

    def test_a_concave_response_has_no_concavity_violation(self):
        """A concave curve translates to a concave gain, up to float noise at a collinear triple.

        The prescribed grid returns 2.8e-17 rather than an exact ``0.0``: ``evaluate`` sums
        ``slope * x + intercept`` per point, and three points on one affine piece are only
        collinear to within rounding. The method applies no tolerance by design — the caller sets
        the scale — so the caller is where the noise floor is named.
        """

        violation = self._response().stage_gain_concavity_violation(
            day=30,
            cumulative_light_mol=1000.0,
            stage_light_grid=tuple(300.0 * i for i in range(11)),
        )
        self.assertLess(violation, 1e-12)
        # and exactly zero where the arithmetic is exact
        exact = YieldResponse(
            curves=(
                YieldCurve(
                    day=1,
                    cumulative_light_mol=(0.0, 1.0, 2.0),
                    cumulative_yield_kg_m2=(0.0, 0.30, 0.40),
                ),
                YieldCurve(
                    day=2,
                    cumulative_light_mol=(0.0, 1.0, 2.0),
                    cumulative_yield_kg_m2=(0.0, 0.50, 0.60),
                ),
            )
        )
        self.assertEqual(
            exact.stage_gain_concavity_violation(
                day=1, cumulative_light_mol=0.0, stage_light_grid=(0.0, 0.5, 1.0, 1.5)
            ),
            0.0,
        )

    def test_an_accelerating_response_is_flagged_on_the_stage_control(self):
        """A plant whose response accelerates must show up on the stage axis too."""

        response = YieldResponse(
            curves=(
                YieldCurve(
                    day=1,
                    cumulative_light_mol=(1.0, 2.0, 3.0),
                    cumulative_yield_kg_m2=(0.0, 0.10, 0.15),
                ),
                YieldCurve(
                    day=2,
                    cumulative_light_mol=(1.0, 2.0, 3.0),
                    cumulative_yield_kg_m2=(0.0, 0.10, 0.40),  # accelerating
                ),
            )
        )
        self.assertGreater(
            response.stage_gain_concavity_violation(
                day=1,
                cumulative_light_mol=1.0,
                stage_light_grid=(0.0, 0.5, 1.0, 1.5, 2.0),
            ),
            0.0,
        )

    def test_a_grid_reaching_below_the_measured_range_is_rejected(self):
        """Below ``lo`` the clamp invents a convex kink that is not the plant's."""

        response = self._response()
        with self.assertRaises(ValueError):
            response.stage_gain_concavity_violation(
                day=30,
                cumulative_light_mol=1000.0,
                stage_light_grid=(-200.0, -100.0, 0.0, 100.0),
            )
        with self.assertRaises(ValueError):
            response.stage_gain_concavity_violation(
                day=30, cumulative_light_mol=1000.0, stage_light_grid=(0.0, 300.0)
            )
        with self.assertRaises(ValueError):
            response.stage_gain_concavity_violation(
                day=30,
                cumulative_light_mol=1000.0,
                stage_light_grid=(0.0, 300.0, 1000.0),
            )

    def test_a_declining_tail_above_the_measured_range_is_rejected(self):
        """A photoinhibition tail clamped flat would read as plant curvature; it is the clamp."""

        anchor = YieldCurve(
            day=1,
            cumulative_light_mol=(0.0, 1.0, 2.0),
            cumulative_yield_kg_m2=(0.0, 0.30, 0.40),
        )
        declining = YieldCurve(
            day=2,
            cumulative_light_mol=(0.0, 1.0, 2.0),
            cumulative_yield_kg_m2=(0.0, 0.50, 0.40),  # falling last segment
        )
        self.assertTrue(declining.is_concave())
        grid = (0.0, 1.0, 2.0, 3.0)
        with self.assertRaises(ValueError):
            YieldResponse(curves=(anchor, declining)).stage_gain_concavity_violation(
                day=1, cumulative_light_mol=0.0, stage_light_grid=grid
            )
        rising = YieldCurve(
            day=2,
            cumulative_light_mol=(0.0, 1.0, 2.0),
            cumulative_yield_kg_m2=(0.0, 0.50, 0.60),
        )
        self.assertEqual(
            YieldResponse(curves=(anchor, rising)).stage_gain_concavity_violation(
                day=1, cumulative_light_mol=0.0, stage_light_grid=grid
            ),
            0.0,
        )
        # and the saturating fixture, whose final slope is positive, also clears its own hi
        self.assertLess(
            self._response().stage_gain_concavity_violation(
                day=30,
                cumulative_light_mol=3000.0,
                stage_light_grid=(0.0, 500.0, 1000.0, 1500.0),
            ),
            1e-12,
        )

    def test_the_stage_gains_telescope_to_the_anchored_prediction(self):
        """Consecutive gains sum to the cumulative increment, so ``B`` is a pure accumulator.

        ``gain_t`` never reads realized biomass ``B_t`` — only banked light — so substituting the
        stage form for the cumulative one recovers the anchoring correction exactly through the
        telescoping sum, with no dependence on the state path that produced ``B``.
        """

        def saturating_yield(light_mol):
            return 0.02 * light_mol / (light_mol + 100.0)

        levels = (0.0, 50.0, 100.0, 200.0)
        solar = tuple(10.0 * d for d in range(8))
        built = response_from_constant_level_runs(
            cumulative_solar_mol=solar,
            lamp_levels_w_m2=levels,
            daily_yield_kg_m2=tuple(
                tuple(saturating_yield(solar[d] + 0.2 * lamp * d) for d in range(8))
                for lamp in levels
            ),
            light_w_to_mol_m2_day=0.2,
        )
        response = YieldResponse(curves=built.curves[4:7])
        self.assertEqual([c.day for c in response.curves], [5, 6, 7])
        self.assertEqual(response.non_concave_days(), ())

        light_at_5, stage_5, stage_6 = 100.0, 30.0, 40.0
        telescoped = response.stage_gain(
            day=5, cumulative_light_mol=light_at_5, stage_light_mol=stage_5
        ) + response.stage_gain(
            day=6,
            cumulative_light_mol=light_at_5 + stage_5,
            stage_light_mol=stage_6,
        )
        self.assertAlmostEqual(
            telescoped,
            response.curve_for_day(7).evaluate(light_at_5 + stage_5 + stage_6)
            - response.curve_for_day(5).evaluate(light_at_5),
            places=9,
        )


class StageGainCurvatureTest(unittest.TestCase):
    """Curvature of the stage transition in the state, and in ``(state, control)`` jointly.

    ``gain_t(L, l) = f_{t+1}(L + l) − f_t(L)`` is a **difference** of concave functions. Concavity
    in the control is inherited by translation and cannot fail on concave curves — that is what
    ``StageGainTest`` above measures. These are the axes that can fail, and on this family they do.
    """

    def _saturating_response(self, n_days=8):
        """A saturating family, sampled the way ``_measure_yield_response`` samples the plant.

        ``y_i(d) = 0.30·(1 − exp(−0.004·L_i(d)))`` with ``L_i(d) = 5.0·d + 0.2·lamp_i·d`` over lamp
        levels ``(0, 24, 48, 72, 96, 120)`` — the same analytic form Plan 01-03's reduced instance
        uses, so the two plans' numbers are directly comparable. Every day comes out concave, so
        anything these diagnostics report is curvature of the *stage transition*, not of a curve.
        """

        lamp_levels_w_m2 = (0.0, 24.0, 48.0, 72.0, 96.0, 120.0)
        cumulative_solar_mol = tuple(5.0 * d for d in range(n_days + 1))
        return response_from_constant_level_runs(
            cumulative_solar_mol=cumulative_solar_mol,
            lamp_levels_w_m2=lamp_levels_w_m2,
            daily_yield_kg_m2=tuple(
                tuple(
                    0.30 * (1.0 - exp(-0.004 * (5.0 * d + 0.2 * lamp * d)))
                    for d in range(n_days + 1)
                )
                for lamp in lamp_levels_w_m2
            ),
            light_w_to_mol_m2_day=0.2,
        )

    def _affine_base_response(self):
        """A response whose day-``t`` curve is affine, so ``−f_t(L)`` is linear rather than convex.

        Two sample points make ``f_1`` a single line of slope ``0.25``; ``f_2`` is concave with
        slopes ``(0.5, 0.25, 0.0625)``. Every sample, slope and intercept is a dyadic rational, so
        the second differences are differences of *identical* floats and the diagnostics can be
        asserted against an exact ``0.0`` rather than against a noise floor.
        """

        return YieldResponse(
            curves=(
                YieldCurve(
                    day=1,
                    cumulative_light_mol=(0.0, 8.0),
                    cumulative_yield_kg_m2=(0.0, 2.0),
                ),
                YieldCurve(
                    day=2,
                    cumulative_light_mol=(0.0, 2.0, 4.0, 8.0),
                    cumulative_yield_kg_m2=(0.0, 1.0, 1.5, 1.75),
                ),
            )
        )

    def test_the_state_axis_is_flat_at_the_transplant(self):
        """At ``day = 0`` there is no convex term, so the state axis cannot curve upward.

        ``f_0 ≡ 0`` by the transplant convention, so ``gain_0(L, l) = f_1(L + l)`` — the concave
        curve alone, with nothing subtracted. Measured: exactly ``0.0``. Asserted against the
        ``1e-12`` noise floor rather than ``== 0.0`` because the value is a difference of
        ``evaluate`` calls whose slopes are not binary-exact; see Plan 01-01's Defect 2.
        """

        response = self._saturating_response()
        self.assertLess(
            response.stage_gain_state_curvature(
                day=0,
                cumulative_light_grid=(0.0, 2.0, 4.0, 6.0),
                stage_light_mol=6.0,
            ),
            1e-12,
        )

    def test_the_state_axis_curvature_is_measured_not_assumed(self):
        """Measured **6.040284756495748e-04** — positive, so the gain is convex in the state here.

        Grid: ``day=5``, ``cumulative_light_grid=(30, 50, 70, 90, 110, 130)`` mol (uniform, inside
        curve 5's measured range ``[25, 145]``), ``stage_light_mol=20.0`` (so ``L + l`` stays
        inside curve 6's ``[30, 174]``). Against a stage gain of order ``3.02e-02`` kg/m² that is
        about **2 %** of the quantity being differenced — fifteen orders of magnitude above the
        ``1e-12`` float noise floor, so it is plant-and-formulation structure, not rounding.

        This is the sign the algebra predicts. For a saturating ``φ``, ``φ''`` is negative and
        *increasing* toward zero, so ``φ''(L + l) − φ''(L) > 0`` for ``l > 0``: the difference of
        two concave functions curves upward in the state. It is a finding, not a defect.
        """

        curvature = self._saturating_response().stage_gain_state_curvature(
            day=5,
            cumulative_light_grid=(30.0, 50.0, 70.0, 90.0, 110.0, 130.0),
            stage_light_mol=20.0,
        )
        self.assertTrue(isfinite(curvature))
        self.assertGreaterEqual(curvature, 0.0)
        # pinned so a later change that silently returns 0.0 cannot hide the finding
        self.assertGreater(curvature, 1e-12)

    def test_the_joint_violation_is_measured_not_assumed(self):
        """Measured **2.4746008210791287e-03** — the stage transition is **not** jointly concave.

        Grids: ``day=5``, ``cumulative_light_grid=(30, 50, 70, 90, 110)`` mol and
        ``stage_light_grid=(10, 20, 30, 40, 50)`` mol, so every sampled ``L + l`` lies in
        ``[40, 160]`` — inside curve 6's measured range ``[30, 174]`` at both ends, and no value is
        produced by a clamp.

        Against a stage gain of order ``3.02e-02`` kg/m² this is about **8 %**. Decomposing the
        pair set on these very grids shows where it comes from:

        ===============  ==========================  ==========================================
        pairs            largest violation           attained at
        ===============  ==========================  ==========================================
        pure control     ``6.938893903907228e-18``   noise floor — concave, as it must be
        pure state       ``6.309789208251843e-04``   ``L`` 30 → 110 at ``l = 30``
        **mixed**        ``2.4746008210791287e-03``  ``(30, 50)`` and ``(110, 10)``, mid ``(70, 30)``
        ===============  ==========================  ==========================================

        The maximum is on the **anti-diagonal**, four times worse than the best axis-aligned pair
        and fourteen orders of magnitude above the control axis. That is precisely the cross term
        an axis-aligned second difference cannot see, and precisely what an indefinite Hessian
        looks like. This is evidence the stage transition is not jointly concave on this family —
        a finding for the R1 gate, not a failure of the test.
        """

        violation = self._saturating_response().stage_gain_joint_violation(
            day=5,
            cumulative_light_grid=(30.0, 50.0, 70.0, 90.0, 110.0),
            stage_light_grid=(10.0, 20.0, 30.0, 40.0, 50.0),
        )
        self.assertTrue(isfinite(violation))
        self.assertGreaterEqual(violation, 0.0)
        # pinned for the same reason as the state axis above
        self.assertGreater(violation, 1e-12)

    def test_a_purely_concave_state_dependence_reports_zero(self):
        """The control experiment: an affine ``f_t`` leaves nothing to report, and nothing is.

        With ``f_1`` affine, ``−f_1(L)`` is linear, so ``gain_1`` is ``f_2`` composed with a linear
        map — concave on both axes and jointly. Both diagnostics measure **exactly 0.0** here, on
        arithmetic that is exactly representable, so the readings above are trustworthy: the method
        is not manufacturing the violation it reports.
        """

        response = self._affine_base_response()
        grid = (0.0, 1.0, 2.0, 3.0, 4.0)
        self.assertEqual(
            response.stage_gain_state_curvature(
                day=1, cumulative_light_grid=grid, stage_light_mol=2.0
            ),
            0.0,
        )
        self.assertEqual(
            response.stage_gain_joint_violation(
                day=1, cumulative_light_grid=grid, stage_light_grid=grid
            ),
            0.0,
        )

    def test_axis_wise_concavity_does_not_imply_joint_concavity(self):
        """Control axis **1.3877787807814457e-17**; joint **2.4746008210791287e-03**.

        Same family, same day, same control grid ``(10, 20, 30, 40, 50)`` mol at
        ``cumulative_light_mol=30.0``. Plan 01-01's control-axis check sits on the float noise
        floor — it reports concave, as it structurally must — while the joint check on the very
        same points is fourteen orders of magnitude larger and positive.

        That pair is exactly why Plan 01-01's check alone would not have settled R1: a Phase 1 gate
        reading only the control axis would have reported CONCAVE and licensed Phases 5-7 on
        evidence that never tested the property SDDP actually needs.
        """

        response = self._saturating_response()
        stage_light_grid = (10.0, 20.0, 30.0, 40.0, 50.0)
        control_axis = response.stage_gain_concavity_violation(
            day=5, cumulative_light_mol=30.0, stage_light_grid=stage_light_grid
        )
        joint = response.stage_gain_joint_violation(
            day=5,
            cumulative_light_grid=(30.0, 50.0, 70.0, 90.0, 110.0),
            stage_light_grid=stage_light_grid,
        )
        self.assertLess(control_axis, 1e-12)
        self.assertGreaterEqual(joint, 0.0)
        self.assertGreater(joint, control_axis)

    def test_a_grid_below_either_curve_is_rejected(self):
        """The state axis reads both curves, so either low-side clamp can invent curvature.

        Curve 5 starts at ``lo = 25`` mol and curve 6 at ``lo = 30`` mol, so the two rejections are
        reachable independently and the messages must say which curve was breached.
        """

        response = self._saturating_response()
        with self.assertRaises(ValueError) as below_base:
            response.stage_gain_state_curvature(
                day=5,
                cumulative_light_grid=(20.0, 40.0, 60.0, 80.0),  # 20 < curve 5's lo of 25
                stage_light_mol=20.0,
            )
        with self.assertRaises(ValueError) as below_next:
            response.stage_gain_state_curvature(
                day=5,
                cumulative_light_grid=(25.0, 45.0, 65.0, 85.0),
                stage_light_mol=2.0,  # 25 + 2 < curve 6's lo of 30
            )
        self.assertIn("curve 5", str(below_base.exception))
        self.assertIn("curve 6", str(below_next.exception))
        self.assertNotEqual(str(below_base.exception), str(below_next.exception))
        # and the joint form guards the same two clamps
        with self.assertRaises(ValueError):
            response.stage_gain_joint_violation(
                day=5,
                cumulative_light_grid=(20.0, 40.0, 60.0),
                stage_light_grid=(20.0, 40.0, 60.0),
            )

    def test_short_grids_are_rejected_on_both_axes(self):
        """A midpoint pair needs three points; two points admit no interior midpoint at all."""

        response = self._saturating_response()
        with self.assertRaises(ValueError):
            response.stage_gain_joint_violation(
                day=5,
                cumulative_light_grid=(30.0, 50.0),
                stage_light_grid=(10.0, 20.0, 30.0),
            )
        with self.assertRaises(ValueError):
            response.stage_gain_joint_violation(
                day=5,
                cumulative_light_grid=(30.0, 50.0, 70.0),
                stage_light_grid=(10.0, 20.0),
            )
        with self.assertRaises(ValueError):
            response.stage_gain_state_curvature(
                day=5, cumulative_light_grid=(30.0, 50.0), stage_light_mol=20.0
            )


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


class DailyYieldResponseTest(unittest.TestCase):
    """The candidate transition that drops cumulative light from the state.

    ``B_{t+1} = B_t + g_t(l_t)``, with ``g_d`` fitted by differencing the *same* constant-level
    runs the cumulative form is built from. Everything below is about whether that differencing
    is sound and what it costs, never about whether the state enters affinely — it does, by
    inspection of the formula, and measuring a theorem proves nothing.
    """

    def _build(self, **over):
        """Same fixture shape as :class:`BuildFromMeasuredRunsTest`, same argument meanings.

        ``daily_yield_kg_m2[i][d]`` is run ``i``'s **cumulative** yield at day ``d`` here too —
        the differencing is the constructor's job, not the caller's.
        """

        kwargs = dict(
            cumulative_solar_mol=(0.0, 10.0, 25.0),
            lamp_levels_w_m2=(0.0, 100.0),
            daily_yield_kg_m2=((0.0, 0.01, 0.03), (0.0, 0.05, 0.12)),
            light_w_to_mol_m2_day=0.2,
        )
        kwargs.update(over)
        return daily_response_from_constant_level_runs(**kwargs)

    def _concave_fixture(self, **over):
        """Three days whose differenced samples are concave, for the identities that need it."""

        return self._build(
            cumulative_solar_mol=(0.0, 10.0, 25.0, 45.0),
            lamp_levels_w_m2=(0.0, 100.0, 200.0),
            daily_yield_kg_m2=(
                (0.0, 0.01, 0.03, 0.06),
                (0.0, 0.05, 0.12, 0.20),
                (0.0, 0.07, 0.17, 0.28),
            ),
            **over,
        )

    def _saturating_runs(self, decay):
        """A saturating family sampled the way ``_measure_yield_response`` samples the plant.

        ``y_i(d) = 0.30·(1 − exp(−decay·L_i(d)))`` with ``L_i(d) = 5·d + 0.2·lamp_i·d`` over the
        study's own lamp levels ``(0, 24, 48, 72, 96, 120)`` — the same analytic form
        ``StageGainCurvatureTest`` uses, so the numbers are directly comparable. ``decay`` sets how
        fast the plant's curvature decays, which is exactly the quantity the differencing is
        sensitive to.
        """

        lamps = (0.0, 24.0, 48.0, 72.0, 96.0, 120.0)
        solar = tuple(5.0 * d for d in range(9))
        return dict(
            cumulative_solar_mol=solar,
            lamp_levels_w_m2=lamps,
            daily_yield_kg_m2=tuple(
                tuple(
                    0.30 * (1.0 - exp(-decay * (solar[d] + 0.2 * lamp * d)))
                    for d in range(9)
                )
                for lamp in lamps
            ),
            light_w_to_mol_m2_day=0.2,
        )

    def test_daily_light_is_the_days_solar_plus_that_days_lamp(self):
        """No factor of ``d`` on the lamp term: a constant-level run lights the same every day."""

        response = self._build()
        self.assertIsInstance(response, DailyYieldResponse)
        self.assertIsInstance(response.curve_for_day(1), DailyYieldCurve)
        self.assertEqual([c.day for c in response.curves], [1, 2])
        for got, want in zip(response.curve_for_day(1).daily_light_mol, (10.0, 30.0)):
            self.assertAlmostEqual(got, want)
        for got, want in zip(response.curve_for_day(2).daily_light_mol, (15.0, 35.0)):
            self.assertAlmostEqual(got, want)

    def test_daily_gain_is_the_difference_of_the_cumulative_runs(self):
        """The constructor takes cumulative trajectories and differences them itself."""

        response = self._build()
        for got, want in zip(response.curve_for_day(1).daily_gain_kg_m2, (0.01, 0.05)):
            self.assertAlmostEqual(got, want)
        for got, want in zip(response.curve_for_day(2).daily_gain_kg_m2, (0.02, 0.07)):
            self.assertAlmostEqual(got, want)

    def test_the_stage_gain_takes_no_cumulative_light(self):
        """The structural difference from the incumbent form, asserted rather than commented.

        ``YieldResponse.stage_gain`` needs ``cumulative_light_mol`` because it differences two
        cumulative curves; this one reads a single daily curve and needs only the control. That
        absence is what removes light from the planner's state, and with it the
        difference-of-concave-functions structure Phase 1 refuted — so it is worth a test that
        fails loudly if the parameter is ever reintroduced.
        """

        response = self._build()
        self.assertAlmostEqual(response.stage_gain(day=1, stage_light_mol=30.0), 0.05)
        with self.assertRaises(TypeError):
            response.stage_gain(day=1, cumulative_light_mol=10.0, stage_light_mol=30.0)
        # the incumbent still requires it, so the two forms cannot be confused
        with self.assertRaises(TypeError):
            YieldResponse(curves=(_saturating(1),)).stage_gain(
                day=0, stage_light_mol=100.0
            )

    def test_the_segment_minimum_reproduces_the_daily_gain(self):
        """The LP-representability identity, on a fixture whose daily samples are concave."""

        response = self._concave_fixture()
        self.assertEqual(response.non_concave_days(), ())
        for day in (1, 2, 3):
            pieces = response.stage_gain_segments(day=day)
            curve = response.curve_for_day(day)
            for x, y in zip(curve.daily_light_mol, curve.daily_gain_kg_m2):
                self.assertAlmostEqual(min(m * x + c for m, c in pieces), y, places=9)
            # and once between two samples, where the pieces have to do real work
            midpoint = 0.5 * (curve.daily_light_mol[0] + curve.daily_light_mol[1])
            self.assertAlmostEqual(
                min(m * midpoint + c for m, c in pieces),
                response.stage_gain(day=day, stage_light_mol=midpoint),
                places=9,
            )

    def test_concavity_is_reported_not_enforced(self):
        """A day whose gains accelerate with light is returned and flagged, never rejected.

        Day 1's gains ``(0.01, 0.02, 0.10)`` over daily light ``(10, 30, 50)`` have slopes
        ``(5.0e-04, 4.0e-03)`` — accelerating. Day 2's are exactly linear, so only day 1 is
        reported, and ``stage_gain_concavity_violation`` puts a magnitude on it: **0.07** on the
        grid ``(10, 20, 30, 40, 50)``, against gains of order ``0.1``. Day 2 returns exactly
        ``0.0``.
        """

        accelerating = self._build(
            lamp_levels_w_m2=(0.0, 100.0, 200.0),
            daily_yield_kg_m2=(
                (0.0, 0.01, 0.03),
                (0.0, 0.02, 0.05),
                (0.0, 0.10, 0.14),
            ),
        )
        self.assertEqual(accelerating.non_concave_days(), (1,))
        self.assertAlmostEqual(
            accelerating.stage_gain_concavity_violation(
                day=1, stage_light_grid=(10.0, 20.0, 30.0, 40.0, 50.0)
            ),
            0.07,
            places=12,
        )
        self.assertEqual(
            accelerating.stage_gain_concavity_violation(
                day=2, stage_light_grid=(15.0, 25.0, 35.0, 45.0, 55.0)
            ),
            0.0,
        )
        # the grid validator is shared with the cumulative form and rejects the same shapes
        with self.assertRaises(ValueError):
            accelerating.stage_gain_concavity_violation(
                day=1, stage_light_grid=(10.0, 20.0)
            )
        with self.assertRaises(ValueError):
            accelerating.stage_gain_concavity_violation(
                day=1, stage_light_grid=(10.0, 20.0, 50.0)
            )

    def test_predict_cumulative_sums_the_stage_gains(self):
        """``B_T = Σ g_t(l_t)`` — and a path past the last measured curve is refused."""

        response = self._concave_fixture()
        path = (30.0, 35.0, 40.0)
        self.assertAlmostEqual(
            response.predict_cumulative_kg_m2(daily_light_mol=path),
            sum(
                response.stage_gain(day=1 + i, stage_light_mol=light)
                for i, light in enumerate(path)
            ),
            places=9,
        )
        with self.assertRaises(ValueError) as too_long:
            response.predict_cumulative_kg_m2(daily_light_mol=path + (45.0,))
        message = str(too_long.exception)
        self.assertIn("day 4", message)
        self.assertIn("day 3", message)
        # offsetting the first day shortens what fits, by the same arithmetic
        with self.assertRaises(ValueError):
            response.predict_cumulative_kg_m2(daily_light_mol=path, first_day=2)

    def test_the_forms_agree_only_where_the_daily_samples_are_concave(self):
        """The telescoping identity at **every** fitted lamp level, not just at an extreme one.

        Both responses are built from one identical call, so any disagreement is functional form
        and nothing else. The daily form predicts by summing eight stage gains along the constant
        path; the cumulative form reads ``curve_for_day(8).evaluate(total light)``.

        Measured, ``|daily − cumulative|`` in kg/m² at lamp levels ``(0, 24, 48, 72, 96, 120)``:

        ==========================  =========  =========  =========  =========  =========  =========
        fixture                     0          24         48         72         96         120
        ==========================  =========  =========  =========  =========  =========  =========
        concave daily (decay 4e-3)  0.0e+00    0.0e+00    0.0e+00    0.0e+00    0.0e+00    0.0e+00
        non-concave  (decay 2e-2)   0.0e+00    9.158e-03  6.582e-03  2.593e-03  2.277e-03  0.0e+00
        ==========================  =========  =========  =========  =========  =========  =========

        The two extremes agree at ``0.0e+00`` on **both** fixtures, including the one where the
        identity demonstrably fails — because they are the first and last sample of every curve,
        where ``evaluate()`` clamps and returns the stored value verbatim. A test stated at the
        highest lamp level alone would pass by construction and prove nothing. The interior levels
        are where the question lives: the identity holds exactly while the *differenced* samples
        are concave, and once they are not, ``evaluate()``'s minimum over segment lines dips below
        the interior nodes and the daily form under-predicts by up to ``9.2e-03`` kg/m² — about
        **3.9 %** of the cumulative form's ``0.237`` at that level. That gap is the daily form's
        LP-representability loss; Plan 02-03 reports it.

        Note which fixture is which: the cumulative curves are concave on **both** (``()`` from
        ``YieldResponse.non_concave_days`` either way), while the differenced daily curves are
        concave only on the slower-decaying one. Faster saturation breaks the daily form and leaves
        the cumulative form untouched, exactly as ``g_d'' = d²·f''(L_d) − (d−1)²·f''(L_{d−1})``
        predicts.
        """

        for decay, want_non_concave, want_interior_agreement in (
            (0.004, (), True),
            (0.02, (5, 6, 7, 8), False),
        ):
            kwargs = self._saturating_runs(decay)
            cumulative = response_from_constant_level_runs(**kwargs)
            daily = daily_response_from_constant_level_runs(**kwargs)
            with self.subTest(decay=decay):
                self.assertEqual(cumulative.non_concave_days(), ())
                self.assertEqual(daily.non_concave_days(), want_non_concave)

                differences = []
                for i, lamp in enumerate(kwargs["lamp_levels_w_m2"]):
                    path = tuple(
                        daily.curve_for_day(day).daily_light_mol[i]
                        for day in range(1, 9)
                    )
                    predicted = daily.predict_cumulative_kg_m2(daily_light_mol=path)
                    reference = cumulative.curve_for_day(8).evaluate(
                        kwargs["cumulative_solar_mol"][8] + 0.2 * lamp * 8
                    )
                    differences.append(abs(predicted - reference))

                # the two extremes are clamped on both fixtures, so they agree either way
                self.assertAlmostEqual(differences[0], 0.0, places=12)
                self.assertAlmostEqual(differences[-1], 0.0, places=12)
                for level, difference in zip(
                    kwargs["lamp_levels_w_m2"][1:-1], differences[1:-1]
                ):
                    if want_interior_agreement:
                        self.assertAlmostEqual(difference, 0.0, places=9)
                    else:
                        self.assertGreater(difference, 1e-3, msg=f"lamp {level}")
                if not want_interior_agreement:
                    self.assertAlmostEqual(max(differences), 9.157885413616507e-03)

    def test_a_declining_day_is_permitted_and_reported(self):
        """Gains that fall with light, even to negative, are permitted; only acceleration flags.

        Observed on day-1 gains ``(0.05, 0.03, 0.00)`` and day-2 gains ``(0.04, 0.03, −0.01)``:
        the response constructs, ``non_concave_days()`` returns ``()``, and the negative day-2 gain
        at the top lamp level survives untouched — there is no ``max(0.0, …)`` guard, so a plant
        that loses biomass under high lamp load is modelled rather than silently floored.

        A *decelerating* decline is a different matter: gains ``(0.05, 0.01, −0.02)`` have slopes
        ``(−2.0e-03, −1.5e-03)``, which rise, and that day **is** reported. Concavity is about
        acceleration, not about sign, and the diagnostic behaves accordingly.
        """

        declining = self._build(
            lamp_levels_w_m2=(0.0, 100.0, 200.0),
            daily_yield_kg_m2=(
                (0.0, 0.05, 0.09),
                (0.0, 0.03, 0.06),
                (0.0, 0.00, -0.01),
            ),
        )
        self.assertEqual(declining.non_concave_days(), ())
        self.assertAlmostEqual(declining.curve_for_day(2).daily_gain_kg_m2[2], -0.01)
        self.assertAlmostEqual(declining.stage_gain(day=2, stage_light_mol=55.0), -0.01)

        decelerating = self._build(
            lamp_levels_w_m2=(0.0, 100.0, 200.0),
            daily_yield_kg_m2=(
                (0.0, 0.05, 0.09),
                (0.0, 0.01, 0.04),
                (0.0, -0.02, 0.01),
            ),
        )
        self.assertIn(1, decelerating.non_concave_days())

    def test_the_constructor_rejects_what_the_cumulative_one_rejects(self):
        """Identical arguments must mean identical preconditions, or the forms diverge silently."""

        for over in (
            dict(lamp_levels_w_m2=(100.0, 0.0)),
            dict(lamp_levels_w_m2=(0.0,), daily_yield_kg_m2=((0.0, 0.01, 0.03),)),
            dict(daily_yield_kg_m2=((0.0, 0.01, 0.03),)),
            dict(cumulative_solar_mol=(0.0,), daily_yield_kg_m2=((0.0,), (0.0,))),
        ):
            with self.subTest(over=over):
                with self.assertRaises(ValueError) as daily_error:
                    self._build(**over)
                kwargs = dict(
                    cumulative_solar_mol=(0.0, 10.0, 25.0),
                    lamp_levels_w_m2=(0.0, 100.0),
                    daily_yield_kg_m2=((0.0, 0.01, 0.03), (0.0, 0.05, 0.12)),
                    light_w_to_mol_m2_day=0.2,
                )
                kwargs.update(over)
                with self.assertRaises(ValueError) as cumulative_error:
                    response_from_constant_level_runs(**kwargs)
                self.assertEqual(
                    str(daily_error.exception), str(cumulative_error.exception)
                )

    def test_trajectories_are_truncated_to_the_shortest(self):
        """Same ``n_days`` derivation as the cumulative constructor, on the same arguments."""

        response = self._build(daily_yield_kg_m2=((0.0, 0.01, 0.03), (0.0, 0.05)))
        self.assertEqual([c.day for c in response.curves], [1])

    def test_an_empty_or_unordered_response_is_rejected(self):
        """The container's own preconditions, mirroring :class:`YieldResponse`."""

        curve = DailyYieldCurve(
            day=1, daily_light_mol=(10.0, 30.0), daily_gain_kg_m2=(0.01, 0.05)
        )
        later = DailyYieldCurve(
            day=2, daily_light_mol=(15.0, 35.0), daily_gain_kg_m2=(0.02, 0.07)
        )
        with self.assertRaises(ValueError):
            DailyYieldResponse(curves=())
        with self.assertRaises(ValueError):
            DailyYieldResponse(curves=(later, curve))
        with self.assertRaises(ValueError):
            DailyYieldResponse(curves=(curve, curve))
        with self.assertRaises(ValueError):
            DailyYieldCurve(
                day=1, daily_light_mol=(30.0, 10.0), daily_gain_kg_m2=(0.01, 0.05)
            )
        with self.assertRaises(KeyError):
            DailyYieldResponse(curves=(curve,)).curve_for_day(9)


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
