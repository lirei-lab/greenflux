import unittest
from dataclasses import replace

from greenflux.analysis.economics import CropContract
from greenflux.analysis.planning_surrogate import MacroCoefficients
from greenflux.analysis.scenarios import PlanningScenario
from greenflux.analysis.stochastic_planning import PlanningInputs, solve_stochastic_plan

try:
    import cvxpy  # noqa: F401

    HAS_CVXPY = True
except ImportError:
    HAS_CVXPY = False


def _inputs(n_periods=4):
    coeffs = MacroCoefficients(
        gas_kwh_per_degreeday_m2=0.5,
        biomass_kg_per_light_mol=0.02,
        biomass_kg_per_co2_ppm=1e-4,
    )
    scenarios = (
        PlanningScenario(
            period_outdoor_temperature_c=(8.0,) * n_periods,
            period_solar_light_sum_mol_m2_day=(15.0,) * n_periods,
            gas_price_per_kwh=0.04,
            probability=0.5,
        ),
        PlanningScenario(
            period_outdoor_temperature_c=(6.0,) * n_periods,
            period_solar_light_sum_mol_m2_day=(12.0,) * n_periods,
            gas_price_per_kwh=0.08,
            probability=0.5,
        ),
    )
    contracts = (
        CropContract(
            quantity_kg_m2=2.0,
            due_period=n_periods,
            price_per_kg=3.0,
            shortfall_penalty_per_kg=5.0,
        ),
    )
    return PlanningInputs(
        n_periods=n_periods,
        period_days=7.0,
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
        cdd_required_per_contract={n_periods: 300.0},
        coefficients=coeffs,
        scenarios=scenarios,
        contracts=contracts,
    )


@unittest.skipUnless(HAS_CVXPY, "cvxpy not installed")
class SolveStochasticPlanTest(unittest.TestCase):
    def test_solves_to_optimal_and_respects_bounds(self):
        result = solve_stochastic_plan(_inputs())
        self.assertEqual(result.status, "optimal")
        for t in result.temperature_c:
            self.assertGreaterEqual(t, 16.0 - 1e-6)
            self.assertLessEqual(t, 24.0 + 1e-6)
        self.assertEqual(len(result.temperature_c), 4)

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


if __name__ == "__main__":
    unittest.main()
