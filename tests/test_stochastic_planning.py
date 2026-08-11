import unittest
from dataclasses import replace

import numpy as np

from greenflux.analysis.economics import CropContract
from greenflux.analysis.planning_surrogate import MacroCoefficients
from greenflux.analysis.scenarios import PeriodWeather, PlanningScenario, sample_scenarios
from greenflux.analysis.stochastic_planning import (
    PlanningInputs,
    affine_lever_spread,
    affine_regressor_ranks,
    solve_stochastic_plan,
    stochastic_value_metrics,
)

try:
    import cvxpy  # noqa: F401

    HAS_CVXPY = True
except ImportError:
    HAS_CVXPY = False


def _inputs(n_days=8, regime_length_days=4):
    coeffs = MacroCoefficients(
        gas_kwh_per_degreeday_m2=0.5,
        biomass_kg_per_light_mol=0.02,
        biomass_kg_per_co2_ppm=1e-4,
    )
    scenarios = (
        PlanningScenario(
            period_outdoor_temperature_c=(8.0,) * n_days,
            period_solar_light_sum_mol_m2_day=(15.0,) * n_days,
            gas_price_per_kwh=0.04,
            probability=0.5,
        ),
        PlanningScenario(
            period_outdoor_temperature_c=(6.0,) * n_days,
            period_solar_light_sum_mol_m2_day=(12.0,) * n_days,
            gas_price_per_kwh=0.08,
            probability=0.5,
        ),
    )
    contracts = (
        CropContract(
            quantity_kg_m2=2.0,
            due_period=n_days,  # due on the last day (day index)
            price_per_kg=3.0,
            shortfall_penalty_per_kg=5.0,
        ),
    )
    return PlanningInputs(
        n_days=n_days,
        regime_length_days=regime_length_days,
        base_temperature_c=10.0,
        min_temperature_c=16.0,
        max_temperature_c=24.0,
        max_light_w_m2=100.0,
        light_w_to_mol_m2_day=0.05,
        max_co2_ppm=400.0,
        electricity_price_per_kwh=0.20,
        co2_price_per_kg=0.10,
        spot_price_per_kg=1.0,
        light_kwh_per_w=0.024,
        co2_kg_per_ppm=1e-4,
        cdd_required_per_contract={n_days: 40.0},
        coefficients=coeffs,
        scenarios=scenarios,
        contracts=contracts,
    )


def _light_binding_inputs(n_days=84, regime_length_days=7):
    """An instance where the light lever is ACTIVE and the weather is uniform.

    Uniform weather means nothing distinguishes *when* light is applied — production accumulates
    linearly and the contract is due at the end — so the LP is degenerate in light timing. This is
    the instance that exposes solver-dependent plans.
    """

    coeffs = MacroCoefficients(
        gas_kwh_per_degreeday_m2=0.058,
        biomass_kg_per_light_mol=0.00012,
        biomass_kg_per_co2_ppm=0.0,
    )
    scenarios = tuple(
        PlanningScenario(
            period_outdoor_temperature_c=(8.0,) * n_days,
            period_solar_light_sum_mol_m2_day=(5.0,) * n_days,
            gas_price_per_kwh=price,
            probability=0.5,
        )
        for price in (0.04, 0.08)
    )
    return PlanningInputs(
        n_days=n_days,
        regime_length_days=regime_length_days,
        base_temperature_c=10.0,
        min_temperature_c=16.0,
        max_temperature_c=24.0,
        max_light_w_m2=120.0,
        light_w_to_mol_m2_day=0.2,
        max_co2_ppm=0.0,
        electricity_price_per_kwh=0.05,
        co2_price_per_kg=0.1,
        spot_price_per_kg=10.0,
        light_kwh_per_w=0.024,
        co2_kg_per_ppm=1e-4,
        cdd_required_per_contract={n_days: 300.0},
        coefficients=coeffs,
        scenarios=scenarios,
        contracts=(CropContract(0.15, n_days, 80.0, 120.0),),
    )


@unittest.skipUnless(HAS_CVXPY, "cvxpy not installed")
class PlanDeterminismTest(unittest.TestCase):
    """The committed plan must be unique — not an arbitrary vertex chosen by the solver."""

    def test_plan_is_solver_independent(self):
        import cvxpy as cp

        from greenflux.analysis.stochastic_planning import _assemble

        inputs = _light_binding_inputs()
        a = _assemble(cp, inputs.scenarios, inputs)
        a.problem.solve(solver="CLARABEL")
        b = _assemble(cp, inputs.scenarios, inputs)
        b.problem.solve(solver="HIGHS")
        for va, vb, name in (
            (a.light, b.light, "light"),
            (a.temperature, b.temperature, "temperature"),
            (a.co2, b.co2, "co2"),
        ):
            for i, (x, y) in enumerate(zip(va.value, vb.value)):
                # 0.05 tolerance on a 0-120 W lever: catches vertex-level disagreement (the
                # degeneracy showed ~119 W differences) while allowing inter-solver numerics.
                self.assertAlmostEqual(
                    float(x), float(y), delta=0.05, msg=f"{name}[{i}] differs between solvers"
                )

    def test_tie_break_does_not_move_the_optimum(self):
        base = _light_binding_inputs()
        with_tb = solve_stochastic_plan(base)
        without_tb = solve_stochastic_plan(replace(base, tie_break_weight=0.0))
        self.assertAlmostEqual(
            with_tb.expected_margin,
            without_tb.expected_margin,
            delta=1e-3 * max(1.0, abs(without_tb.expected_margin)),
        )
        self.assertAlmostEqual(sum(with_tb.light_w_m2), sum(without_tb.light_w_m2), places=2)

    def test_lamp_heat_credit_lowers_the_heating_bill(self):
        """The LP must credit lamp heat against the boiler.

        Note what this does *not* claim: at realistic prices the credit does not buy *more*
        light (the electricity still costs ~7x the gas it saves here) — it makes the light the
        plan already commits cheaper in net terms. The margin must therefore rise monotonically
        with the credit while the plan stays feasible.
        """

        from dataclasses import replace as _replace

        base = _light_binding_inputs()
        cold = _replace(
            base,
            scenarios=tuple(
                _replace(s, period_outdoor_temperature_c=(-5.0,) * base.n_days)
                for s in base.scenarios
            ),
        )
        margins = []
        for k in (0.0, 0.02, 0.05, 0.1):
            plan = solve_stochastic_plan(
                _replace(
                    cold,
                    coefficients=_replace(cold.coefficients, heating_offset_c_per_light_w=k),
                )
            )
            self.assertEqual(plan.status, "optimal")
            margins.append(plan.expected_margin)
        for lower, higher in zip(margins, margins[1:]):
            self.assertGreater(higher, lower)

    def test_timing_constraint_binds_when_delivery_is_early(self):
        """The degree-day (development timing) mechanism must actually constrain the plan.

        In the shipped 84-day instances it is SLACK: the 16 C floor already yields 504 degree-days
        against 300 required, so temperature sits at its lower bound for economic reasons and
        timing does no work. Pull the due date earlier and the same crop requirement must be met
        in less time, which is the mechanism this test pins.
        """

        from dataclasses import replace as _replace

        base = _light_binding_inputs()
        late = solve_stochastic_plan(base)
        early_day = 42
        early = solve_stochastic_plan(
            _replace(
                base,
                cdd_required_per_contract={early_day: 300.0},
                contracts=(_replace(base.contracts[0], due_period=early_day),),
            )
        )
        self.assertAlmostEqual(max(late.temperature_c), base.min_temperature_c, places=2)
        self.assertGreater(sum(early.temperature_c) / len(early.temperature_c),
                           base.min_temperature_c + 0.1)

    def test_optimum_matches_independent_brute_force(self):
        """Validate the LP optimum against an INDEPENDENT exhaustive search.

        The recourse has a closed form (harvest everything, deliver up to the contract, sell the
        surplus at spot), so a small instance can be scored by hand on a grid without cvxpy.
        """

        import itertools
        from dataclasses import replace as _replace

        import numpy as np

        n_days, regime = 4, 2  # 2 regimes -> a grid is tractable
        base = _light_binding_inputs(n_days=n_days, regime_length_days=regime)
        inputs = _replace(base, cdd_required_per_contract={n_days: 0.0},
                          contracts=(_replace(base.contracts[0], due_period=n_days,
                                              quantity_kg_m2=0.004),))
        plan = solve_stochastic_plan(inputs)

        c = inputs.coefficients
        contract = inputs.contracts[0]

        def margin(temps, lights):
            total = 0.0
            for scenario in inputs.scenarios:
                out = np.asarray(scenario.period_outdoor_temperature_c)
                sol = np.asarray(scenario.period_solar_light_sum_mol_m2_day)
                t_daily = np.repeat(temps, regime)[:n_days]
                l_daily = np.repeat(lights, regime)[:n_days]
                biomass = float(
                    np.sum(c.biomass_kg_per_light_mol * (sol + inputs.light_w_to_mol_m2_day * l_daily))
                )
                gas = c.gas_kwh_per_degreeday_m2 * float(
                    np.sum(np.maximum(t_daily - out - c.heating_offset_c_per_light_w * l_daily, 0.0))
                )
                delivered = min(biomass, contract.quantity_kg_m2)
                revenue = contract.price_per_kg * delivered + inputs.spot_price_per_kg * max(
                    biomass - contract.quantity_kg_m2, 0.0
                )
                penalty = contract.shortfall_penalty_per_kg * max(
                    contract.quantity_kg_m2 - biomass, 0.0
                )
                cost = (
                    scenario.gas_price_per_kwh * gas
                    + inputs.electricity_price_per_kwh * inputs.light_kwh_per_w * float(np.sum(l_daily))
                )
                total += scenario.probability * (revenue - penalty - cost)
            return total

        t_grid = np.linspace(inputs.min_temperature_c, inputs.max_temperature_c, 9)
        l_grid = np.linspace(0.0, inputs.max_light_w_m2, 13)
        best = max(
            margin(np.array(ts), np.array(ls))
            for ts in itertools.product(t_grid, repeat=2)
            for ls in itertools.product(l_grid, repeat=2)
        )
        # the LP searches a continuum, so it can only do better than the grid -- but not by much
        self.assertGreaterEqual(plan.expected_margin, best - 1e-6)
        self.assertLess(plan.expected_margin - best, 0.05 * max(1.0, abs(best)))

    def test_committed_quantity_matches_the_newsvendor_fractile(self):
        """Validate the optimizer against THEORY, not another implementation.

        With the climate levers pinned, yield varies only through the scenario weather, so the
        first-stage commitment is a textbook newsvendor: the optimum commits the critical fractile
        F(Q*) = (p - s) / (c + p - s) of the yield distribution -- NOT the mean. With discrete
        scenarios the optimum sits on an order statistic, hence the +-1/N tolerance.
        """

        from dataclasses import replace as _replace

        import numpy as np

        n_days, n_scen = 28, 40
        rng = np.random.default_rng(3)
        base = _light_binding_inputs(n_days=n_days, regime_length_days=7)
        # pin the climate: temperature fixed, no lamps -> yield is exogenous per scenario
        scenarios = tuple(
            _replace(
                base.scenarios[0],
                period_solar_light_sum_mol_m2_day=tuple(
                    float(x) for x in rng.uniform(2.0, 12.0, n_days)
                ),
                gas_price_per_kwh=0.06,
                probability=1.0 / n_scen,
            )
            for _ in range(n_scen)
        )
        price, spot, penalty = 80.0, 10.0, 120.0
        inputs = _replace(
            base,
            n_days=n_days,
            min_temperature_c=16.0,
            max_temperature_c=16.0,
            max_light_w_m2=0.0,
            spot_price_per_kg=spot,
            scenarios=scenarios,
            cdd_required_per_contract={n_days: 0.0},
            contracts=(
                _replace(
                    base.contracts[0],
                    due_period=n_days,
                    quantity_kg_m2=1.0,  # generous cap: the buyer takes up to this
                    price_per_kg=price,
                    shortfall_penalty_per_kg=penalty,
                ),
            ),
            optimize_contract_quantity=True,
        )
        plan = solve_stochastic_plan(inputs)
        self.assertEqual(plan.status, "optimal")
        committed = plan.contract_quantity_kg_m2[0]

        # yields implied by each scenario under the pinned climate
        c = inputs.coefficients
        yields = np.array(
            [
                c.biomass_kg_per_light_mol * float(np.sum(s.period_solar_light_sum_mol_m2_day))
                for s in scenarios
            ]
        )
        empirical_cdf = float(np.mean(yields <= committed + 1e-9))
        theoretical = (price - spot) / (penalty + price - spot)
        self.assertAlmostEqual(empirical_cdf, theoretical, delta=1.5 / n_scen)
        # and it must be strictly below the mean-yield commitment a deterministic plan would make
        self.assertLess(committed, float(np.mean(yields)))

    def test_contract_sizing_makes_the_stochastic_solution_materially_valuable(self):
        """The point of making the commitment a decision: VSS stops being noise.

        With the climate levers pinned the only decision is how much to sell forward, and the
        mean-forecast plan commits ~the median yield while the stochastic plan commits the
        critical fractile. Under realistic *seasonal* solar uncertainty (correlated across the
        horizon, so it does not average out) that gap is worth ~10% of the expected margin.
        """

        from dataclasses import replace as _replace

        from greenflux.analysis.scenarios import PeriodWeather, sample_scenarios

        n_days, n_scen = 28, 60
        base = _light_binding_inputs(n_days=n_days, regime_length_days=7)
        days = tuple(
            PeriodWeather(
                mean_outdoor_temperature_c=7.0, solar_light_sum_mol_m2_day=7.0, days=1.0
            )
            for _ in range(n_days)
        )
        scenarios = sample_scenarios(
            days, n_scenarios=n_scen, seed=5,
            temperature_season_sigma_c=2.0, temperature_ar1_rho=0.7,
            temperature_daily_sigma_c=1.4, solar_relative_sigma=0.45,
            solar_season_sigma=0.35, gas_price_mean=0.06, gas_price_sigma_log=0.3,
        )
        instance = _replace(
            base, n_days=n_days, min_temperature_c=16.0, max_temperature_c=16.0,
            max_light_w_m2=0.0, spot_price_per_kg=10.0, scenarios=scenarios,
            cdd_required_per_contract={n_days: 0.0}, optimize_contract_quantity=True,
            contracts=(
                _replace(base.contracts[0], due_period=n_days, quantity_kg_m2=1.0,
                         price_per_kg=80.0, shortfall_penalty_per_kg=120.0),
            ),
        )
        metrics = stochastic_value_metrics(instance)
        self.assertGreater(metrics.vss, 0.05 * abs(metrics.rp))  # ~10% measured

    def test_risk_aversion_explains_why_growers_contract_at_a_discount(self):
        """The result that justifies having a risk term at all.

        Real forward contracts trade close to (often slightly below) expected spot: the grower
        accepts a discount to buy price certainty. A RISK-NEUTRAL objective cannot explain that --
        it refuses the contract outright. With CVaR in the objective the same grower commits.
        """

        from dataclasses import replace as _replace

        import numpy as np

        n_days, n_scen = 28, 80
        base = _light_binding_inputs(n_days=n_days, regime_length_days=7)
        days = tuple(
            PeriodWeather(mean_outdoor_temperature_c=7.0, solar_light_sum_mol_m2_day=7.0, days=1.0)
            for _ in range(n_days)
        )
        # only the SALE PRICE is uncertain: isolate the price-certainty motive
        scenarios = sample_scenarios(
            days, n_scenarios=n_scen, seed=5,
            temperature_season_sigma_c=0.0, temperature_ar1_rho=0.7,
            temperature_daily_sigma_c=0.0, solar_relative_sigma=0.0, solar_season_sigma=0.0,
            gas_price_mean=0.06, gas_price_sigma_log=0.0,
            spot_price_mean=22.0, spot_price_sigma_log=0.35,
        )
        expected_spot = float(np.mean([s.spot_price_per_kg for s in scenarios]))
        contract_price = 20.0  # ~8 % BELOW expected spot
        self.assertLess(contract_price, expected_spot)

        def commit(cvar_weight):
            instance = _replace(
                base, n_days=n_days, min_temperature_c=16.0, max_temperature_c=16.0,
                max_light_w_m2=0.0, spot_price_per_kg=22.0, scenarios=scenarios,
                cdd_required_per_contract={n_days: 0.0}, optimize_contract_quantity=True,
                cvar_weight=cvar_weight, cvar_alpha=0.2,
                contracts=(
                    _replace(base.contracts[0], due_period=n_days, quantity_kg_m2=1.0,
                             price_per_kg=contract_price, shortfall_penalty_per_kg=30.0),
                ),
            )
            return solve_stochastic_plan(instance).contract_quantity_kg_m2[0]

        self.assertAlmostEqual(commit(0.0), 0.0, places=6)  # risk-neutral: refuses
        self.assertGreater(commit(0.2), 0.0)  # risk-averse: accepts the discount

    def test_tie_break_prefers_earlier_light(self):
        plan = solve_stochastic_plan(_light_binding_inputs())
        self.assertGreaterEqual(plan.light_w_m2[0], plan.light_w_m2[-1])


@unittest.skipUnless(HAS_CVXPY, "cvxpy not installed")
class SolveStochasticPlanTest(unittest.TestCase):
    def test_solves_and_returns_one_value_per_regime(self):
        result = solve_stochastic_plan(_inputs(n_days=8, regime_length_days=4))
        self.assertEqual(result.status, "optimal")
        # 8 days / 4-day regime -> 2 committed regime values (weekly-style commitment)
        self.assertEqual(len(result.temperature_c), 2)
        for t in result.temperature_c:
            self.assertGreaterEqual(t, 16.0 - 1e-6)
            self.assertLessEqual(t, 24.0 + 1e-6)

    def test_partial_last_regime_counted(self):
        # 10 days / 4-day regime -> 3 regimes (4 + 4 + 2)
        result = solve_stochastic_plan(_inputs(n_days=10, regime_length_days=4))
        self.assertEqual(len(result.temperature_c), 3)

    def test_higher_gas_price_weakly_lowers_temperature(self):
        cheap = _inputs()
        expensive = replace(
            cheap,
            scenarios=tuple(
                replace(s, gas_price_per_kwh=s.gas_price_per_kwh * 3.0) for s in cheap.scenarios
            ),
        )
        low = solve_stochastic_plan(cheap)
        high = solve_stochastic_plan(expensive)
        self.assertLessEqual(sum(high.temperature_c), sum(low.temperature_c) + 1e-2)


@unittest.skipUnless(HAS_CVXPY, "cvxpy not installed")
class StochasticValueMetricsTest(unittest.TestCase):
    def test_vss_and_evpi_nonnegative(self):
        m = stochastic_value_metrics(_inputs())
        # RP is the stochastic optimum; theory: VSS >= 0 and EVPI >= 0.
        self.assertGreaterEqual(m.vss, -1e-6)
        self.assertGreaterEqual(m.evpi, -1e-6)
        # identities
        self.assertAlmostEqual(m.vss, m.rp - m.eev, places=6)
        self.assertAlmostEqual(m.evpi, m.ws - m.rp, places=6)
        # WS >= RP >= EEV (wait-and-see dominates; stochastic beats mean-forecast plan)
        self.assertGreaterEqual(m.ws + 1e-6, m.rp)
        self.assertGreaterEqual(m.rp + 1e-6, m.eev)

    def test_initial_biomass_offset_reduces_needed_production(self):
        base = _inputs()  # contract due at day n_days
        banked = replace(base, initial_biomass_kg_m2=base.contracts[0].quantity_kg_m2)
        plan0 = solve_stochastic_plan(base)
        plan1 = solve_stochastic_plan(banked)
        self.assertEqual(plan1.status, "optimal")
        # with the contract already met by banked biomass, the plan needs no extra light
        self.assertLessEqual(sum(plan1.light_w_m2), sum(plan0.light_w_m2) + 1e-6)
        self.assertGreaterEqual(plan1.expected_margin, plan0.expected_margin - 1e-6)

    def test_no_uncertainty_gives_zero_value(self):
        # all scenarios identical -> no value to stochastic planning or perfect information
        base = _inputs()
        s0 = base.scenarios[0]
        identical = replace(base, scenarios=tuple(replace(s0, probability=1.0 / 3) for _ in range(3)))
        m = stochastic_value_metrics(identical)
        self.assertAlmostEqual(m.vss, 0.0, places=4)
        self.assertAlmostEqual(m.evpi, 0.0, places=4)

    def test_vss_positive_when_uncertainty_bites(self):
        # A tight contract + solar uncertainty + steep shortfall penalty makes the stochastic
        # plan HEDGE (commit supplemental light the mean-forecast plan would not), so VSS > 0.
        n_days = 8
        coeffs = MacroCoefficients(
            gas_kwh_per_degreeday_m2=0.1,
            biomass_kg_per_light_mol=0.01,
            biomass_kg_per_co2_ppm=0.0,
        )
        low_solar = PlanningScenario(
            period_outdoor_temperature_c=(8.0,) * n_days,
            period_solar_light_sum_mol_m2_day=(5.0,) * n_days,
            gas_price_per_kwh=0.05,
            probability=0.5,
        )
        high_solar = PlanningScenario(
            period_outdoor_temperature_c=(8.0,) * n_days,
            period_solar_light_sum_mol_m2_day=(25.0,) * n_days,
            gas_price_per_kwh=0.05,
            probability=0.5,
        )
        inputs = PlanningInputs(
            n_days=n_days,
            regime_length_days=n_days,  # one committed regime -> a single light decision
            base_temperature_c=10.0,
            min_temperature_c=16.0,
            max_temperature_c=16.0,  # temperature pinned; light is the only lever
            max_light_w_m2=200.0,
            light_w_to_mol_m2_day=0.05,
            max_co2_ppm=0.0,
            electricity_price_per_kwh=0.30,  # light is costly -> mean-forecast plan won't hedge
            co2_price_per_kg=0.10,
            spot_price_per_kg=0.10,  # surplus barely rewarded -> penalty asymmetry dominates
            light_kwh_per_w=0.001,
            co2_kg_per_ppm=0.0,
            cdd_required_per_contract={n_days: 40.0},
            coefficients=coeffs,
            scenarios=(low_solar, high_solar),
            contracts=(
                CropContract(
                    quantity_kg_m2=1.0,
                    due_period=n_days,
                    price_per_kg=2.0,
                    shortfall_penalty_per_kg=10.0,
                ),
            ),
        )
        m = stochastic_value_metrics(inputs)
        self.assertGreater(m.vss, 1e-2)  # stochastic planning strictly beats the mean forecast
        self.assertGreater(m.evpi, 1e-3)  # and perfect information would help further
        self.assertGreaterEqual(m.ws + 1e-6, m.rp)
        self.assertGreaterEqual(m.rp + 1e-6, m.eev)


class SettlementValidationTest(unittest.TestCase):
    def test_unknown_settlement_rejected(self):
        with self.assertRaises(ValueError):
            replace(_inputs(), settlement="barter")

    def test_cumulative_offtake_cannot_also_size_the_contract(self):
        with self.assertRaises(ValueError):
            replace(_inputs(), settlement="cumulative_offtake", optimize_contract_quantity=True)

    def test_default_settlement_is_the_legacy_one(self):
        self.assertEqual(_inputs().settlement, "incremental")


def _offtake_inputs(
    n_days=28,
    regime_length_days=7,
    per_delivery=0.015,
    tolerance=0.05,
    electricity_price_per_kwh=0.01,
    solar_dli=5.0,
):
    """A short off-take instance: deliveries every regime, cumulative targets, asymmetric band."""

    from greenflux.analysis.economics import offtake_schedule

    coeffs = MacroCoefficients(
        gas_kwh_per_degreeday_m2=0.058,
        biomass_kg_per_light_mol=0.00012,
        biomass_kg_per_co2_ppm=0.0,
    )
    scenarios = tuple(
        PlanningScenario(
            period_outdoor_temperature_c=(8.0,) * n_days,
            period_solar_light_sum_mol_m2_day=(solar_dli,) * n_days,
            gas_price_per_kwh=price,
            probability=0.5,
        )
        for price in (0.04, 0.08)
    )
    due = list(range(regime_length_days, n_days + 1, regime_length_days))
    contracts = offtake_schedule(
        due_periods=due,
        quantity_kg_m2=per_delivery,
        price_per_kg=10.0,
        shortfall_penalty_per_kg=10.0,
        surplus_penalty_per_kg=2.0,
        tolerance_fraction=tolerance,
    )
    return PlanningInputs(
        n_days=n_days,
        regime_length_days=regime_length_days,
        base_temperature_c=10.0,
        min_temperature_c=16.0,
        max_temperature_c=24.0,
        max_light_w_m2=120.0,
        light_w_to_mol_m2_day=0.2,
        max_co2_ppm=0.0,
        electricity_price_per_kwh=electricity_price_per_kwh,
        co2_price_per_kg=0.1,
        spot_price_per_kg=10.0,
        light_kwh_per_w=0.024,
        co2_kg_per_ppm=1e-4,
        cdd_required_per_contract={due[0]: 40.0},
        coefficients=coeffs,
        scenarios=scenarios,
        contracts=contracts,
        settlement="cumulative_offtake",
        tie_break_weight=0.0,
    )


@unittest.skipUnless(HAS_CVXPY, "cvxpy not installed")
class CumulativeOfftakeSettlementTest(unittest.TestCase):
    """The off-take LP must score the CUMULATIVE position at every delivery date."""

    def test_lp_objective_matches_an_independent_hand_computation(self):
        """Pin a plan, then score it in numpy without cvxpy and compare."""

        import numpy as np

        from greenflux.analysis.stochastic_planning import evaluate_fixed_plan

        inputs = _offtake_inputs()
        n_regimes = inputs.n_regimes()
        plan = (
            (18.0,) * n_regimes,
            (60.0,) * n_regimes,
            (0.0,) * n_regimes,
        )
        lp_value = evaluate_fixed_plan(inputs, plan)

        c = inputs.coefficients
        expected = 0.0
        for scenario in inputs.scenarios:
            temperature = np.repeat(plan[0], inputs.regime_length_days)[: inputs.n_days]
            light = np.repeat(plan[1], inputs.regime_length_days)[: inputs.n_days]
            solar = np.asarray(scenario.period_solar_light_sum_mol_m2_day)
            outdoor = np.asarray(scenario.period_outdoor_temperature_c)
            dli = solar + inputs.light_w_to_mol_m2_day * light
            cumulative = np.cumsum(c.biomass_kg_per_light_mol * dli)

            revenue = inputs.contracts[0].price_per_kg * cumulative[-1]
            penalty = 0.0
            for contract in inputs.contracts:
                realized = cumulative[contract.due_period - 1]
                penalty += contract.shortfall_penalty_per_kg * max(
                    contract.lower_band_kg_m2() - realized, 0.0
                )
                penalty += contract.surplus_penalty_per_kg * max(
                    realized - contract.upper_band_kg_m2(), 0.0
                )
            deficit = np.maximum(
                temperature - outdoor - c.heating_offset_c_per_light_w * light, 0.0
            )
            gas = scenario.gas_price_per_kwh * c.gas_kwh_per_degreeday_m2 * deficit.sum()
            light_cost = (
                inputs.electricity_price_per_kwh * inputs.light_kwh_per_w * light.sum()
            )
            expected += scenario.probability * (revenue - penalty - gas - light_cost)

        self.assertAlmostEqual(lp_value, expected, places=6)

    def test_a_persistent_deficit_is_penalized_at_every_date_it_persists(self):
        """Dropping the last two dates must remove exactly their penalties, nothing else."""

        from greenflux.analysis.stochastic_planning import evaluate_fixed_plan

        # no solar and no lamps: the position is 0 at every date, so every date is fully short
        inputs = _offtake_inputs(solar_dli=0.0)
        dark = (
            (16.0,) * inputs.n_regimes(),
            (0.0,) * inputs.n_regimes(),
            (0.0,) * inputs.n_regimes(),
        )
        four_dates = evaluate_fixed_plan(inputs, dark)
        two_dates = evaluate_fixed_plan(replace(inputs, contracts=inputs.contracts[:2]), dark)
        # cumulative targets 0.015..0.060; only the 3rd and 4th penalties differ
        band = 1.0 - inputs.contracts[0].tolerance_fraction
        self.assertAlmostEqual(two_dates - four_dates, 10.0 * band * (0.045 + 0.060), places=6)

    def test_intermediate_deadlines_force_the_position_to_be_met_on_time(self):
        """The cumulative schedule is what makes *when* production happens economically real."""

        inputs = _offtake_inputs()
        spread = solve_stochastic_plan(inputs)
        self.assertEqual(spread.status, "optimal")

        # the plan must actually stand on target at the FIRST date, not just by the season's end
        first = inputs.contracts[0]
        coeffs = inputs.coefficients
        days = inputs.regime_length_days
        light_regime0 = spread.light_w_m2[0]
        for scenario in inputs.scenarios:
            solar = sum(scenario.period_solar_light_sum_mol_m2_day[:days])
            dli = solar + inputs.light_w_to_mol_m2_day * light_regime0 * days
            position = coeffs.biomass_kg_per_light_mol * dli
            self.assertGreaterEqual(position + 1e-9, first.lower_band_kg_m2())

        # the same total obligation due only at the end is weakly cheaper: fewer binding dates
        last = inputs.contracts[-1]
        lumped = solve_stochastic_plan(
            replace(inputs, contracts=(last,), cdd_required_per_contract={last.due_period: 40.0})
        )
        self.assertGreaterEqual(lumped.expected_margin + 1e-9, spread.expected_margin)

    def test_surplus_is_discounted_so_overshooting_is_not_free(self):
        """With lambda_sup > 0 the plan must not overshoot as far as with lambda_sup = 0.

        The price is chosen between the discounted (lambda_0 - lambda_sup) and nominal value of a
        marginal kg, so the surplus penalty is exactly what decides whether to overshoot.
        """

        inputs = _offtake_inputs(electricity_price_per_kwh=0.009)
        penalized = solve_stochastic_plan(inputs)
        free_surplus = solve_stochastic_plan(
            replace(
                inputs,
                contracts=tuple(
                    replace(c, surplus_penalty_per_kg=0.0) for c in inputs.contracts
                ),
            )
        )
        self.assertGreater(sum(free_surplus.light_w_m2), sum(penalized.light_w_m2))

    def test_incremental_settlement_is_untouched_by_the_new_branch(self):
        """The legacy instance must produce exactly what it produced before."""

        base = _light_binding_inputs()
        self.assertEqual(base.settlement, "incremental")
        plan = solve_stochastic_plan(base)
        self.assertEqual(plan.status, "optimal")
        self.assertEqual(len(plan.per_scenario_shortfall_kg_m2), len(base.scenarios))


@unittest.skipUnless(HAS_CVXPY, "cvxpy not installed")
class CostAndPenaltyObjectiveTest(unittest.TestCase):
    """Minimising cost + penalty, with no revenue term — the off-take-agreement formulation.

    With revenue in the objective a lever whose marginal produce outsells its cost is saturated
    regardless of the contract, and every planning mode collapses onto the same plan. Without it
    the obligation is the only reason to grow, which is what makes hedging matter.
    """

    def test_unknown_objective_rejected(self):
        with self.assertRaises(ValueError):
            replace(_offtake_inputs(), objective="vibes")

    def test_default_is_profit(self):
        self.assertEqual(_offtake_inputs().objective, "profit")

    def test_it_requires_a_delivery_obligation(self):
        with self.assertRaises(ValueError):
            replace(_inputs(), objective="cost_and_penalty")

    def test_profitable_light_is_saturated_under_profit_but_not_under_cost(self):
        # price the crop so a marginal watt of light more than pays for itself
        rich = _offtake_inputs(electricity_price_per_kwh=0.001)
        profit = solve_stochastic_plan(rich)
        frugal = solve_stochastic_plan(replace(rich, objective="cost_and_penalty"))
        self.assertAlmostEqual(max(profit.light_w_m2), rich.max_light_w_m2, delta=1e-3)
        # the cost objective must NOT saturate: it only buys what the contract needs
        self.assertLess(sum(frugal.light_w_m2), sum(profit.light_w_m2))

    def test_the_cost_objective_still_meets_the_obligation(self):
        rich = _offtake_inputs(electricity_price_per_kwh=0.001)
        frugal = solve_stochastic_plan(replace(rich, objective="cost_and_penalty"))
        self.assertEqual(frugal.status, "optimal")
        c = rich.coefficients
        days = rich.regime_length_days
        first = rich.contracts[0]
        for scenario in rich.scenarios:
            solar = sum(scenario.period_solar_light_sum_mol_m2_day[:days])
            dli = solar + rich.light_w_to_mol_m2_day * frugal.light_w_m2[0] * days
            self.assertGreaterEqual(
                c.biomass_kg_per_light_mol * dli + 1e-9, first.lower_band_kg_m2()
            )

    def test_a_bigger_obligation_buys_more_light_under_the_cost_objective(self):
        """Production must be driven by the contract, since nothing else pays for it."""

        small = _offtake_inputs(per_delivery=0.010, electricity_price_per_kwh=0.001)
        large = _offtake_inputs(per_delivery=0.020, electricity_price_per_kwh=0.001)
        a = solve_stochastic_plan(replace(small, objective="cost_and_penalty"))
        b = solve_stochastic_plan(replace(large, objective="cost_and_penalty"))
        self.assertGreater(sum(b.light_w_m2), sum(a.light_w_m2))

    def test_revenue_is_excluded_from_the_reported_optimum(self):
        """The objective value must be a (negative) cost, not a margin."""

        frugal = solve_stochastic_plan(
            replace(_offtake_inputs(), objective="cost_and_penalty")
        )
        self.assertLessEqual(frugal.expected_margin, 0.0)


def _measured_response(n_days=60):
    """A saturating response, shaped like the one measured on the plant."""

    from greenflux.analysis.yield_response import response_from_constant_level_runs

    # cumulative solar rises through the cycle, as the paper's Dec-Apr season does
    solar = [0.0]
    for d in range(n_days):
        solar.append(solar[-1] + 5.0)
    lamps = (0.0, 40.0, 80.0, 120.0)
    # concave in lamp level: each step buys less than the one before
    gains = (1.0, 1.7, 2.1, 2.3)
    runs = tuple(
        tuple(0.0006 * g * d for d in range(n_days + 1)) for g in gains
    )
    return response_from_constant_level_runs(
        cumulative_solar_mol=tuple(solar),
        lamp_levels_w_m2=lamps,
        daily_yield_kg_m2=runs,
        light_w_to_mol_m2_day=0.2,
    )


@unittest.skipUnless(HAS_CVXPY, "cvxpy not installed")
class MeasuredYieldResponseTest(unittest.TestCase):
    """The concave measured response replacing `biomass = a * DLI` inside the LP."""

    def _inputs(self, **over):
        base = _offtake_inputs(n_days=28, regime_length_days=7, per_delivery=0.008)
        return replace(
            base,
            objective="cost_and_penalty",
            yield_response=_measured_response(),
            replan_day=0,
            **over,
        )

    def test_it_requires_the_offtake_settlement(self):
        with self.assertRaises(ValueError):
            replace(_inputs(), yield_response=_measured_response())

    def test_it_requires_the_cost_objective(self):
        with self.assertRaises(ValueError):
            replace(
                _offtake_inputs(), objective="profit", yield_response=_measured_response()
            )

    def test_the_lp_stays_solvable_and_optimal(self):
        plan = solve_stochastic_plan(self._inputs())
        self.assertEqual(plan.status, "optimal")
        self.assertEqual(len(plan.light_w_m2), self._inputs().n_regimes())

    def test_saturation_makes_the_plan_buy_less_light_than_a_linear_model_would(self):
        """A linear coefficient fitted at the steep end over-promises, so it under-buys light.

        The measured response flattens; representing that flattening must change the plan.
        """

        concave = self._inputs()
        linear = replace(concave, yield_response=None)
        a = solve_stochastic_plan(concave)
        b = solve_stochastic_plan(linear)
        self.assertEqual(a.status, "optimal")
        self.assertEqual(b.status, "optimal")
        self.assertNotAlmostEqual(sum(a.light_w_m2), sum(b.light_w_m2), places=3)

    def test_a_banked_state_anchors_the_curve_rather_than_restarting_it(self):
        """Mid-season the plan must credit what the plant has already grown."""

        behind = solve_stochastic_plan(
            replace(self._inputs(), initial_biomass_kg_m2=0.0, initial_light_mol=200.0,
                    replan_day=14)
        )
        ahead = solve_stochastic_plan(
            replace(self._inputs(), initial_biomass_kg_m2=0.05, initial_light_mol=200.0,
                    replan_day=14)
        )
        self.assertEqual(behind.status, "optimal")
        self.assertEqual(ahead.status, "optimal")
        # a plant already ahead needs no more light than one that is behind
        self.assertLessEqual(sum(ahead.light_w_m2), sum(behind.light_w_m2) + 1e-6)

    def test_the_bound_is_the_concave_interpolant_at_the_sample_points(self):
        """Pins the identity the LP relies on, on the response actually built."""

        response = _measured_response()
        curve = response.curve_for_day(28)
        pieces = curve.segments()
        for x, y in zip(curve.cumulative_light_mol, curve.cumulative_yield_kg_m2):
            self.assertAlmostEqual(min(m * x + c for m, c in pieces), y, places=9)


def _asymmetric_offtake_inputs(n_days=28, regime_length_days=7, max_light_w_m2=200.0):
    """A cumulative-off-take instance with active light and the study's asymmetric 95/19 penalty.

    The off-take agreement's asymmetry is what makes future-regime adaptivity worth something:
    a regime that can react to what has been observed hedges differently than one that cannot.
    Light is the active lever (cold/dark scenarios need supplemental light to meet the
    obligation), which is where the adaptivity shows. Used by the mechanism test.

    ``max_light_w_m2`` matters more than it looks: at the original 120 W/m² the two-stage optimum
    already saturates light in EVERY regime, so no rule can adapt and the affine branch is
    provably inert (asserted as such by the mechanism test). The default gives the lever headroom
    so the adaptivity the phase claims is actually reachable.
    """

    coeffs = MacroCoefficients(
        gas_kwh_per_degreeday_m2=0.058,
        biomass_kg_per_light_mol=0.00012,
        biomass_kg_per_co2_ppm=0.0,
    )
    scenarios = (
        PlanningScenario(
            period_outdoor_temperature_c=(8.0,) * n_days,
            period_solar_light_sum_mol_m2_day=(6.0,) * n_days,
            gas_price_per_kwh=0.04,
            probability=0.5,
        ),
        PlanningScenario(
            period_outdoor_temperature_c=(3.0,) * n_days,
            period_solar_light_sum_mol_m2_day=(3.0,) * n_days,
            gas_price_per_kwh=0.08,
            probability=0.5,
        ),
    )
    contracts = (
        CropContract(
            quantity_kg_m2=0.15,
            due_period=n_days,
            price_per_kg=80.0,
            shortfall_penalty_per_kg=95.0,
            surplus_penalty_per_kg=19.0,
            tolerance_fraction=0.05,
        ),
    )
    return PlanningInputs(
        n_days=n_days,
        regime_length_days=regime_length_days,
        base_temperature_c=10.0,
        min_temperature_c=16.0,
        max_temperature_c=24.0,
        max_light_w_m2=max_light_w_m2,
        light_w_to_mol_m2_day=0.2,
        max_co2_ppm=0.0,
        electricity_price_per_kwh=0.05,
        co2_price_per_kg=0.1,
        spot_price_per_kg=10.0,
        light_kwh_per_w=0.024,
        co2_kg_per_ppm=1e-4,
        cdd_required_per_contract={n_days: 40.0},
        coefficients=coeffs,
        scenarios=scenarios,
        contracts=contracts,
        settlement="cumulative_offtake",
        objective="cost_and_penalty",
    )


def _multiscenario_offtake_inputs(
    n_scenarios=8,
    n_days=28,
    regime_length_days=7,
    max_light_w_m2=200.0,
    solar_sigma=4.0,
    temperature_sigma=2.5,
    seed=20240,
):
    """The value-mechanism fixture: enough scenarios that a short lookback is a REAL restriction.

    Three properties are engineered, and each one is load-bearing (cycle-3 F2):

    * ``n_scenarios = 8`` so ``L * N_DISTURBANCE_CHANNELS = 3`` is strictly below ``S - 1 = 7``.
      The two-scenario fixture the mechanism test used to run on had ``S - 1 == 1``, so **every**
      regime's block was saturated at every lookback and the "restricted" affine class was
      unrestricted scenario-wise recourse — the assertions passed on a policy class that had
      already collapsed, and would have kept passing with the lookback machinery deleted.
    * The weather varies **per regime**, not just per scenario. With one deviation replicated into
      every regime slot, ``L=1`` and ``L=None`` span the same three directions and the lookback
      changes nothing measurable.
    * ``max_light_w_m2`` sits inside the distribution of per-scenario light requirements, so the
      lamp bound binds in the dark scenarios and not in the bright ones. That kink is what makes
      the perfect-foresight response a *non-affine* function of the disturbance and therefore
      makes ``affine < full recourse`` strict; without it the per-scenario optimum is exactly
      affine in the scenario's total solar and every policy class ties at perfect foresight.

    ``tie_break_weight`` is 0 so the three-way comparison is about the policy classes and not
    about an epsilon ramp that each arm pays differently.
    """

    rng = np.random.default_rng(seed)
    n_regimes = (n_days + regime_length_days - 1) // regime_length_days
    coeffs = MacroCoefficients(
        gas_kwh_per_degreeday_m2=0.058,
        biomass_kg_per_light_mol=0.00012,
        biomass_kg_per_co2_ppm=0.0,
    )
    scenarios = []
    for _ in range(n_scenarios):
        regime_temperature_c = 5.5 + rng.normal(scale=temperature_sigma, size=n_regimes)
        regime_solar = np.clip(4.5 + rng.normal(scale=solar_sigma, size=n_regimes), 0.2, None)
        scenarios.append(
            PlanningScenario(
                period_outdoor_temperature_c=tuple(
                    float(x) for x in np.repeat(regime_temperature_c, regime_length_days)[:n_days]
                ),
                period_solar_light_sum_mol_m2_day=tuple(
                    float(x) for x in np.repeat(regime_solar, regime_length_days)[:n_days]
                ),
                gas_price_per_kwh=float(np.exp(np.log(0.06) + rng.normal(scale=0.3))),
                probability=1.0 / n_scenarios,
            )
        )
    contracts = (
        CropContract(
            quantity_kg_m2=0.15,
            due_period=n_days,
            price_per_kg=80.0,
            shortfall_penalty_per_kg=95.0,
            surplus_penalty_per_kg=19.0,
            tolerance_fraction=0.05,
        ),
    )
    return PlanningInputs(
        n_days=n_days,
        regime_length_days=regime_length_days,
        base_temperature_c=10.0,
        min_temperature_c=16.0,
        max_temperature_c=24.0,
        max_light_w_m2=max_light_w_m2,
        light_w_to_mol_m2_day=0.2,
        max_co2_ppm=0.0,
        electricity_price_per_kwh=0.05,
        co2_price_per_kg=0.1,
        spot_price_per_kg=10.0,
        light_kwh_per_w=0.024,
        co2_kg_per_ppm=1e-4,
        cdd_required_per_contract={n_days: 40.0},
        coefficients=coeffs,
        scenarios=tuple(scenarios),
        contracts=contracts,
        settlement="cumulative_offtake",
        objective="cost_and_penalty",
        tie_break_weight=0.0,
    )


def _full_recourse_bound(inputs):
    """Upper bound on ANY causal policy: per-scenario levers, free from regime 1 on.

    Regime 0's levers are shared across scenarios (the here-and-now decision is still
    non-anticipative); every later regime gets its own per-scenario variable, which is perfect
    foresight on the sampled tree. The same ``_scenario_economics`` and ``_expected_objective``
    the LP paths use are called here, so the only difference from the affine assembly is the
    policy class — this is a bound on the affine value, not a different problem.

    Its purpose is to make the mechanism test *discriminating*: ``affine > two_stage`` alone is
    also satisfied by a degenerate affine class that has silently become full recourse, which is
    exactly the defect cycle 1 raised. ``two_stage < affine_L < bound`` is not.
    """

    import cvxpy as cp

    from greenflux.analysis import stochastic_planning as sp

    if inputs.optimize_contract_quantity:
        raise ValueError("the bound assumes a fixed commitment; optimize_contract_quantity=True")
    n_regimes = inputs.n_regimes()
    regime_map = sp._regime_map(inputs.n_days, inputs.regime_length_days)
    shared_temperature_c = cp.Variable()
    shared_light_w_m2 = cp.Variable()
    shared_co2_ppm = cp.Variable()
    constraints: list = []
    expected_terms: list = []
    scenario_margins: list = []
    delivered_out: list = []
    shortfall_out: list = []
    committed_out = [contract.quantity_kg_m2 for contract in inputs.contracts]

    for scenario in inputs.scenarios:
        temperature = cp.Variable(n_regimes)
        light = cp.Variable(n_regimes)
        co2 = cp.Variable(n_regimes)
        constraints += [
            temperature >= inputs.min_temperature_c,
            temperature <= inputs.max_temperature_c,
            light >= 0.0,
            light <= inputs.max_light_w_m2,
            co2 >= 0.0,
            co2 <= inputs.max_co2_ppm,
            # regime 0 is committed before anything is observed, exactly as the affine rule's a_0
            temperature[0] == shared_temperature_c,
            light[0] == shared_light_w_m2,
            co2[0] == shared_co2_ppm,
        ]
        temperature_daily = regime_map @ temperature
        light_daily = regime_map @ light
        co2_daily = regime_map @ co2
        cumulative_dd = inputs.initial_degree_days + cp.cumsum(
            temperature_daily - inputs.base_temperature_c
        )
        for due_day, cdd_required in inputs.cdd_required_per_contract.items():
            constraints.append(cumulative_dd[due_day - 1] >= cdd_required)
        scenario_margin = sp._scenario_economics(
            cp,
            inputs=inputs,
            scenario=scenario,
            temperature_daily=temperature_daily,
            light_daily=light_daily,
            co2_daily=co2_daily,
            committed_out=committed_out,
            constraints=constraints,
            delivered_out=delivered_out,
            shortfall_out=shortfall_out,
        )
        expected_terms.append(scenario.probability * scenario_margin)
        scenario_margins.append((scenario.probability, scenario_margin))

    objective_expr = sp._expected_objective(
        cp, inputs, expected_terms, scenario_margins, constraints
    )
    problem = cp.Problem(cp.Maximize(objective_expr), constraints)
    sp._solve(problem, cp)
    if problem.status != "optimal":
        raise AssertionError(f"the full-recourse bound did not solve: {problem.status}")
    return float(problem.value)


@unittest.skipUnless(HAS_CVXPY, "cvxpy not installed")
class AffineDecisionRuleTest(unittest.TestCase):
    """The causal affine decision-rule branch (R4): u_{r,s} = a_r + B_r @ (causal_mask * w_s).

    The real 112-day measurement of how the mechanism moves the here-and-now decision is Plan
    04-04's ``affine_on_vs_off_same_ensemble`` gate arm (it needs the simulator-calibrated
    coefficients, too heavy for a unit test); this suite pins the formulation guarantees and the
    mechanism's direction on a synthetic asymmetric off-take instance.
    """

    @staticmethod
    def _disturbances(scenarios, n_regimes, *, pattern="zero"):
        """Per-scenario disturbance vectors that honour the probability-weighted zero-mean
        contract ``sum_s p_s w_s == 0``.

        The contract is not a formality: ``a_r`` is priced as the mean lever, so an uncentred
        channel makes the reported plan something other than the policy the LP costed. The
        ``spread`` pattern is therefore explicitly re-centred, not merely "different per
        scenario" — an uncentred fixture is a violation, and ``PlanningInputs`` now rejects it.
        """

        n = n_regimes * 3  # temperature_c, solar_mol_m2_day, gas_price_log per regime
        out = []
        for i in range(len(scenarios)):
            w = np.zeros(n)
            if pattern == "spread":
                # scenario-dependent, regime-major: temp / solar / gas deviations
                w[0::3] = 0.5 + 0.25 * i
                w[1::3] = 0.2 + 0.1 * i
                w[2::3] = 0.05 + 0.02 * i
            out.append(w)
        probabilities = np.array([s.probability for s in scenarios], dtype=float)
        centre = probabilities @ np.array(out)
        return tuple(w - centre for w in out)

    def test_affine_on_with_zero_disturbances_equals_affine_off(self):
        """The strong B=0 => baseline guarantee: at zero disturbances the affine solve is the
        two-stage solve (same objective, same reported per-regime levers)."""

        base = _inputs(n_days=8, regime_length_days=4)
        n_regimes = base.n_regimes()
        affine = replace(
            base,
            affine_rule=True,
            scenario_disturbances=self._disturbances(base.scenarios, n_regimes, pattern="zero"),
        )
        off = solve_stochastic_plan(base)
        on = solve_stochastic_plan(affine)
        self.assertEqual(on.status, "optimal")
        # NOTE (AI-6): assertAlmostEqual(tuple, tuple, delta=...) is NOT a tolerance check —
        # unittest short-circuits on == and otherwise raises TypeError on tuple subtraction, so it
        # passes only on exact equality and *errors* rather than fails. Compare elementwise.
        # The reduction is exact in VALUE by construction (B == 0 reproduces the two-stage
        # objective term for term) but not in ARGMAX: light/co2 are nonneg=True on the two-stage
        # path and free-with-explicit->=0 on the affine path, the CDD rows are replicated per
        # scenario, and the row/column ordering differs, so under degeneracy the solver may pick a
        # different optimal vertex (the affine branch already returns -0.0 where two-stage
        # returns 0.0). Hence a tolerance, not exact equality, on the levers.
        self.assertAlmostEqual(on.expected_margin, off.expected_margin, places=9)
        np.testing.assert_allclose(on.temperature_c, off.temperature_c, rtol=0, atol=1e-6)
        np.testing.assert_allclose(on.light_w_m2, off.light_w_m2, rtol=0, atol=1e-6)
        np.testing.assert_allclose(on.co2_ppm, off.co2_ppm, rtol=0, atol=1e-6)

    def test_affine_off_ignores_present_disturbances(self):
        """Present-but-ignored scenario_disturbances on the two-stage path change nothing."""

        base = _inputs()
        n = base.n_regimes() * 3
        with_disturbances = replace(
            base, scenario_disturbances=(np.zeros(n), np.zeros(n))
        )
        a = solve_stochastic_plan(base)
        b = solve_stochastic_plan(with_disturbances)
        self.assertEqual(a.temperature_c, b.temperature_c)
        self.assertEqual(a.light_w_m2, b.light_w_m2)
        self.assertEqual(a.co2_ppm, b.co2_ppm)
        self.assertEqual(a.expected_margin, b.expected_margin)

    def test_affine_requires_scenario_disturbances(self):
        base = _inputs()
        n = base.n_regimes() * 3
        with self.assertRaisesRegex(ValueError, "scenario_disturbances"):
            replace(base, affine_rule=True)
        with self.assertRaisesRegex(ValueError, "scenario disturbance vectors"):
            replace(base, affine_rule=True, scenario_disturbances=(np.zeros(n),))
        with self.assertRaisesRegex(ValueError, "disturbance vector has shape"):
            replace(
                base,
                affine_rule=True,
                scenario_disturbances=(np.zeros(n - 1), np.zeros(n)),
            )
        with self.assertRaisesRegex(ValueError, "is not finite"):
            replace(
                base,
                affine_rule=True,
                scenario_disturbances=(np.array([np.nan] * n), np.zeros(n)),
            )

    @staticmethod
    def _dense_causal_mask(n_regimes, n_channels, lookback=None):
        """Independent re-derivation of the causal window, as a dense boolean mask.

        This lives in the TEST, not in production: ``_affine_blocks`` is the single definition the
        LP uses (there is no ``_causal_mask`` any more), so the mask here is an oracle written
        from the specification — ``regime r reads regimes max(0, r-L) <= j < r`` — rather than a
        second implementation that has to be kept in step with the first.
        """

        mask = np.zeros((n_regimes, n_regimes * n_channels), dtype=bool)
        for r in range(n_regimes):
            first = 0 if lookback is None else max(0, r - int(lookback))
            for j in range(first, r):
                mask[r, j * n_channels : (j + 1) * n_channels] = True
        return mask

    def test_the_permitted_blocks_exclude_future_dependence(self):
        """Causality is structural: regime r's block spans only regimes j < r, and regime 0's is
        empty. Asserted against ``_affine_blocks`` — the definition the LP actually declares its
        variables over — and cross-checked against an independently written dense mask."""

        from greenflux.analysis.stochastic_planning import _affine_blocks

        blocks, total = _affine_blocks(4, 3, None)
        mask = self._dense_causal_mask(4, 3, None)
        self.assertEqual(total, 3 * (0 + 1 + 2 + 3))
        self.assertEqual(blocks[0].width, 0)  # regime 0 sees no disturbance
        offset = 0
        for r, block in enumerate(blocks):
            self.assertEqual(block.regime, r)
            self.assertEqual(block.column_start, 0)
            self.assertEqual(block.column_stop, r * 3)  # strictly before r, never (r+1)*3
            self.assertEqual(block.width, int(mask[r].sum()))
            self.assertEqual(block.offset, offset)
            offset += block.width
        self.assertEqual(offset, total)

    def test_the_packed_regressor_reproduces_the_dense_masked_product(self):
        """``M_s @ b`` is exactly ``(mask ⊙ w) · B`` — the packing loses nothing and adds nothing.

        This is the equivalence an off-by-one in ``_affine_blocks`` would break: the oracle is the
        dense masked product, so widening ``column_stop`` to ``(regime+1)*n_channels`` (letting a
        regime read its own weather) fails here rather than passing silently.
        """

        from greenflux.analysis.stochastic_planning import (
            _affine_blocks,
            _affine_regressor,
        )

        rng = np.random.default_rng(4242)
        for n_regimes, lookback in [
            (n, lb)
            for n in (1, 2, 5, 9)
            for lb in (None, 1, 2, 3, n, n + 2)
        ]:
            blocks, total = _affine_blocks(n_regimes, 3, lookback)
            mask = self._dense_causal_mask(n_regimes, 3, lookback)
            self.assertEqual(total, int(mask.sum()), msg=f"n={n_regimes} L={lookback}")
            w = rng.normal(size=n_regimes * 3)
            if total == 0:
                continue
            b = rng.normal(size=total)
            packed = _affine_regressor(w, blocks, total) @ b
            # the dense form: scatter the packed coefficients back into a (n_regimes, n*3) B
            dense_b = np.zeros((n_regimes, n_regimes * 3))
            for block in blocks:
                if block.width == 0:
                    continue
                dense_b[block.regime, block.column_start : block.column_stop] = b[
                    block.offset : block.offset + block.width
                ]
            expected = (dense_b * mask) @ w
            np.testing.assert_allclose(
                packed, expected, rtol=0, atol=1e-13, err_msg=f"n={n_regimes} L={lookback}"
            )

    def test_the_lookback_window_narrows_the_permitted_blocks(self):
        """B4a: with a finite lookback L, regime r may only read regimes [max(0, r-L), r)."""

        from greenflux.analysis.stochastic_planning import _affine_blocks

        for lookback in (1, 2, 3):
            blocks, total = _affine_blocks(5, 3, lookback)
            mask = self._dense_causal_mask(5, 3, lookback)
            self.assertEqual(blocks[0].width, 0)
            self.assertEqual(total, int(mask.sum()))
            for r, block in enumerate(blocks):
                self.assertEqual(block.column_start, max(0, r - lookback) * 3, msg=f"{lookback=}")
                self.assertEqual(block.column_stop, r * 3, msg=f"{lookback=} {r=}")
                self.assertEqual(block.width, int(mask[r].sum()), msg=f"{lookback=} {r=}")
        # a lookback that spans the whole history is the unrestricted window
        for lookback in (4, 5, 10**6):
            self.assertEqual(_affine_blocks(5, 3, lookback), _affine_blocks(5, 3, None))

    def test_an_over_long_lookback_is_the_unrestricted_window(self):
        """F4: ``L >= n_regimes - 1`` describes exactly the unrestricted rule, so a policy fitted
        at such an L must be scoreable on the byte-identical ``L=None`` instance. It used to raise
        because ``_check_policy_matches`` compared the raw fields."""

        from greenflux.analysis.stochastic_planning import (
            _effective_lookback,
            evaluate_affine_policy,
        )

        self.assertIsNone(_effective_lookback(None, 4))
        self.assertEqual(_effective_lookback(1, 4), 1)
        self.assertEqual(_effective_lookback(2, 4), 2)
        self.assertIsNone(_effective_lookback(3, 4))  # == n_regimes - 1: nothing left to restrict
        self.assertIsNone(_effective_lookback(10**6, 4))

        base = _asymmetric_offtake_inputs(max_light_w_m2=200.0)
        n_regimes = base.n_regimes()
        self.assertEqual(n_regimes, 4)
        disturbances = self._centred_temperature_disturbances(base)
        margins = {}
        for lookback in (None, 4, 5, 10**6):
            fit = replace(
                base,
                affine_rule=True,
                scenario_disturbances=disturbances,
                affine_lookback_regimes=lookback,
            )
            plan = solve_stochastic_plan(fit)
            self.assertEqual(plan.status, "optimal")
            margins[lookback] = plan.expected_margin
            self.assertEqual(len(plan.affine_policy.rule_light_w_m2), 3 * (0 + 1 + 2 + 3))
            if lookback is not None:
                # scoring the over-long policy on the L=None instance must be accepted
                unrestricted = replace(
                    base,
                    affine_rule=True,
                    scenario_disturbances=disturbances,
                    affine_lookback_regimes=None,
                )
                scored = evaluate_affine_policy(unrestricted, plan.affine_policy)
                self.assertEqual(scored.status, "optimal")
        for lookback, margin in margins.items():
            self.assertAlmostEqual(margin, margins[None], places=9, msg=f"{lookback=}")

    def test_the_lookback_must_be_a_positive_int_or_none(self):
        base = _inputs()
        for bad in (0, -1, 2.5, True):
            with self.assertRaisesRegex(ValueError, "affine_lookback_regimes"):
                replace(base, affine_lookback_regimes=bad)
        self.assertIsNone(replace(base, affine_lookback_regimes=None).affine_lookback_regimes)
        self.assertEqual(replace(base, affine_lookback_regimes=3).affine_lookback_regimes, 3)

    def test_b_is_declared_over_the_permitted_block_only(self):
        """B4b: forbidden entries are not variables at all, so causality and the lookback are
        structural rather than data-enforced. The packed rule length is exactly the number of
        permitted coefficients — sum_r (min(r, L) * n_channels)."""

        import cvxpy as cp

        from greenflux.analysis import stochastic_planning as sp

        base = _inputs(n_days=20, regime_length_days=4)
        n_regimes = base.n_regimes()
        self.assertEqual(n_regimes, 5)
        for lookback, expected in ((None, 3 * (0 + 1 + 2 + 3 + 4)), (1, 3 * 4), (2, 3 * 7)):
            affine = replace(
                base,
                affine_rule=True,
                affine_lookback_regimes=lookback,
                scenario_disturbances=self._disturbances(
                    base.scenarios, n_regimes, pattern="spread"
                ),
            )
            built = sp._assemble(cp, affine.scenarios, affine)
            for variable in built.affine:
                self.assertEqual(variable.size, expected, msg=f"lookback={lookback}")
            sp._solve(built.problem, cp)
            self.assertEqual(built.problem.status, "optimal")
            policy = sp._affine_policy_from(built, affine)
            self.assertEqual(len(policy.rule_light_w_m2), expected)

    def test_uncentred_disturbances_are_rejected_by_name(self):
        """B5: the LP prices a_r as the mean lever, an identity that only holds when the
        regressors are centred on the scenario probabilities. An uncentred channel used to be
        accepted silently, letting the objective move lever mass through B against a constant
        regressor and drop a_r to dodge the tie-break ramp — reporting a plan that is not the
        policy it costed."""

        base = _inputs(n_days=8, regime_length_days=4)
        n_regimes = base.n_regimes()
        centred = list(self._disturbances(base.scenarios, n_regimes, pattern="spread"))
        # the exact fixture the old value-mechanism test used: a channel identical in every
        # scenario (component 1 of every regime == 0.5)
        offending = [w.copy() for w in centred]
        for w in offending:
            w[1::3] = 0.5
        with self.assertRaisesRegex(ValueError, "solar_mol_m2_day.*regime 0"):
            replace(base, affine_rule=True, scenario_disturbances=tuple(offending))
        # a single uncentred component in a later regime is named too
        offending2 = [w.copy() for w in centred]
        for w in offending2:
            w[1 * 3 + 2] += 0.25
        with self.assertRaisesRegex(ValueError, "gas_price_log.*regime 1"):
            replace(base, affine_rule=True, scenario_disturbances=tuple(offending2))
        # the centred fixture is accepted
        self.assertTrue(
            replace(base, affine_rule=True, scenario_disturbances=tuple(centred)).affine_rule
        )

    def test_probabilities_that_do_not_sum_to_one_are_rejected(self):
        """F4: ``a_r = sum_s p_s u_{r,s}`` needs unit probability mass as well as centred
        regressors — ``sum_s p_s (a_r + M_s b) = (sum_s p_s) a_r + M_{sum_s p_s w_s} b``. With
        ``(0.5, 0.3)`` the centring half passes while ``a_r`` is 0.8x the mean lever, so every
        documented claim about the reported plan being the priced policy fails silently."""

        base = _inputs(n_days=8, regime_length_days=4)
        n_regimes = base.n_regimes()
        deficient = replace(
            base,
            scenarios=tuple(
                replace(scenario, probability=p)
                for scenario, p in zip(base.scenarios, (0.5, 0.3))
            ),
        )
        # w = (1, -5/3) is centred on THESE weights (0.5*1 + 0.3*(-5/3) == 0) yet the mass is 0.8
        w0 = np.ones(n_regimes * 3)
        w1 = np.full(n_regimes * 3, -5.0 / 3.0)
        probabilities = np.array([s.probability for s in deficient.scenarios])
        np.testing.assert_allclose(probabilities @ np.array([w0, w1]), 0.0, atol=1e-15)
        with self.assertRaisesRegex(ValueError, "probabilities must sum to 1"):
            replace(deficient, affine_rule=True, scenario_disturbances=(w0, w1))
        # the same instance at unit mass is accepted
        self.assertTrue(
            replace(
                base,
                affine_rule=True,
                scenario_disturbances=self._disturbances(
                    base.scenarios, n_regimes, pattern="spread"
                ),
            ).affine_rule
        )

    def test_the_intercept_is_the_probability_weighted_mean_lever(self):
        """The identity the centring contract exists to protect: a_r == sum_s p_s u_{r,s}. It is
        what makes the reported plan the policy the objective priced, and what makes the
        tie-break ramp (now applied to the realized mean lever) un-arbitrageable."""

        import cvxpy as cp

        from greenflux.analysis import stochastic_planning as sp

        base = _asymmetric_offtake_inputs()
        affine = replace(
            base,
            affine_rule=True,
            scenario_disturbances=self._centred_temperature_disturbances(base),
        )
        built = sp._assemble(cp, affine.scenarios, affine)
        sp._solve(built.problem, cp)
        self.assertEqual(built.problem.status, "optimal")
        policy = sp._affine_policy_from(built, affine)
        probabilities = np.array([s.probability for s in affine.scenarios])
        levers = [policy.levers_for(w) for w in affine.scenario_disturbances]
        for index, intercept in enumerate(
            (
                policy.intercept_temperature_c,
                policy.intercept_light_w_m2,
                policy.intercept_co2_ppm,
            )
        ):
            mean_lever = probabilities @ np.array([lever[index] for lever in levers])
            np.testing.assert_allclose(mean_lever, intercept, rtol=0, atol=1e-9)

    def test_the_rank_diagnostic_shows_saturation_and_the_lookback_removes_it(self):
        """B4d: once a regime's masked block reaches rank n_scenarios-1 the map s -> B_r @ mw_s
        realises ANY vector of per-scenario values, so u_{r,s} is an unrestricted scenario-wise
        variable and the 'restricted' affine class has collapsed. Make that measurable."""

        from greenflux.analysis.stochastic_planning import affine_regressor_ranks

        # n_scenarios chosen so that L * n_channels (= 3) is strictly below n_scenarios - 1,
        # which is the condition under which a lookback-restricted block CANNOT saturate
        n_scenarios = 6
        n_regimes = 12
        rng = np.random.default_rng(11)
        raw = rng.normal(size=(n_scenarios, n_regimes * 3))
        stacked = raw - raw.mean(axis=0)
        scenarios = tuple(
            PlanningScenario(
                period_outdoor_temperature_c=(8.0,) * 12,
                period_solar_light_sum_mol_m2_day=(12.0,) * 12,
                gas_price_per_kwh=0.05,
                probability=1.0 / n_scenarios,
            )
            for _ in range(n_scenarios)
        )
        base = replace(_inputs(n_days=12, regime_length_days=1), scenarios=scenarios)
        self.assertEqual(base.n_regimes(), n_regimes)
        disturbances = tuple(stacked[i] for i in range(n_scenarios))

        unrestricted = affine_regressor_ranks(
            replace(base, affine_rule=True, scenario_disturbances=disturbances)
        )
        self.assertEqual(unrestricted[0].masked_columns, 0)
        self.assertFalse(unrestricted[0].saturated)
        self.assertTrue(unrestricted[-1].saturated)
        self.assertTrue(any(r.saturated for r in unrestricted))
        # with L * n_channels (3) < n_scenarios - 1 (5) the block cannot saturate
        restricted = affine_regressor_ranks(
            replace(
                base,
                affine_rule=True,
                scenario_disturbances=disturbances,
                affine_lookback_regimes=1,
            )
        )
        self.assertTrue(all(r.masked_columns <= 3 for r in restricted))
        self.assertFalse(any(r.saturated for r in restricted))

    def test_the_rank_diagnostic_refuses_a_bare_instance(self):
        from greenflux.analysis.stochastic_planning import affine_regressor_ranks

        with self.assertRaisesRegex(ValueError, "scenario_disturbances"):
            affine_regressor_ranks(_inputs())

    def test_the_applied_regime_zero_lever_is_scenario_independent(self):
        """Causality: the applied (regime-0) lever is a_0 for every scenario even when
        future-regime disturbances differ — the mask row 0 is zero, so regime 0 cannot see them.
        This is the formulation guarantee (NOT that the shared a_0 is invariant to future
        disturbances, which the objective coupling allows to move)."""

        from greenflux.analysis.stochastic_planning import _affine_blocks

        base = _inputs(n_days=8, regime_length_days=4)
        n_regimes = base.n_regimes()
        self.assertEqual(_affine_blocks(n_regimes, 3, None)[0][0].width, 0)
        affine = replace(
            base,
            affine_rule=True,
            scenario_disturbances=self._disturbances(
                base.scenarios, n_regimes, pattern="spread"
            ),
        )
        plan = solve_stochastic_plan(affine)
        self.assertEqual(plan.status, "optimal")
        # the committed regime-0 lever is a single scalar (the intercept) for every scenario
        self.assertTrue(np.isfinite(plan.temperature_c[0]))
        self.assertTrue(np.isfinite(plan.light_w_m2[0]))
        self.assertTrue(np.isfinite(plan.co2_ppm[0]))

    def test_affine_stays_lp_and_solves_deterministically(self):
        base = _inputs(n_days=8, regime_length_days=4)
        n_regimes = base.n_regimes()
        affine = replace(
            base,
            affine_rule=True,
            scenario_disturbances=self._disturbances(
                base.scenarios, n_regimes, pattern="spread"
            ),
        )
        first = solve_stochastic_plan(affine)
        second = solve_stochastic_plan(affine)
        self.assertEqual(first.status, "optimal")
        self.assertEqual(first.expected_margin, second.expected_margin)
        self.assertEqual(first.temperature_c, second.temperature_c)
        self.assertEqual(first.light_w_m2, second.light_w_m2)
        self.assertEqual(first.co2_ppm, second.co2_ppm)

    @staticmethod
    def _centred_temperature_disturbances(inputs, scale=1.0):
        """Per-scenario disturbance vectors carrying each scenario's temperature/solar/gas
        deviation from the **probability-weighted** ensemble mean — the 'already observed'
        weather the rule may react to.

        Every channel is genuinely centred. The pre-review version of this helper wrote a
        constant into the solar and gas slots (``w[1::3] = 0.5``, ``w[2::3] = 0.1``), identical in
        every scenario; that violated the zero-mean contract and let the LP arbitrage the
        tie-break split (drop ``a_light`` to 0 while every realized ``u_light`` stayed at 120),
        which the old mechanism test then read as adaptivity. It is now rejected outright.
        """

        n_regimes = inputs.n_regimes()
        probabilities = np.array([s.probability for s in inputs.scenarios], dtype=float)
        temps = np.array(
            [float(np.mean(s.period_outdoor_temperature_c)) for s in inputs.scenarios]
        )
        solar = np.array(
            [
                float(np.mean(s.period_solar_light_sum_mol_m2_day))
                for s in inputs.scenarios
            ]
        )
        gas = np.log(
            np.array([float(s.gas_price_per_kwh) for s in inputs.scenarios])
        )
        out = []
        for i in range(len(inputs.scenarios)):
            w = np.zeros(n_regimes * 3)
            w[0::3] = scale * (temps[i] - probabilities @ temps)
            w[1::3] = scale * (solar[i] - probabilities @ solar)
            w[2::3] = scale * (gas[i] - probabilities @ gas)
            out.append(w)
        centre = probabilities @ np.array(out)
        return tuple(w - centre for w in out)

    @staticmethod
    def _per_regime_centred_disturbances(inputs):
        """Per-regime, probability-centred disturbances: regime-mean temperature and solar
        deviations plus the scenario's log gas-price deviation.

        Unlike ``_centred_temperature_disturbances`` (one scenario-wide deviation replicated into
        every regime slot), the temperature/solar slots differ *between regimes*, which is what
        makes the lookback window a restriction with observable consequences rather than a
        relabelling of the same three directions.
        """

        n_regimes = inputs.n_regimes()
        length = inputs.regime_length_days
        probabilities = np.array([s.probability for s in inputs.scenarios], dtype=float)
        temperature_c = np.array(
            [
                [
                    float(np.mean(s.period_outdoor_temperature_c[r * length : (r + 1) * length]))
                    for r in range(n_regimes)
                ]
                for s in inputs.scenarios
            ]
        )
        solar = np.array(
            [
                [
                    float(
                        np.mean(s.period_solar_light_sum_mol_m2_day[r * length : (r + 1) * length])
                    )
                    for r in range(n_regimes)
                ]
                for s in inputs.scenarios
            ]
        )
        gas = np.log(np.array([float(s.gas_price_per_kwh) for s in inputs.scenarios]))
        out = []
        for index in range(len(inputs.scenarios)):
            w = np.zeros(n_regimes * 3)
            w[0::3] = temperature_c[index] - probabilities @ temperature_c
            w[1::3] = solar[index] - probabilities @ solar
            w[2::3] = gas[index] - probabilities @ gas
            out.append(w)
        centre = probabilities @ np.array(out)
        return tuple(w - centre for w in out)

    def test_a_saturated_lever_leaves_the_rule_inert(self):
        """The honest null: where the two-stage optimum already saturates the lever there is
        nothing for a rule to adapt, and the affine solve reproduces the two-stage one exactly.

        The pre-review mechanism test recorded this null as a 1.8e-4 "improvement": its fixture
        wrote a scenario-constant into two channels, so the whole difference was an avoided
        tie-break ramp while the realized ``u_light`` was 120 in every regime AND every scenario.
        Centred disturbances make the null visible — ``||B|| == 0``, equal objectives.
        """

        saturated = _asymmetric_offtake_inputs(max_light_w_m2=120.0)
        saturated_off = solve_stochastic_plan(saturated)
        saturated_on = solve_stochastic_plan(
            replace(
                saturated,
                affine_rule=True,
                scenario_disturbances=self._centred_temperature_disturbances(saturated),
            )
        )
        self.assertEqual(saturated_off.light_w_m2, (120.0,) * saturated.n_regimes())
        self.assertAlmostEqual(
            saturated_on.expected_margin, saturated_off.expected_margin, places=9
        )
        self.assertAlmostEqual(saturated_on.affine_policy.b_norm_frobenius(), 0.0, places=9)

    def test_future_adaptivity_changes_the_committed_plan(self):
        """The value mechanism: a SHORT-lookback affine rule beats the two-stage plan and is
        still strictly worse than perfect foresight — so the gain is adaptivity, not collapse.

        What this number measures. ``two_stage`` commits one lever path for every scenario;
        ``affine_L1`` lets regimes 1..3 respond linearly to the *previous* regime's three observed
        channels; ``full recourse`` lets every regime from 1 on take a free per-scenario value
        (perfect foresight on the sampled tree, sharing only the here-and-now regime-0 lever).
        The discriminating claim is the strict sandwich ``two_stage < affine_L1 < bound``: the
        left inequality says the rule adapts, and the RIGHT inequality is what says the policy
        class is still restricted.

        Cycle-3 F2: the previous version asserted only ``affine > two_stage``, on a two-scenario
        fixture where ``S - 1 == 1`` made every regime's block saturated at every lookback. The
        affine optimum there equalled full recourse to 9e-16 at every ``L`` including 1 — the
        entire "gain" was perfect foresight, and every assertion would have survived deleting the
        lookback machinery. The fixture here keeps ``L * n_channels = 3 < S - 1 = 7`` and is
        asserted to have no saturated regime, and the upper bound is checked explicitly.

        The lookback sweep is asserted too, because it shows both directions at once: shrinking
        ``L`` costs value (a real restriction) and the unrestricted rule reaches the
        perfect-foresight bound exactly (a collapsed one). Note that ``L=2`` reaches most of the
        way to the bound while saturating no regime — saturation is sufficient for collapse, not
        necessary, and this fixture demonstrates it.
        """

        base = _multiscenario_offtake_inputs()
        disturbances = self._per_regime_centred_disturbances(base)
        n_scenarios = len(base.scenarios)
        self.assertEqual(n_scenarios, 8)
        self.assertEqual(base.n_regimes(), 4)
        self.assertEqual(base.tie_break_weight, 0.0)  # no epsilon in the three-way comparison

        # the policy class is genuinely restricted: 3 permitted coefficients per regime against
        # the 7 degrees of freedom a scenario-wise decision would need
        ranks_l1 = affine_regressor_ranks(
            replace(
                base,
                affine_rule=True,
                scenario_disturbances=disturbances,
                affine_lookback_regimes=1,
            )
        )
        self.assertEqual([r.masked_columns for r in ranks_l1], [0, 3, 3, 3])
        self.assertEqual([r.rank for r in ranks_l1], [0, 3, 3, 3])
        self.assertFalse(
            any(r.saturated for r in ranks_l1),
            msg=f"the fixture degenerated: {ranks_l1}",
        )

        two_stage = solve_stochastic_plan(base)
        self.assertEqual(two_stage.status, "optimal")
        bound = _full_recourse_bound(base)

        margins = {}
        policies = {}
        for lookback in (1, 2, None):
            plan = solve_stochastic_plan(
                replace(
                    base,
                    affine_rule=True,
                    scenario_disturbances=disturbances,
                    affine_lookback_regimes=lookback,
                )
            )
            self.assertEqual(plan.status, "optimal")
            margins[lookback] = plan.expected_margin
            policies[lookback] = plan.affine_policy

        # THE discriminating inequality, with margin far above solver noise
        self.assertLess(two_stage.expected_margin, margins[1] - 1e-4)
        self.assertLess(margins[1], bound - 1e-4)
        # the lookback is a real restriction in both directions
        self.assertLess(margins[1], margins[2] - 1e-4)
        self.assertLess(margins[2], margins[None] - 1e-4)
        # ... and the unrestricted rule has collapsed into perfect foresight
        self.assertAlmostEqual(margins[None], bound, places=9)

        # the L=1 rule is adaptive, and regime 0 is not: the non-anticipativity guarantee
        spread = affine_lever_spread(policies[1], disturbances)
        self.assertGreater(spread.max_abs(), 1.0)
        self.assertAlmostEqual(spread.light_w_m2[0], 0.0, places=12)
        self.assertAlmostEqual(spread.temperature_c[0], 0.0, places=12)
        levers = [policies[1].levers_for(w)[1] for w in disturbances]
        self.assertGreater(float(np.max(np.abs(levers[0] - levers[1]))), 1.0)
        for lever in levers[1:]:
            self.assertAlmostEqual(float(lever[0]), float(levers[0][0]), places=12)

    def test_a_shorter_lookback_is_a_strictly_smaller_policy_class(self):
        """B4a: the lookback is a restriction, so its in-sample optimum is monotonically
        non-increasing as L shrinks, and it is bounded above by the unrestricted rule."""

        base = _asymmetric_offtake_inputs(max_light_w_m2=200.0)
        disturbances = self._centred_temperature_disturbances(base)
        margins = {}
        for lookback in (1, 2, None):
            plan = solve_stochastic_plan(
                replace(
                    base,
                    affine_rule=True,
                    scenario_disturbances=disturbances,
                    affine_lookback_regimes=lookback,
                )
            )
            self.assertEqual(plan.status, "optimal")
            margins[lookback] = plan.expected_margin
        self.assertLessEqual(margins[1], margins[2] + 1e-9)
        self.assertLessEqual(margins[2], margins[None] + 1e-9)

    def test_a_fitted_policy_can_be_pinned_and_scored_out_of_sample(self):
        """B4c: the in-sample optimum is an UPPER BOUND on a rule's value; the honest number pins
        (a, B) and evaluates them on fresh disturbances.

        Two properties are asserted. (1) Self-consistency: re-scored on the ensemble it was fitted
        to, the pinned policy reproduces the fitting optimum exactly — so the evaluation prices
        the same problem. (2) The pinned rule really is pinned: a different, un-fitted ensemble
        generally scores worse than the in-sample optimum.

        **Cycle-3 note (F1).** This test used to run at ``tie_break_weight=0.0``, which is
        precisely the setting under which the mismatch it exists to catch disappears: the fitting
        objective and ``evaluate_fixed_plan`` subtracted the tie-break ramp and
        ``evaluate_affine_policy`` did not, so the affine arm was credited a term the two-stage
        control was debited and every comparison between them was inflated by the sum. It now runs
        at the **study's** ``tie_break_weight`` (the dataclass default, 1e-6), so the two scorers
        must agree on one scale; the ``0.0`` case is checked alongside it as the degenerate arm.
        """

        from greenflux.analysis.stochastic_planning import evaluate_affine_policy

        base = _asymmetric_offtake_inputs(max_light_w_m2=200.0)
        self.assertEqual(base.tie_break_weight, 1e-6)  # the study's setting, not a disabled one
        disturbances = self._centred_temperature_disturbances(base)
        fit_inputs = replace(
            base,
            affine_rule=True,
            scenario_disturbances=disturbances,
            affine_lookback_regimes=1,
        )
        fitted = solve_stochastic_plan(fit_inputs)
        self.assertEqual(fitted.status, "optimal")

        in_sample = evaluate_affine_policy(fit_inputs, fitted.affine_policy)
        self.assertEqual(in_sample.status, "optimal")
        self.assertAlmostEqual(
            in_sample.expected_margin, fitted.expected_margin, places=7
        )
        # the fitted levers are feasible on their own ensemble, so nothing saturates
        self.assertAlmostEqual(in_sample.clipped_temperature_c, 0.0, places=7)
        self.assertAlmostEqual(in_sample.clipped_light_w_m2, 0.0, places=7)
        self.assertAlmostEqual(in_sample.clipped_co2_ppm, 0.0, places=7)
        self.assertGreater(in_sample.min_degree_day_slack, -1e-6)

        # a fresh (out-of-sample) disturbance set: same channels, doubled deviations
        fresh = replace(
            base,
            affine_rule=True,
            scenario_disturbances=self._centred_temperature_disturbances(base, scale=2.0),
            affine_lookback_regimes=1,
        )
        out_of_sample = evaluate_affine_policy(fresh, fitted.affine_policy)
        self.assertEqual(out_of_sample.status, "optimal")
        self.assertLessEqual(
            out_of_sample.expected_margin, fitted.expected_margin + 1e-9
        )

        # the degenerate arm: with the tie-break disabled the two scorers must still agree, and
        # the difference between the two settings is exactly the ramp on the applied levers
        zero_tb = replace(fit_inputs, tie_break_weight=0.0)
        fitted_zero = solve_stochastic_plan(zero_tb)
        self.assertAlmostEqual(
            evaluate_affine_policy(zero_tb, fitted_zero.affine_policy).expected_margin,
            fitted_zero.expected_margin,
            places=9,
        )
        n_regimes = base.n_regimes()
        ramp = np.arange(n_regimes, dtype=float) / n_regimes
        probabilities = np.array([s.probability for s in base.scenarios], dtype=float)
        levers = [fitted.affine_policy.levers_for(w) for w in disturbances]
        mean_light = probabilities @ np.array([lever[1] for lever in levers])
        mean_co2 = probabilities @ np.array([lever[2] for lever in levers])
        self.assertAlmostEqual(
            in_sample.expected_margin
            + base.tie_break_weight * float(ramp @ mean_light + ramp @ mean_co2),
            evaluate_affine_policy(zero_tb, fitted.affine_policy).expected_margin,
            places=9,
        )

    def test_policy_evaluation_refuses_a_mismatched_instance(self):
        from greenflux.analysis.stochastic_planning import evaluate_affine_policy

        base = _asymmetric_offtake_inputs(max_light_w_m2=200.0)
        disturbances = self._centred_temperature_disturbances(base)
        fit_inputs = replace(
            base,
            affine_rule=True,
            scenario_disturbances=disturbances,
            affine_lookback_regimes=1,
        )
        policy = solve_stochastic_plan(fit_inputs).affine_policy
        with self.assertRaisesRegex(ValueError, "affine_rule=True"):
            evaluate_affine_policy(base, policy)
        with self.assertRaisesRegex(ValueError, "lookback"):
            evaluate_affine_policy(replace(fit_inputs, affine_lookback_regimes=2), policy)
        longer = _asymmetric_offtake_inputs(n_days=56, max_light_w_m2=200.0)
        with self.assertRaisesRegex(ValueError, "regimes"):
            evaluate_affine_policy(
                replace(
                    longer,
                    affine_rule=True,
                    scenario_disturbances=self._centred_temperature_disturbances(longer),
                    affine_lookback_regimes=1,
                ),
                policy,
            )

    def test_the_lever_spread_is_identified_where_the_b_norm_is_not(self):
        """B4b: ||B|| is only identified up to the regressor's null space — two lookbacks that
        admit the same optimal policy can report different Frobenius norms. max_s |u - a| reads
        the realized policy instead, so it agrees."""

        base = _asymmetric_offtake_inputs(max_light_w_m2=200.0)
        disturbances = self._centred_temperature_disturbances(base)
        n_regimes = base.n_regimes()
        wide = solve_stochastic_plan(
            replace(
                base,
                affine_rule=True,
                scenario_disturbances=disturbances,
                affine_lookback_regimes=None,
            )
        )
        # a lookback at least as long as the horizon admits exactly the same policies
        same = solve_stochastic_plan(
            replace(
                base,
                affine_rule=True,
                scenario_disturbances=disturbances,
                affine_lookback_regimes=n_regimes,
            )
        )
        self.assertAlmostEqual(wide.expected_margin, same.expected_margin, places=9)
        from greenflux.analysis.stochastic_planning import affine_lever_spread

        np.testing.assert_allclose(
            affine_lever_spread(wide.affine_policy, disturbances).light_w_m2,
            affine_lever_spread(same.affine_policy, disturbances).light_w_m2,
            rtol=0,
            atol=1e-7,
        )

    def test_the_b_tie_break_is_opt_in_and_selects_a_smaller_rule(self):
        """The optional epsilon-||B||_1 term identifies B without moving the optimum measurably."""

        base = _asymmetric_offtake_inputs(max_light_w_m2=200.0)
        disturbances = self._centred_temperature_disturbances(base)
        plain = solve_stochastic_plan(
            replace(base, affine_rule=True, scenario_disturbances=disturbances)
        )
        tied = solve_stochastic_plan(
            replace(
                base,
                affine_rule=True,
                scenario_disturbances=disturbances,
                affine_b_tie_break_weight=1e-9,
            )
        )
        self.assertEqual(tied.status, "optimal")
        self.assertAlmostEqual(tied.expected_margin, plain.expected_margin, places=6)
        self.assertLessEqual(
            tied.affine_policy.b_norm_frobenius(),
            plain.affine_policy.b_norm_frobenius() + 1e-6,
        )
        with self.assertRaisesRegex(ValueError, "affine_b_tie_break_weight"):
            replace(base, affine_b_tie_break_weight=-1.0)

    def test_affine_rule_without_disturbances_cannot_silently_downgrade(self):
        """AI-7: the assembly dispatches on the flag alone. There is no way to reach the
        two-stage branch with affine_rule=True — __post_init__ makes the state unconstructible."""

        base = _inputs()
        with self.assertRaisesRegex(ValueError, "scenario_disturbances"):
            replace(base, affine_rule=True, scenario_disturbances=None)
        n_regimes = base.n_regimes()
        affine = replace(
            base,
            affine_rule=True,
            scenario_disturbances=self._disturbances(
                base.scenarios, n_regimes, pattern="spread"
            ),
        )
        import cvxpy as cp

        from greenflux.analysis import stochastic_planning as sp

        built = sp._assemble(cp, affine.scenarios, affine)
        self.assertIsNotNone(built.affine)  # the affine branch, not the two-stage one

    def test_single_regime_affine_is_inert(self):
        """With one regime the causal mask is all zero, so the affine solve equals the off solve."""

        base = _inputs(n_days=4, regime_length_days=4)
        self.assertEqual(base.n_regimes(), 1)
        on = solve_stochastic_plan(
            replace(
                base,
                affine_rule=True,
                scenario_disturbances=self._disturbances(
                    base.scenarios, base.n_regimes(), pattern="spread"
                ),
            )
        )
        off = solve_stochastic_plan(base)
        self.assertEqual(on.status, "optimal")
        # elementwise, not assertAlmostEqual(tuple, tuple, delta=...) — see AI-6 above
        self.assertAlmostEqual(on.expected_margin, off.expected_margin, places=9)
        np.testing.assert_allclose(on.temperature_c, off.temperature_c, rtol=0, atol=1e-6)
        np.testing.assert_allclose(on.light_w_m2, off.light_w_m2, rtol=0, atol=1e-6)
        np.testing.assert_allclose(on.co2_ppm, off.co2_ppm, rtol=0, atol=1e-6)

    def test_affine_ws_and_eev_raise(self):
        """WS/EEV solve single/mean scenarios; an affine rule over a collapsed ensemble is
        undefined, so those entry points raise loudly rather than read a wrong number."""

        from greenflux.analysis.stochastic_planning import (
            solve_mean_value_plan,
            wait_and_see_value,
        )

        base = _inputs()
        affine = replace(
            base,
            affine_rule=True,
            scenario_disturbances=self._disturbances(
                base.scenarios, base.n_regimes(), pattern="zero"
            ),
        )
        with self.assertRaisesRegex(ValueError, "affine_rule"):
            solve_mean_value_plan(affine)
        with self.assertRaisesRegex(ValueError, "affine_rule"):
            wait_and_see_value(affine)
        with self.assertRaisesRegex(ValueError, "affine_rule"):
            stochastic_value_metrics(affine)
        # the off path is unchanged
        self.assertIsNotNone(stochastic_value_metrics(base))


if __name__ == "__main__":
    unittest.main()
