"""The probe that decides whether SDDP is in scope for this project."""

import unittest
from dataclasses import replace

from greenflux.analysis.cost_to_go import (
    AXES,
    ConvexityVerdict,
    CostToGoSample,
    convexity_verdict,
    cost_to_go_curve,
)
from greenflux.analysis.economics import CropContract
from greenflux.analysis.planning_surrogate import MacroCoefficients
from greenflux.analysis.scenarios import PlanningScenario
from greenflux.analysis.stochastic_planning import PlanningInputs

try:
    import cvxpy  # noqa: F401

    HAS_CVXPY = True
except ImportError:
    HAS_CVXPY = False


def _samples(costs, *, axis="biomass", spacing=1.0, start=0.0):
    """Hand-built samples on an evenly spaced state grid — no LP, no cvxpy."""

    return tuple(
        CostToGoSample(
            axis=axis, state_value=start + spacing * i, cost=float(cost), status="optimal"
        )
        for i, cost in enumerate(costs)
    )


class ConvexityVerdictTest(unittest.TestCase):
    """The verdict arithmetic, exercised without cvxpy: it is pure Python over solved samples."""

    def test_a_convex_sample_passes_with_zero_violation(self):
        verdict = convexity_verdict(_samples([float(i * i) for i in range(5)]))
        self.assertIsInstance(verdict, ConvexityVerdict)
        self.assertTrue(verdict.is_convex)
        self.assertEqual(verdict.max_violation, 0.0)
        self.assertEqual(verdict.second_differences, (2.0, 2.0, 2.0))
        self.assertEqual(verdict.axis, "biomass")

    def test_a_concave_sample_is_flagged_with_the_magnitude(self):
        """A failing gate must produce a number, not only a boolean."""

        verdict = convexity_verdict(_samples([-float(i * i) for i in range(5)]))
        self.assertFalse(verdict.is_convex)
        self.assertAlmostEqual(verdict.max_violation, 2.0)

    def test_a_straight_line_is_convex(self):
        verdict = convexity_verdict(_samples([3.0 * i + 1.0 for i in range(5)]))
        self.assertTrue(verdict.is_convex)
        for difference in verdict.second_differences:
            self.assertAlmostEqual(difference, 0.0)

    def test_the_tolerance_scales_with_the_cost_magnitude(self):
        """The LP's value is currency per m²; an absolute epsilon would mean a different thing
        on every instance, so the violation is reported relative to the cost scale."""

        small = convexity_verdict(_samples([-float(i * i) for i in range(5)]))
        large = convexity_verdict(_samples([-float(i * i) * 1e6 for i in range(5)]))
        self.assertAlmostEqual(small.relative_violation, large.relative_violation)
        self.assertAlmostEqual(large.tolerance, small.tolerance * 1e6)
        self.assertFalse(small.is_convex)
        self.assertFalse(large.is_convex)

    def test_all_zero_costs_do_not_divide_by_zero(self):
        verdict = convexity_verdict(_samples([0.0] * 5))
        self.assertEqual(verdict.relative_violation, 0.0)
        self.assertTrue(verdict.is_convex)

    def test_fewer_than_three_samples_rejected(self):
        with self.assertRaises(ValueError):
            convexity_verdict(_samples([0.0, 1.0]))

    def test_mixed_axes_rejected(self):
        mixed = _samples([0.0, 1.0, 4.0])[:2] + _samples(
            [9.0], axis="cumulative_light", start=2.0
        )
        with self.assertRaises(ValueError):
            convexity_verdict(mixed)

    def test_unevenly_spaced_states_rejected(self):
        uneven = (
            CostToGoSample(axis="biomass", state_value=0.0, cost=0.0, status="optimal"),
            CostToGoSample(axis="biomass", state_value=1.0, cost=1.0, status="optimal"),
            CostToGoSample(axis="biomass", state_value=3.0, cost=9.0, status="optimal"),
        )
        with self.assertRaises(ValueError):
            convexity_verdict(uneven)

    def test_negative_tolerance_rejected(self):
        with self.assertRaises(ValueError):
            convexity_verdict(_samples([0.0, 1.0, 4.0]), tolerance_relative=-1e-9)


N_DAYS = 8
LIGHT_W_TO_MOL_M2_DAY = 0.05


def _response():
    """A small saturating response covering days 1..8, shaped like the measured one.

    The fixture MUST carry a response rather than ``yield_response=None``: ``initial_light_mol`` is
    inert on the linear path — ``stochastic_planning.py:253`` builds ``cumulative_light`` but only
    the ``yield_response is not None`` branch consumes it — so a fixture without a response would
    let ``cost_to_go_curve(axis="cumulative_light")`` be implemented as a no-op with every test in
    this file still green.

    Synthetic, not measured: building a measured response needs full-cycle simulator runs at
    several constant lamp levels, which is far outside a gate test. The gate asks whether the LP
    *structure's* value function is convex, not what the plant's numbers are.
    """

    from greenflux.analysis.yield_response import response_from_constant_level_runs

    # cumulative solar rises through the cycle at the ensemble's mean daily rate, so the day-8
    # curve's sampled light range brackets what the LP can actually reach
    solar = tuple(13.5 * day for day in range(N_DAYS + 1))
    lamps = (0.0, 40.0, 80.0, 120.0)
    # concave in lamp level: each step buys less than the one before
    gains = (1.0, 1.7, 2.1, 2.3)
    runs = tuple(tuple(0.0006 * g * day for day in range(N_DAYS + 1)) for g in gains)
    return response_from_constant_level_runs(
        cumulative_solar_mol=solar,
        lamp_levels_w_m2=lamps,
        daily_yield_kg_m2=runs,
        light_w_to_mol_m2_day=LIGHT_W_TO_MOL_M2_DAY,
    )


def _inputs(**over):
    """The reduced instance: 8 days, two 4-day regimes, one cumulative off-take obligation."""

    coeffs = MacroCoefficients(
        gas_kwh_per_degreeday_m2=0.5,
        biomass_kg_per_light_mol=0.02,
        biomass_kg_per_co2_ppm=1e-4,
    )
    scenarios = (
        PlanningScenario(
            period_outdoor_temperature_c=(8.0,) * N_DAYS,
            period_solar_light_sum_mol_m2_day=(15.0,) * N_DAYS,
            gas_price_per_kwh=0.04,
            probability=0.5,
        ),
        PlanningScenario(
            period_outdoor_temperature_c=(6.0,) * N_DAYS,
            period_solar_light_sum_mol_m2_day=(12.0,) * N_DAYS,
            gas_price_per_kwh=0.08,
            probability=0.5,
        ),
    )
    contracts = (
        CropContract(
            quantity_kg_m2=0.6,
            due_period=N_DAYS,
            price_per_kg=3.0,
            shortfall_penalty_per_kg=5.0,
            surplus_penalty_per_kg=1.0,
            tolerance_fraction=0.1,
        ),
    )
    base = PlanningInputs(
        n_days=N_DAYS,
        regime_length_days=4,
        base_temperature_c=10.0,
        min_temperature_c=16.0,
        max_temperature_c=24.0,
        max_light_w_m2=100.0,
        light_w_to_mol_m2_day=LIGHT_W_TO_MOL_M2_DAY,
        max_co2_ppm=400.0,
        electricity_price_per_kwh=0.20,
        co2_price_per_kg=0.10,
        spot_price_per_kg=1.0,
        light_kwh_per_w=0.024,
        co2_kg_per_ppm=1e-4,
        cdd_required_per_contract={},
        coefficients=coeffs,
        scenarios=scenarios,
        contracts=contracts,
        settlement="cumulative_offtake",
        objective="cost_and_penalty",
        yield_response=_response(),
        replan_day=0,
    )
    return replace(base, **over) if over else base


BIOMASS_GRID = (0.0, 0.1, 0.2, 0.3, 0.4)
LIGHT_GRID = (0.0, 20.0, 40.0, 60.0, 80.0)


@unittest.skipUnless(HAS_CVXPY, "cvxpy not installed")
class CostToGoCurveTest(unittest.TestCase):
    """The sweep itself, against the unmodified two-stage LP."""

    def test_the_sweep_returns_one_optimal_sample_per_grid_point(self):
        samples = cost_to_go_curve(_inputs(), axis="biomass", grid=BIOMASS_GRID)
        self.assertEqual(len(samples), len(BIOMASS_GRID))
        for sample, expected_state in zip(samples, BIOMASS_GRID):
            self.assertEqual(sample.axis, "biomass")
            self.assertEqual(sample.status, "optimal")
            self.assertEqual(sample.state_value, expected_state)
            self.assertEqual(sample.cost, sample.cost)  # not NaN
            self.assertLess(abs(sample.cost), float("inf"))

    def test_the_cumulative_light_axis_actually_moves_the_cost(self):
        """Light banked before the replan must change the value, not merely be accepted."""

        samples = cost_to_go_curve(_inputs(), axis="cumulative_light", grid=LIGHT_GRID)
        self.assertEqual(len(samples), len(LIGHT_GRID))
        for sample in samples:
            self.assertEqual(sample.axis, "cumulative_light")
            self.assertEqual(sample.status, "optimal")
        # asserting only that the light sweep differs from the biomass sweep would pass even when
        # the light axis moves nothing at all
        self.assertNotEqual(len(set(sample.cost for sample in samples)), 1)

    def test_the_probe_does_not_mutate_its_inputs(self):
        """The baseline is the measuring stick for the whole project; the probe only reads it."""

        inputs = _inputs()
        before = (inputs.initial_biomass_kg_m2, inputs.initial_light_mol)
        cost_to_go_curve(inputs, axis="biomass", grid=BIOMASS_GRID)
        cost_to_go_curve(inputs, axis="cumulative_light", grid=LIGHT_GRID)
        after = (inputs.initial_biomass_kg_m2, inputs.initial_light_mol)
        self.assertEqual(before, after)

    def test_an_unknown_axis_is_rejected(self):
        with self.assertRaises(ValueError):
            cost_to_go_curve(_inputs(), axis="degree_days", grid=BIOMASS_GRID)
        self.assertNotIn("degree_days", AXES)

    def test_a_two_point_grid_is_rejected(self):
        with self.assertRaises(ValueError):
            cost_to_go_curve(_inputs(), axis="biomass", grid=(0.0, 0.1))

    def test_an_infeasible_instance_raises_rather_than_returning_a_cost(self):
        """A non-optimal solve must never be folded silently into a verdict.

        Observed: the solver returns status ``'infeasible'`` for this instance — 1e9 degree-days
        are unreachable with ``max_temperature_c=24.0`` over 8 days.
        """

        infeasible = _inputs(cdd_required_per_contract={N_DAYS: 1e9})
        with self.assertRaises(ValueError) as raised:
            cost_to_go_curve(infeasible, axis="biomass", grid=BIOMASS_GRID)
        self.assertIn("infeasible", str(raised.exception))

    def test_the_sweep_feeds_the_verdict_end_to_end(self):
        """Observed on this instance: ``is_convex`` is True with ``max_violation == 0.0``.

        That is the expected answer and not an interesting one: at ``replan_day == 0`` the biomass
        state enters the LP through an affine right-hand side only, so the cost-to-go is convex in
        it as a theorem. This probe confirms the arithmetic and the solver; the informative probes
        are Plan 01-03's, at ``replan_day > 0``.
        """

        samples = cost_to_go_curve(_inputs(), axis="biomass", grid=BIOMASS_GRID)
        verdict = convexity_verdict(samples)
        self.assertEqual(verdict.axis, "biomass")
        self.assertEqual(len(verdict.second_differences), len(BIOMASS_GRID) - 2)
        self.assertTrue(verdict.is_convex)
        self.assertLessEqual(verdict.max_violation, verdict.tolerance)


if __name__ == "__main__":
    unittest.main()
