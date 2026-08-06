"""Cost-to-go of the planning problem along a state axis, and its convexity verdict.

The cost-to-go at a state is the optimal value of the *remaining* planning problem as a function of
the state the plant arrives in: pin ``initial_biomass_kg_m2`` (or ``initial_light_mol``) to a value,
re-solve, and read the optimum off. Stochastic dual dynamic programming approximates exactly that
function from below with cutting planes, which is only valid when the function is **convex** in the
state. This module is the instrument for that question; requirement R1 is the question.

Sign convention, stated once here and used everywhere below: the LP *maximises* an expected margin,
so the cost-to-go is its negation, ``cost = -expected_margin``. Convexity of the cost is therefore
concavity of the margin. :attr:`ConvexityVerdict.is_convex` reports the property SDDP actually
requires — convexity of the **cost**-to-go in the state — and never the margin's own curvature.

The probe re-solves the **existing** two-stage LP through :func:`dataclasses.replace` on
:class:`~greenflux.analysis.stochastic_planning.PlanningInputs`, and changes nothing about it. That
is deliberate rather than merely tidy: the two-stage planner is the baseline every later measurement
in this project is taken against, so an instrument that perturbed it would destroy the thing it is
measuring. Nothing in this module writes to ``stochastic_planning``.

Declared limits
---------------

**1. A two-stage tail value is not the multistage cost-to-go.** What is sampled here is the optimal
value of a two-stage problem whose whole remaining trajectory is committed here-and-now. It is a
corroborating probe, not a proof, and it errs in both directions. It can *fail* on the
``anchored_segments`` correction — a receding-horizon model-error term that shifts every affine
piece by ``realized_yield − predicted_now`` and that no SDDP stage problem would contain at all. It
can also *pass* while the per-stage recursion is non-convex, because a tail value can be convex
where the stage transition generating it is not. The object R1 actually names is measured on the
stage transition itself, by Plan 01-04.

**2. Which probes confirm arithmetic and which carry information.** Wherever the state enters the LP
through an affine right-hand side, convexity of the cost in that state is a **theorem**, not a
measurement: the optimal value of a maximisation LP is concave in its right-hand side, hence the
cost is convex in it. That covers every entry of ``initial_biomass_kg_m2``
(``stochastic_planning.py:231, 278, 279, 290``), and every entry of ``initial_light_mol`` at
``replan_day == 0`` — where ``anchored_segments`` sets ``predicted_now = 0.0``
(``yield_response.py:139-143``) and leaves the state affine too. A sweep on those axes confirms that
the arithmetic, the assembly and the solver behave; it cannot discover non-convexity, and a caller
must not report it as if it could.

The single non-affine state dependence in the whole planning module is ``anchored_segments``'
``evaluate(realized_light_mol)`` at ``yield_response.py:142``, reachable only when
``replan_day > 0``. Probes there are the informative ones.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from greenflux.analysis.stochastic_planning import PlanningInputs, solve_stochastic_plan

#: The state axes this probe can sweep, and the ``PlanningInputs`` field each one moves.
#:
#: ``biomass`` — ``initial_biomass_kg_m2``, the crop stock the plant arrives with.
#: ``cumulative_light`` — ``initial_light_mol``, the light already banked before this replan.
AXES = ("biomass", "cumulative_light")


def _validate_grid(values: tuple[float, ...], *, name: str) -> None:
    """Reject anything a second difference cannot be taken over.

    Even spacing is not a convenience: the diagnostic is an **unnormalised** second difference
    ``c[i-1] - 2·c[i] + c[i+1]``, which only equals ``h²·f''`` when the spacing ``h`` is constant.
    On an uneven grid its sign is not the sign of the curvature, so a verdict taken over one would
    be meaningless rather than merely imprecise.
    """

    if len(values) < 3:
        raise ValueError(f"{name} needs at least three points to form a second difference")
    if any(b <= a for a, b in zip(values, values[1:])):
        raise ValueError(f"{name} must be strictly increasing")
    spacings = tuple(b - a for a, b in zip(values, values[1:]))
    slack = 1e-9 * max(abs(s) for s in spacings)
    if max(spacings) - min(spacings) > slack:
        raise ValueError(
            f"{name} must be evenly spaced: the diagnostic is an unnormalised second difference"
        )


@dataclass(frozen=True)
class CostToGoSample:
    """One solved point of the value function: the state, its cost, and the solver's verdict."""

    axis: str
    state_value: float
    cost: float
    status: str


def cost_to_go_curve(
    inputs: PlanningInputs, *, axis: str, grid: tuple[float, ...]
) -> tuple[CostToGoSample, ...]:
    """Sample the cost-to-go of ``inputs`` along one state axis.

    ``axis="biomass"`` moves ``PlanningInputs.initial_biomass_kg_m2``; ``axis="cumulative_light"``
    moves ``PlanningInputs.initial_light_mol``. Each grid point is a fresh
    :func:`dataclasses.replace` of ``inputs`` re-solved through the unmodified two-stage LP, so
    ``inputs`` itself is never mutated and the baseline stays exactly what it was.

    Returns one :class:`CostToGoSample` per grid point, with ``cost = -expected_margin`` (see the
    module docstring for the sign convention).
    """

    if axis not in AXES:
        raise ValueError(f"unknown axis '{axis}'; expected one of {AXES}")
    _validate_grid(tuple(float(v) for v in grid), name="grid")

    samples = []
    for value in grid:
        state_value = float(value)
        if axis == "biomass":
            probe = replace(inputs, initial_biomass_kg_m2=state_value)
        else:
            probe = replace(inputs, initial_light_mol=state_value)
        result = solve_stochastic_plan(probe)
        # Only a clean "optimal" is admitted. "optimal_inaccurate" in particular is refused: an
        # inaccurate solve is exactly how a false convexity pass would enter the record, because
        # solver noise of the same size as the curvature reads as curvature.
        if result.status != "optimal":
            raise ValueError(
                f"solve on axis '{axis}' at state_value={state_value!r} returned "
                f"status '{result.status}', not 'optimal'"
            )
        margin = result.expected_margin
        # NaN is the only float unequal to itself; solve_stochastic_plan returns it when the
        # problem carries no value at all. Comparing directly keeps this module's imports to
        # __future__, dataclasses and stochastic_planning.
        if margin != margin:
            raise ValueError(
                f"solve on axis '{axis}' at state_value={state_value!r} returned a NaN "
                "expected_margin"
            )
        samples.append(
            CostToGoSample(
                axis=axis, state_value=state_value, cost=-float(margin), status=result.status
            )
        )
    return tuple(samples)


@dataclass(frozen=True)
class ConvexityVerdict:
    """Whether the sampled cost-to-go is convex along one state axis, and by how much it is not."""

    axis: str
    is_convex: bool
    max_violation: float
    relative_violation: float
    tolerance: float
    second_differences: tuple[float, ...]
    samples: tuple[CostToGoSample, ...]


def convexity_verdict(
    samples: tuple[CostToGoSample, ...], *, tolerance_relative: float = 1e-6
) -> ConvexityVerdict:
    """Turn a sampled cost-to-go curve into a per-axis convexity verdict.

    Convex means every second difference ``cost[i-1] - 2·cost[i] + cost[i+1]`` is non-negative, so
    the violation is the largest **negative** second difference, sign-flipped. A sample that is
    convex everywhere therefore returns exactly ``0.0`` — a failing gate produces a number, not just
    a boolean.

    The tolerance is relative to the cost scale rather than absolute because the LP's value is a
    currency amount per m² whose magnitude depends entirely on the instance — contract size, penalty
    rate, horizon length. An absolute epsilon would mean a different thing on every problem it was
    applied to, and would silently become either vacuous or unpassable as the instance changed.

    ``second_differences`` is returned rather than reduced away so a caller can report the *shape*
    of the curvature and not only the boolean. This phase has to record its verdict either way, and
    "convex, but with these second differences" is a materially different record from "convex".

    **Grid resolution.** A coarse grid can report ``is_convex`` on a function that a finer grid
    refutes: a second difference only sees curvature at the spacing it samples, and a kink between
    two grid points is invisible. This function cannot protect against that, because it only ever
    sees samples that were already solved. The obligation therefore sits with the caller — Plan
    01-03 — which must run every axis at two resolutions and treat disagreement between them as
    non-convex.
    """

    if tolerance_relative < 0.0:
        raise ValueError("tolerance_relative must be non-negative")
    if len(samples) < 3:
        raise ValueError("need at least three samples to form a second difference")
    axes = {sample.axis for sample in samples}
    if len(axes) != 1:
        raise ValueError(f"a verdict is per axis; got mixed axes {sorted(axes)}")
    _validate_grid(tuple(sample.state_value for sample in samples), name="state_value")

    costs = tuple(sample.cost for sample in samples)
    second_differences = tuple(
        costs[i - 1] - 2.0 * costs[i] + costs[i + 1] for i in range(1, len(costs) - 1)
    )
    max_violation = max(0.0, max(-d for d in second_differences))
    # An all-zero cost curve is degenerate but not an error; falling back to 1.0 keeps the relative
    # violation defined (and zero) instead of dividing by zero.
    scale = max(abs(cost) for cost in costs) or 1.0
    tolerance = tolerance_relative * scale
    return ConvexityVerdict(
        axis=samples[0].axis,
        is_convex=max_violation <= tolerance,
        max_violation=max_violation,
        relative_violation=max_violation / scale,
        tolerance=tolerance,
        second_differences=second_differences,
        samples=tuple(samples),
    )
