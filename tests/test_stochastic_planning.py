import unittest
from dataclasses import replace

from greenflux.analysis.economics import CropContract
from greenflux.analysis.planning_surrogate import MacroCoefficients
from greenflux.analysis.scenarios import PlanningScenario
from greenflux.analysis.stochastic_planning import (
    PlanningInputs,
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
        boiler_efficiency=0.9,
        light_kwh_per_w=0.024,
        co2_kg_per_ppm=1e-4,
        cdd_required_per_contract={n_days: 40.0},
        coefficients=coeffs,
        scenarios=scenarios,
        contracts=contracts,
    )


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
            boiler_efficiency=0.9,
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


if __name__ == "__main__":
    unittest.main()
