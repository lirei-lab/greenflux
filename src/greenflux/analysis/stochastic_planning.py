"""Two-stage stochastic LP for macro greenhouse planning (cvxpy).

First-stage decisions (committed, scenario-independent): per-period temperature,
supplemental light, CO2 enrichment. Second-stage recourse (per scenario): harvest,
deliveries, shortfalls. Degree-days enter as linear delivery-timing constraints; the
maturation×yield product is deliberately avoided (it is bilinear/non-convex).
Objective: maximize expected [contract revenue + spot surplus − shortfall − energy cost].
"""

from __future__ import annotations

from dataclasses import dataclass

from greenflux.analysis._optional import require_cvxpy
from greenflux.analysis.economics import CropContract
from greenflux.analysis.planning_surrogate import MacroCoefficients
from greenflux.analysis.scenarios import PlanningScenario


@dataclass(frozen=True)
class PlanningInputs:
    """Everything the LP needs. Prices/limits are illustrative constants."""

    n_periods: int
    period_days: float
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


@dataclass(frozen=True)
class PlanningResult:
    """The committed plan + expected economics."""

    status: str
    expected_margin: float
    temperature_c: tuple[float, ...]
    light_w_m2: tuple[float, ...]
    co2_ppm: tuple[float, ...]
    per_scenario_delivered_kg_m2: tuple[float, ...]
    per_scenario_shortfall_kg_m2: tuple[float, ...]


def solve_stochastic_plan(inputs: PlanningInputs) -> PlanningResult:
    """Assemble and solve the two-stage LP; return the committed plan + economics."""

    cp = require_cvxpy()
    n = inputs.n_periods
    days = inputs.period_days
    c = inputs.coefficients

    # First-stage decision variables.
    temperature = cp.Variable(n, name="temperature_c")
    light = cp.Variable(n, name="light_w_m2", nonneg=True)
    co2 = cp.Variable(n, name="co2_ppm", nonneg=True)

    constraints = [
        temperature >= inputs.min_temperature_c,
        temperature <= inputs.max_temperature_c,
        light <= inputs.max_light_w_m2,
        co2 <= inputs.max_co2_ppm,
    ]

    # Degree-days and cumulative degree-days (linear in temperature).
    degree_days = (temperature - inputs.base_temperature_c) * days
    cumulative_dd = cp.cumsum(degree_days)

    # Delivery-timing feasibility: enough thermal time accumulated by each due period.
    for due_period, cdd_req in inputs.cdd_required_per_contract.items():
        constraints.append(cumulative_dd[due_period - 1] >= cdd_req)

    expected_terms = []
    delivered_out = []
    shortfall_out = []

    for scenario in inputs.scenarios:
        dli = [
            scenario.period_solar_light_sum_mol_m2_day[p]
            + inputs.light_w_to_mol_m2_day * light[p]
            for p in range(n)
        ]
        biomass_rate = [
            c.biomass_kg_per_light_mol * dli[p] + c.biomass_kg_per_co2_ppm * co2[p]
            for p in range(n)
        ]
        potential_yield = cp.cumsum(cp.hstack([biomass_rate[p] * days for p in range(n)]))

        harvest = cp.Variable(n, nonneg=True)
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

        # Spot value of surplus harvest beyond contract deliveries.
        surplus = cumulative_harvest[n - 1] - cumulative_contract_delivery
        scenario_revenue = scenario_revenue + inputs.spot_price_per_kg * surplus

        # Energy cost.
        deficit = cp.pos(temperature - cp.Constant(list(scenario.period_outdoor_temperature_c)))
        gas_kwh = (
            c.gas_kwh_per_degreeday_m2 * cp.sum(deficit * days) / inputs.boiler_efficiency
        )
        gas_cost = scenario.gas_price_per_kwh * gas_kwh
        light_cost = (
            inputs.electricity_price_per_kwh * inputs.light_kwh_per_w * cp.sum(light) * days
        )
        co2_cost = inputs.co2_price_per_kg * inputs.co2_kg_per_ppm * cp.sum(co2) * days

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
