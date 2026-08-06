"""Concave piecewise-linear yield response, measured on the plant rather than assumed linear.

The planning LP historically modelled production as ``biomass = a · DLI`` with a single fitted
coefficient. Measured on the simulator over a 120-day cycle at six supplemental-light levels, that
form is wrong in two ways:

* **It saturates.** The marginal return falls by a factor of ten across the lamp range
  (4.50e-04 → 4.56e-05 kg/mol). No choice of ``a`` fits both ends.
* **It is path dependent.** Three trajectories carrying *identical* total light — constant,
  front-loaded, back-loaded — produce final yields spread over **58 %**. Cumulative light is not
  a sufficient statistic for cumulative yield.

This module addresses the first exactly and the second honestly. The response is stored as one
concave piecewise-linear curve **per day of the cycle**, fitted from constant-level trajectories,
because a single curve pooled across days does not hold either (65 % discrepancy at equal
cumulative light). Concavity is what keeps the planner an LP: ``y ≤ mᵢ·D + cᵢ`` over the affine
pieces is exactly the concave interpolant, and ``y ≥ target`` against a concave ``y`` is a convex
constraint.

The path dependence is **not** removed by this. It is a declared bias of the surrogate family,
quantified by :func:`path_dependence_bias`, and mitigated the way a receding-horizon controller is
meant to mitigate model error: the curve supplies the *shape* of future growth while the *level*
is re-anchored on the realized state at every replan (:meth:`YieldResponse.anchored_segments`).
A planner that commits smooth profiles stays near the fitted family; one that commits extreme
ones does not, and :func:`profile_departure` measures which it did.
"""

from __future__ import annotations

from dataclasses import dataclass


def _validate_uniform_grid(
    grid: tuple[float, ...], *, name: str, too_short: str
) -> None:
    """Shared precondition for any grid a second difference or a midpoint pair is taken over.

    The same three checks :meth:`YieldResponse.stage_gain_concavity_violation` applies inline:
    at least three points, strictly increasing, and evenly spaced to within ``1e-9`` of the widest
    spacing. Even spacing is required because the curvature diagnostics return **unnormalised**
    second differences, which are only comparable point to point on a uniform grid; and midpoint
    Jensen pairs only land back on the grid when the spacing is constant.
    """

    if len(grid) < 3:
        raise ValueError(too_short)
    spacings = tuple(b - a for a, b in zip(grid, grid[1:]))
    if any(s <= 0.0 for s in spacings):
        raise ValueError(f"{name} must be strictly increasing")
    if max(spacings) - min(spacings) > 1e-9 * max(abs(s) for s in spacings):
        raise ValueError(
            f"{name} must be evenly spaced: a second difference is only comparable on a "
            "uniform grid"
        )


@dataclass(frozen=True)
class YieldCurve:
    """Cumulative yield against cumulative light on one day, as measured sample points.

    ``cumulative_light_mol`` must be increasing and ``cumulative_yield_kg_m2`` concave in it.
    """

    day: int
    cumulative_light_mol: tuple[float, ...]
    cumulative_yield_kg_m2: tuple[float, ...]

    def __post_init__(self) -> None:
        if len(self.cumulative_light_mol) != len(self.cumulative_yield_kg_m2):
            raise ValueError("light and yield samples must have equal length")
        if len(self.cumulative_light_mol) < 2:
            raise ValueError("need at least two samples to define a curve")
        if any(
            b <= a for a, b in zip(self.cumulative_light_mol, self.cumulative_light_mol[1:])
        ):
            raise ValueError("cumulative_light_mol must be strictly increasing")

    def is_concave(self, *, tolerance: float = 1e-9) -> bool:
        """Are the sampled marginal returns non-increasing?"""

        slopes = self.segment_slopes()
        return all(b <= a + tolerance for a, b in zip(slopes, slopes[1:]))

    def segment_slopes(self) -> tuple[float, ...]:
        return tuple(
            (y1 - y0) / (x1 - x0)
            for x0, x1, y0, y1 in zip(
                self.cumulative_light_mol,
                self.cumulative_light_mol[1:],
                self.cumulative_yield_kg_m2,
                self.cumulative_yield_kg_m2[1:],
            )
        )

    def segments(self) -> tuple[tuple[float, float], ...]:
        """The affine pieces ``(slope, intercept)`` whose minimum is the concave interpolant.

        For a concave sample the extended segment lines all lie above the interpolant outside
        their own interval, so ``min`` over them reproduces it exactly — which is what makes
        ``y ≤ slope·D + intercept`` for every piece an LP-representable concave upper bound.
        """

        out = []
        for slope, x0, y0 in zip(
            self.segment_slopes(), self.cumulative_light_mol, self.cumulative_yield_kg_m2
        ):
            out.append((slope, y0 - slope * x0))
        return tuple(out)

    def evaluate(self, cumulative_light_mol: float) -> float:
        """The interpolant, clamped to the measured range (no extrapolation of a saturating fit)."""

        pieces = self.segments()
        lo, hi = self.cumulative_light_mol[0], self.cumulative_light_mol[-1]
        if cumulative_light_mol <= lo:
            return self.cumulative_yield_kg_m2[0]
        if cumulative_light_mol >= hi:
            return self.cumulative_yield_kg_m2[-1]
        return min(slope * cumulative_light_mol + intercept for slope, intercept in pieces)


@dataclass(frozen=True)
class YieldResponse:
    """One :class:`YieldCurve` per day of the cycle."""

    curves: tuple[YieldCurve, ...]

    def __post_init__(self) -> None:
        if not self.curves:
            raise ValueError("a yield response needs at least one curve")
        days = [c.day for c in self.curves]
        if days != sorted(set(days)):
            raise ValueError("curves must be unique and ordered by day")

    def curve_for_day(self, day: int) -> YieldCurve:
        for curve in self.curves:
            if curve.day == day:
                return curve
        raise KeyError(f"no measured curve for day {day}")

    def non_concave_days(self) -> tuple[int, ...]:
        return tuple(c.day for c in self.curves if not c.is_concave())

    def anchored_segments(
        self,
        *,
        day: int,
        realized_yield_kg_m2: float,
        realized_light_mol: float,
        replan_day: int,
    ) -> tuple[tuple[float, float], ...]:
        """Affine pieces for ``day``, shifted so the curve passes through the realized state.

        The measured curve predicts what a constant-level trajectory would have reached; the plant
        is wherever it actually is. Bounding future yield by the raw curve would carry the whole
        accumulated model error into the plan. Anchoring keeps only the *increment* the curve
        predicts from here on, which is the quantity a receding-horizon planner needs and the one
        least contaminated by past mismatch.
        """

        # Day 0 is the transplant: cumulative yield is zero by definition and no curve exists
        # for it (every level coincides there, so it carries no response information).
        predicted_now = (
            0.0
            if replan_day <= 0
            else self.curve_for_day(replan_day).evaluate(realized_light_mol)
        )
        offset = realized_yield_kg_m2 - predicted_now
        return tuple(
            (slope, intercept + offset) for slope, intercept in self.curve_for_day(day).segments()
        )

    def _predicted_cumulative_yield(self, *, day: int, cumulative_light_mol: float) -> float:
        """Cumulative yield the measured response predicts at the *start* of stage ``day``.

        Same convention as :meth:`anchored_segments` above: day 0 is the transplant, where
        cumulative yield is zero by definition and no curve exists (every level coincides there,
        so it carries no response information).
        """

        if day <= 0:
            return 0.0
        return self.curve_for_day(day).evaluate(cumulative_light_mol)

    def stage_gain(
        self, *, day: int, cumulative_light_mol: float, stage_light_mol: float
    ) -> float:
        """Yield increment ``f_{t+1}(L_t + l_t) − f_t(L_t)`` accrued over one day.

        ``day`` is the stage *start* day ``t``, ``cumulative_light_mol`` the light ``L_t`` banked
        up to and including it, and ``stage_light_mol`` the control ``l_t`` added during the stage.
        The curve read is therefore the one for ``day + 1``; a missing one raises :class:`KeyError`
        from :meth:`curve_for_day`.

        The planner today reads the response as a *cumulative* map. SDDP and affine decision rules
        need the per-stage transition instead, and this is it: the increment the measured response
        predicts over one day given the light already banked. At ``day <= 0`` the base is zero —
        the transplant, where cumulative yield is zero by definition.

        Both ends use :meth:`YieldCurve.evaluate`, so the value is clamped to the measured range
        rather than extrapolated off a saturating fit.
        """

        base = self._predicted_cumulative_yield(
            day=day, cumulative_light_mol=cumulative_light_mol
        )
        return (
            self.curve_for_day(day + 1).evaluate(cumulative_light_mol + stage_light_mol) - base
        )

    def stage_gain_segments(
        self, *, day: int, cumulative_light_mol: float
    ) -> tuple[tuple[float, float], ...]:
        """The affine pieces of :meth:`stage_gain`, **in the stage control** ``l_t``.

        ``L_t`` and ``f_t(L_t)`` are both constants of the stage, so the gain is simply curve
        ``day + 1`` translated: horizontally by ``L_t`` and vertically by ``−f_t(L_t)``. Each piece
        ``(slope, intercept)`` of that curve therefore becomes
        ``(slope, slope·L_t + intercept − f_t(L_t))``, and the minimum over the pieces evaluated at
        ``l`` reproduces the gain — which is what makes ``gain ≤ slope·l + intercept`` an
        LP-representable concave upper bound on the stage transition. Translation preserves
        curvature, so the gain is concave in ``l_t`` exactly when curve ``day + 1`` is concave.

        Like :meth:`YieldCurve.segments`, the pieces are **not** clamped while
        :meth:`stage_gain` is. The two forms therefore agree only while ``L_t + l`` stays inside
        the measured range of curve ``day + 1``: above it the gain goes flat while the segment
        minimum keeps rising along the flattest piece, and below it the gain goes flat while the
        segment minimum keeps falling.
        """

        base = self._predicted_cumulative_yield(
            day=day, cumulative_light_mol=cumulative_light_mol
        )
        return tuple(
            (slope, slope * cumulative_light_mol + intercept - base)
            for slope, intercept in self.curve_for_day(day + 1).segments()
        )

    def stage_gain_concavity_violation(
        self,
        *,
        day: int,
        cumulative_light_mol: float,
        stage_light_grid: tuple[float, ...],
    ) -> float:
        """Largest upward second difference of :meth:`stage_gain` over the stage control.

        Concavity in ``l_t`` is inherited *exactly* from curve ``day + 1``: the gain is that curve
        translated by two constants of the stage (see :meth:`stage_gain_segments`), and translation
        preserves curvature. A non-zero return therefore means the underlying measured curve is not
        concave there — the same condition :meth:`non_concave_days` reports, measured on the stage
        control instead of on cumulative light.

        A positive second difference is upward curvature, i.e. a violation; a concave stage gain
        returns exactly ``0.0``. The magnitude is returned raw — not normalised, not divided by the
        spacing, and with no tolerance applied — because only the caller knows the units of the
        instance it is probing and so only the caller can set the scale it is compared against.
        """

        if len(stage_light_grid) < 3:
            raise ValueError("need at least three grid points to form a second difference")
        spacings = tuple(
            b - a for a, b in zip(stage_light_grid, stage_light_grid[1:])
        )
        if any(s <= 0.0 for s in spacings):
            raise ValueError("stage_light_grid must be strictly increasing")
        if max(spacings) - min(spacings) > 1e-9 * max(abs(s) for s in spacings):
            raise ValueError(
                "stage_light_grid must be evenly spaced: a second difference is only "
                "comparable on a uniform grid"
            )

        next_curve = self.curve_for_day(day + 1)
        lo = next_curve.cumulative_light_mol[0]
        if cumulative_light_mol + stage_light_grid[0] < lo:
            raise ValueError(
                f"stage_light_grid reaches {cumulative_light_mol + stage_light_grid[0]} mol, "
                f"below the measured range of curve {day + 1} which starts at lo={lo} mol. "
                "evaluate() clamps flat below lo, so the gain would rise out of a flat stretch — "
                "a convex kink that is an artefact of the clamp, not a property of the plant. "
                "Offset the grid: lo grows with the day index, so a grid starting at 0.0 with "
                "cumulative_light_mol taken from day t is below lo of curve t+1 whenever light "
                "accumulates."
            )
        hi = next_curve.cumulative_light_mol[-1]
        if (
            next_curve.segment_slopes()[-1] < 0.0
            and cumulative_light_mol + stage_light_grid[-1] > hi
        ):
            raise ValueError(
                f"stage_light_grid reaches {cumulative_light_mol + stage_light_grid[-1]} mol, "
                f"above the measured range of curve {day + 1} which ends at hi={hi} mol, and "
                f"that curve's final segment slope is {next_curve.segment_slopes()[-1]} — "
                "declining. evaluate() clamps flat above hi, turning the falling tail into a flat "
                "one: a convex kink that is an artefact of the high-side clamp, not plant "
                "curvature. A non-negative final slope needs no such guard."
            )

        gains = tuple(
            self.stage_gain(
                day=day,
                cumulative_light_mol=cumulative_light_mol,
                stage_light_mol=stage_light_mol,
            )
            for stage_light_mol in stage_light_grid
        )
        return max(
            0.0,
            max(
                gains[i - 1] - 2.0 * gains[i] + gains[i + 1]
                for i in range(1, len(gains) - 1)
            ),
        )

    def _reject_grids_below_the_measured_range(
        self,
        *,
        day: int,
        lowest_cumulative_light_mol: float,
        lowest_total_light_mol: float,
    ) -> None:
        """Low-side clamp guard for the two curves the state axis reads.

        :meth:`stage_gain_concavity_violation` only had to guard curve ``day + 1``, because the
        control axis holds ``L_t`` fixed and so never moves the base term. The state axis moves
        **both** ends of ``f_{t+1}(L + l) − f_t(L)``, so either curve's clamp can manufacture
        curvature that is not the plant's, and both are checked here.
        """

        lo_next = self.curve_for_day(day + 1).cumulative_light_mol[0]
        if lowest_total_light_mol < lo_next:
            raise ValueError(
                f"the grid reaches {lowest_total_light_mol} mol of total light L+l, below the "
                f"measured range of curve {day + 1} which starts at lo={lo_next} mol. evaluate() "
                "clamps flat below lo, so the gain would rise out of a flat stretch — a convex "
                "kink that is an artefact of the clamp, not a property of the plant. Offset the "
                "grid: lo grows with the day index."
            )
        if day >= 1:
            lo_now = self.curve_for_day(day).cumulative_light_mol[0]
            if lowest_cumulative_light_mol < lo_now:
                raise ValueError(
                    f"the state grid starts at {lowest_cumulative_light_mol} mol, below the "
                    f"measured range of curve {day} which starts at lo={lo_now} mol. The state "
                    f"axis subtracts the base f_{day}(L), and evaluate() clamps that flat below "
                    "lo, so the subtracted term would stop falling where the plant's still does — "
                    "curvature manufactured by the clamp on the base, not by the plant. Offset "
                    "the grid: lo grows with the day index."
                )

    def stage_gain_state_curvature(
        self,
        *,
        day: int,
        cumulative_light_grid: tuple[float, ...],
        stage_light_mol: float,
    ) -> float:
        """Largest upward second difference of :meth:`stage_gain` over the **state** ``L_t``.

        ``gain_t(L, l) = f_{t+1}(L + l) − f_t(L)`` is a **difference** of concave functions. The
        first term is concave in ``L``; the second enters negated, so ``−f_t(L)`` is **convex** in
        ``L``. Their sum has no guaranteed sign of curvature, and that is the whole point of this
        method.

        Concavity in the *control* — what :meth:`stage_gain_concavity_violation` measures — is
        inherited by translation and therefore **cannot fail** whenever the measured curves are
        concave (see :meth:`stage_gain_segments`). It is the easy half of the question. This
        method measures the half that can fail.

        At ``day <= 0`` the base is ``f_0 ≡ 0`` (the transplant convention of
        :meth:`_predicted_cumulative_yield`), so the convex term is absent, the gain reduces to the
        concave ``f_1(L + l)`` alone, and the result is ``0.0`` by construction.

        Why it matters: SDDP needs the stage problem convex in ``(state, control)``. A positive
        return here is evidence against that, and so against the SDDP phases as currently scoped —
        it is a finding to record, not a defect to tune away. Like
        :meth:`stage_gain_concavity_violation` the magnitude is returned raw, with no tolerance
        applied, because only the caller knows the scale of the instance it is probing.
        """

        _validate_uniform_grid(
            cumulative_light_grid,
            name="cumulative_light_grid",
            too_short="need at least three grid points to form a second difference",
        )
        self._reject_grids_below_the_measured_range(
            day=day,
            lowest_cumulative_light_mol=cumulative_light_grid[0],
            lowest_total_light_mol=cumulative_light_grid[0] + stage_light_mol,
        )

        gains = tuple(
            self.stage_gain(
                day=day,
                cumulative_light_mol=cumulative_light_mol,
                stage_light_mol=stage_light_mol,
            )
            for cumulative_light_mol in cumulative_light_grid
        )
        return max(
            0.0,
            max(
                gains[i - 1] - 2.0 * gains[i] + gains[i + 1]
                for i in range(1, len(gains) - 1)
            ),
        )

    def stage_gain_joint_violation(
        self,
        *,
        day: int,
        cumulative_light_grid: tuple[float, ...],
        stage_light_grid: tuple[float, ...],
    ) -> float:
        """Largest midpoint-Jensen violation of :meth:`stage_gain` over ``(state, control)``.

        Concavity of a function of two variables requires
        ``0.5·(g(p) + g(q)) <= g((p + q)/2)`` for every pair of points ``p``, ``q`` — the midpoint
        Jensen inequality. The return is ``max(0.0, ...)`` over the measured left-minus-right
        differences, so a positive value **is** a measured violation of joint concavity.

        Checking each axis separately is not enough. A function can be concave along both
        coordinate directions and still fail joint concavity, because the cross term is invisible
        to axis-aligned second differences: an indefinite Hessian with a negative determinant is
        non-concave along a diagonal while both diagonal entries stay negative. SDDP needs the
        stage problem convex in ``(state, control)`` **jointly**, so this — not the pair of
        one-dimensional checks — is the property the gate has to test.

        Midpoints are taken **on grid points** rather than interpolated: pairs are enumerated with
        ``ia + ib`` even and ``ja + jb`` even, so ``((ia+ib)//2, (ja+jb)//2)`` indexes the lattice
        exactly. Nothing is evaluated off the sampled lattice, and the number is exactly what the
        samples support. The magnitude is returned raw and unnormalised, as everywhere else here.
        """

        too_short = "need at least three points per axis for a midpoint pair"
        _validate_uniform_grid(
            cumulative_light_grid, name="cumulative_light_grid", too_short=too_short
        )
        _validate_uniform_grid(
            stage_light_grid, name="stage_light_grid", too_short=too_short
        )
        self._reject_grids_below_the_measured_range(
            day=day,
            lowest_cumulative_light_mol=cumulative_light_grid[0],
            lowest_total_light_mol=cumulative_light_grid[0] + stage_light_grid[0],
        )

        # Cache the lattice once: the pair loop is O(n^4) and stage_gain is O(pieces) per call.
        lattice = tuple(
            tuple(
                self.stage_gain(
                    day=day,
                    cumulative_light_mol=cumulative_light_mol,
                    stage_light_mol=stage_light_mol,
                )
                for stage_light_mol in stage_light_grid
            )
            for cumulative_light_mol in cumulative_light_grid
        )

        worst = 0.0
        for ia in range(len(cumulative_light_grid)):
            for ib in range(ia, len(cumulative_light_grid)):
                if (ia + ib) % 2:
                    continue
                im = (ia + ib) // 2
                for ja in range(len(stage_light_grid)):
                    for jb in range(len(stage_light_grid)):
                        if (ja + jb) % 2 or (ia, ja) == (ib, jb):
                            continue
                        jm = (ja + jb) // 2
                        violation = (
                            0.5 * (lattice[ia][ja] + lattice[ib][jb]) - lattice[im][jm]
                        )
                        worst = max(worst, violation)
        return max(0.0, worst)


def response_from_constant_level_runs(
    *,
    cumulative_solar_mol: tuple[float, ...],
    lamp_levels_w_m2: tuple[float, ...],
    daily_yield_kg_m2: tuple[tuple[float, ...], ...],
    light_w_to_mol_m2_day: float,
) -> YieldResponse:
    """Build the per-day response from N constant-lamp-level trajectories over one cycle.

    ``cumulative_solar_mol[d]`` is the solar light integrated to day ``d`` (so index 0 is 0), and
    ``daily_yield_kg_m2[i][d]`` the cumulative yield of run ``i`` at day ``d``. Day 0 is skipped:
    every run starts from the same transplant state, so its curve is degenerate.

    The runs must be ordered by increasing lamp level. Whether the result is concave at every day
    is a property of the plant, not an assumption — check with
    :meth:`YieldResponse.non_concave_days` before handing it to an LP.
    """

    if len(lamp_levels_w_m2) != len(daily_yield_kg_m2):
        raise ValueError("one yield trajectory per lamp level is required")
    if len(lamp_levels_w_m2) < 2:
        raise ValueError("need at least two lamp levels to define a response")
    if any(b <= a for a, b in zip(lamp_levels_w_m2, lamp_levels_w_m2[1:])):
        raise ValueError("lamp_levels_w_m2 must be strictly increasing")
    n_days = min(len(cumulative_solar_mol), min(len(t) for t in daily_yield_kg_m2)) - 1
    if n_days < 1:
        raise ValueError("trajectories must cover at least one day beyond the start")

    curves = []
    for day in range(1, n_days + 1):
        curves.append(
            YieldCurve(
                day=day,
                cumulative_light_mol=tuple(
                    cumulative_solar_mol[day] + light_w_to_mol_m2_day * lamp * day
                    for lamp in lamp_levels_w_m2
                ),
                cumulative_yield_kg_m2=tuple(run[day] for run in daily_yield_kg_m2),
            )
        )
    return YieldResponse(curves=tuple(curves))


def path_dependence_bias(final_yields_kg_m2) -> float:
    """Relative spread of final yield across trajectories carrying identical total light.

    The surrogate's declared error floor: no map from cumulative light to cumulative yield can do
    better than this, however it is fitted.
    """

    values = [float(y) for y in final_yields_kg_m2]
    if len(values) < 2:
        raise ValueError("need at least two trajectories to measure a spread")
    if min(values) <= 0.0:
        raise ValueError("yields must be positive to form a relative spread")
    return (max(values) - min(values)) / min(values)


def profile_departure(light_w_m2) -> float:
    """How far a committed light profile departs from a constant one, in [0, 1).

    The curves are fitted on constant-level trajectories, so a plan that stays near constant sits
    inside the fitted family and a plan that swings does not. Reported next to a study's result so
    the surrogate's applicability is visible rather than assumed.
    """

    values = [float(x) for x in light_w_m2]
    if not values:
        raise ValueError("need at least one committed regime")
    mean = sum(values) / len(values)
    if mean <= 0.0:
        return 0.0
    deviation = sum(abs(x - mean) for x in values) / len(values)
    return deviation / max(mean, 1e-12)
