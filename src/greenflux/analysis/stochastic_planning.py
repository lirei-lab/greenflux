"""Two-stage stochastic LP for macro greenhouse planning (cvxpy).

Resolution follows the standard two-time-scale decomposition of greenhouse optimal control
(van Henten): the crop/decision layer is sampled **daily** — degree-days, daily light integral
(DLI) and costs are daily aggregates that integrate the real day-to-day weather — while the
sub-daily climate dynamics are left to the forward simulator. Committed management targets are
**piecewise-constant over weekly regimes** (one value per `regime_length_days` block), matching
how growers commit tactical setpoints and the ~7-day tomato truss rhythm; delivery contracts are
due on specific days layered on the daily cumulative state.

First-stage decisions (committed, scenario-independent): per-regime temperature, supplemental
light, CO2. Second-stage recourse (per scenario, per day): harvest, deliveries, shortfalls.
Degree-days enter as linear delivery-timing constraints (the maturation×yield product is
deliberately avoided — it is bilinear/non-convex). Objective: maximize expected
[contract revenue + spot surplus − shortfall − energy cost].
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from greenflux.analysis._optional import require_cvxpy
from greenflux.analysis.economics import CropContract
from greenflux.analysis.planning_surrogate import MacroCoefficients
from greenflux.analysis.scenarios import PlanningScenario


@dataclass(frozen=True)
class PlanningInputs:
    """Everything the LP needs. Prices/limits are illustrative constants.

    Dynamics run over ``n_days`` daily steps; committed levers are piecewise-constant over
    ``regime_length_days``-day regimes. Scenario weather arrays and ``cdd_required`` keys /
    contract ``due_period`` are **daily** indices (1-based day within the horizon).
    """

    n_days: int
    regime_length_days: int
    base_temperature_c: float
    min_temperature_c: float
    max_temperature_c: float
    max_light_w_m2: float
    light_w_to_mol_m2_day: float
    max_co2_ppm: float
    electricity_price_per_kwh: float
    co2_price_per_kg: float
    spot_price_per_kg: float
    boiler_efficiency: float
    light_kwh_per_w: float
    co2_kg_per_ppm: float
    cdd_required_per_contract: dict[int, float]
    coefficients: MacroCoefficients
    scenarios: tuple[PlanningScenario, ...]
    contracts: tuple[CropContract, ...]

    def n_regimes(self) -> int:
        return (self.n_days + self.regime_length_days - 1) // self.regime_length_days


@dataclass(frozen=True)
class PlanningResult:
    """The committed plan (one value per weekly regime) + expected economics."""

    status: str
    expected_margin: float
    temperature_c: tuple[float, ...]
    light_w_m2: tuple[float, ...]
    co2_ppm: tuple[float, ...]
    per_scenario_delivered_kg_m2: tuple[float, ...]
    per_scenario_shortfall_kg_m2: tuple[float, ...]


def _regime_map(n_days: int, regime_length_days: int) -> np.ndarray:
    """Binary (n_days × n_regimes) map expanding per-regime values to per-day values."""

    n_regimes = (n_days + regime_length_days - 1) // regime_length_days
    matrix = np.zeros((n_days, n_regimes), dtype=float)
    for day in range(n_days):
        matrix[day, day // regime_length_days] = 1.0
    return matrix


def solve_stochastic_plan(inputs: PlanningInputs) -> PlanningResult:
    """Assemble and solve the two-stage daily/regime LP; return the committed plan."""

    cp = require_cvxpy()
    n_days = inputs.n_days
    n_regimes = inputs.n_regimes()
    regime_map = _regime_map(n_days, inputs.regime_length_days)
    c = inputs.coefficients

    # First-stage decision variables: one committed value per weekly regime.
    temperature = cp.Variable(n_regimes, name="temperature_c")
    light = cp.Variable(n_regimes, name="light_w_m2", nonneg=True)
    co2 = cp.Variable(n_regimes, name="co2_ppm", nonneg=True)

    # Expand committed regime values to daily series (piecewise-constant).
    temperature_daily = regime_map @ temperature
    light_daily = regime_map @ light
    co2_daily = regime_map @ co2

    constraints = [
        temperature >= inputs.min_temperature_c,
        temperature <= inputs.max_temperature_c,
        light <= inputs.max_light_w_m2,
        co2 <= inputs.max_co2_ppm,
    ]

    # Daily degree-days (days=1 per step) and cumulative degree-days.
    degree_days = temperature_daily - inputs.base_temperature_c
    cumulative_dd = cp.cumsum(degree_days)

    # Delivery-timing feasibility: enough thermal time accumulated by each contract's due day.
    for due_day, cdd_req in inputs.cdd_required_per_contract.items():
        constraints.append(cumulative_dd[due_day - 1] >= cdd_req)

    expected_terms = []
    delivered_out = []
    shortfall_out = []

    for scenario in inputs.scenarios:
        outdoor = np.asarray(scenario.period_outdoor_temperature_c, dtype=float)
        solar_dli = np.asarray(scenario.period_solar_light_sum_mol_m2_day, dtype=float)

        dli_daily = solar_dli + inputs.light_w_to_mol_m2_day * light_daily
        biomass_rate = c.biomass_kg_per_light_mol * dli_daily + c.biomass_kg_per_co2_ppm * co2_daily
        potential_yield = cp.cumsum(biomass_rate)  # kg/m² accumulated (days=1)

        harvest = cp.Variable(n_days, nonneg=True)
        cumulative_harvest = cp.cumsum(harvest)
        constraints.append(cumulative_harvest <= potential_yield)

        scenario_revenue = 0.0
        scenario_penalty = 0.0
        cumulative_contract_delivery = 0.0
        for contract in inputs.contracts:
            deliver = cp.Variable(nonneg=True)
            constraints.append(
                deliver
                <= cumulative_harvest[contract.due_period - 1] - cumulative_contract_delivery
            )
            constraints.append(deliver <= contract.quantity_kg_m2)
            cumulative_contract_delivery = cumulative_contract_delivery + deliver
            scenario_revenue = scenario_revenue + contract.price_per_kg * deliver

            shortfall = cp.Variable(nonneg=True)
            constraints.append(shortfall >= contract.quantity_kg_m2 - deliver)
            scenario_penalty = scenario_penalty + contract.shortfall_penalty_per_kg * shortfall

            delivered_out.append(deliver)
            shortfall_out.append(shortfall)

        surplus = cumulative_harvest[n_days - 1] - cumulative_contract_delivery
        scenario_revenue = scenario_revenue + inputs.spot_price_per_kg * surplus

        # Energy cost (daily gas per degree of outdoor deficit; days=1).
        deficit = cp.pos(temperature_daily - cp.Constant(outdoor))
        gas_kwh = c.gas_kwh_per_degreeday_m2 * cp.sum(deficit) / inputs.boiler_efficiency
        gas_cost = scenario.gas_price_per_kwh * gas_kwh
        light_cost = inputs.electricity_price_per_kwh * inputs.light_kwh_per_w * cp.sum(light_daily)
        co2_cost = inputs.co2_price_per_kg * inputs.co2_kg_per_ppm * cp.sum(co2_daily)

        scenario_margin = scenario_revenue - scenario_penalty - gas_cost - light_cost - co2_cost
        expected_terms.append(scenario.probability * scenario_margin)

    objective = cp.Maximize(cp.sum(cp.hstack(expected_terms)))
    problem = cp.Problem(objective, constraints)
    problem.solve()

    def _scalars(variables):
        return tuple(float(v.value) if v.value is not None else 0.0 for v in variables)

    def _vector(variable):
        return tuple(float(x) for x in variable.value) if variable.value is not None else tuple()

    return PlanningResult(
        status=problem.status,
        expected_margin=float(problem.value) if problem.value is not None else float("nan"),
        temperature_c=_vector(temperature),
        light_w_m2=_vector(light),
        co2_ppm=_vector(co2),
        per_scenario_delivered_kg_m2=_scalars(delivered_out),
        per_scenario_shortfall_kg_m2=_scalars(shortfall_out),
    )
