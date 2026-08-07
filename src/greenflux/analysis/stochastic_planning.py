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

Optional causal affine decision rules (``affine_rule=True``): the committed levers become
``u_{r,s} = a_r + B_r @ (causal_mask * w_s)`` — an intercept vector ``a`` plus a linear response
to each scenario's per-regime disturbance vector ``w_s`` (see ``DISTURBANCE_CHANNELS``). The
causality mask zeroes the columns for regimes ``>= r``, so a decision committed in regime ``r``
never sees regime ``r``'s or later weather, and regime 0's lever is the plain constant ``a_0`` —
non-anticipative within a single solve. Declared limit: within one solve regime 0 cannot adapt;
cross-replan adaptivity comes from the conditioned ensemble wired in Plans 04-02/04-03. The
option defaults off, in which case the assembly is byte-identical to the two-stage baseline.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from greenflux.analysis._optional import require_cvxpy
from greenflux.analysis.economics import CropContract
from greenflux.analysis.planning_surrogate import MacroCoefficients
from greenflux.analysis.scenarios import PlanningScenario

#: How a delivery obligation is scored inside the LP.
#:
#: ``incremental`` — the repository's original scheme: deliver up to the contracted quantity at
#: each due date against harvest available by then, sell whatever is left at spot, penalize the
#: undelivered remainder.
#: ``cumulative_offtake`` — the off-take-agreement scheme: each contract states a *cumulative*
#: target, the whole crop is sold at the nominal price, and the asymmetric deviation cost of the
#: contract's tolerance band is charged at every delivery date on the cumulative position.
SETTLEMENTS = ("incremental", "cumulative_offtake")

#: What the planner optimises.
#:
#: ``profit`` — maximise revenue − resource cost − penalty. The grower is paid for everything it
#: grows, so whenever a lever's marginal produce is worth more than the lever costs the planner
#: uses it to saturation and the contract stops driving behaviour.
#: ``cost_and_penalty`` — minimise resource cost + expected penalty, with **no revenue term**.
#: The obligation is then the only reason to produce, so the plan grows what it owes and no more.
#: This is the objective used in the off-take-agreement literature this repository replicates;
#: revenue still appears in the *reported* economics, it is simply not optimised against.
OBJECTIVES = ("profit", "cost_and_penalty")

#: The disturbance channels an affine lever may react to, in order. Flattened regime-major so
#: component index == j * n_channels + channel.
DISTURBANCE_CHANNELS = ("temperature_c", "solar_mol_m2_day", "gas_price_log")
N_DISTURBANCE_CHANNELS = len(DISTURBANCE_CHANNELS)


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
    light_kwh_per_w: float
    co2_kg_per_ppm: float
    cdd_required_per_contract: dict[int, float]
    coefficients: MacroCoefficients
    scenarios: tuple[PlanningScenario, ...]
    contracts: tuple[CropContract, ...]
    initial_biomass_kg_m2: float = 0.0
    initial_degree_days: float = 0.0
    tie_break_weight: float = 1e-6
    optimize_contract_quantity: bool = False
    cvar_alpha: float = 0.2
    cvar_weight: float = 0.0
    settlement: str = "incremental"
    objective: str = "profit"
    #: Measured concave yield response. When set it replaces the linear
    #: ``biomass_kg_per_light_mol · DLI`` production model, which the plant refutes: the real
    #: response saturates by a factor of ten across the lamp range. Requires the
    #: ``cumulative_offtake`` settlement and the ``cost_and_penalty`` objective.
    yield_response: object | None = None
    #: Light already banked before this replan, and the day it happens on — the response curves
    #: are indexed by absolute day of the cycle, so a mid-season replan must say where it stands.
    initial_light_mol: float = 0.0
    replan_day: int = 0
    #: Affine decision rules: committed levers u_{r,s} = a_r + B_r @ (causal_mask * w_s).
    #: When True, scenario_disturbances is required and the first-stage levers become affine
    #: functions of the already-observed per-regime disturbances. Defaults off; with it off the
    #: assembly is byte-identical to the two-stage baseline.
    affine_rule: bool = False
    #: Per-scenario flattened disturbance vector w_s (one np.ndarray per scenario, same order as
    #: ``scenarios``), length n_regimes * n_channels in the pinned channel order. Ignored when
    #: ``affine_rule`` is False.
    scenario_disturbances: tuple[np.ndarray, ...] | None = None

    def n_regimes(self) -> int:
        return (self.n_days + self.regime_length_days - 1) // self.regime_length_days

    def __post_init__(self) -> None:
        if self.settlement not in SETTLEMENTS:
            raise ValueError(f"unknown settlement '{self.settlement}'; expected {SETTLEMENTS}")
        if self.objective not in OBJECTIVES:
            raise ValueError(f"unknown objective '{self.objective}'; expected {OBJECTIVES}")
        if self.objective == "cost_and_penalty" and self.settlement != "cumulative_offtake":
            raise ValueError(
                "cost_and_penalty only makes sense against a delivery obligation; "
                "use settlement='cumulative_offtake'"
            )
        if self.yield_response is not None:
            if self.settlement != "cumulative_offtake":
                raise ValueError(
                    "a measured yield response is scored on cumulative position; "
                    "use settlement='cumulative_offtake'"
                )
            if self.objective != "cost_and_penalty":
                raise ValueError(
                    "a measured yield response bounds production from above, which prices "
                    "revenue optimistically; use objective='cost_and_penalty'"
                )
        if self.settlement == "cumulative_offtake" and self.optimize_contract_quantity:
            raise ValueError(
                "cumulative_offtake settles a signed contract; the quantity is not a decision"
            )
        if self.affine_rule and self.scenario_disturbances is None:
            raise ValueError(
                "affine_rule=True requires scenario_disturbances: one flattened per-regime "
                "disturbance vector per scenario"
            )
        if self.affine_rule:
            n_expected = self.n_regimes() * N_DISTURBANCE_CHANNELS
            if len(self.scenario_disturbances) != len(self.scenarios):
                raise ValueError(
                    f"affine_rule=True: expected {len(self.scenarios)} scenario disturbance "
                    f"vectors, got {len(self.scenario_disturbances)}"
                )
            for index, w in enumerate(self.scenario_disturbances):
                w_array = np.asarray(w, dtype=float)
                if w_array.shape != (n_expected,):
                    raise ValueError(
                        f"affine_rule=True: scenario {index} disturbance vector has shape "
                        f"{w_array.shape}, expected ({n_expected},)"
                    )
                if not np.all(np.isfinite(w_array)):
                    raise ValueError(
                        f"affine_rule=True: scenario {index} disturbance vector is not finite"
                    )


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
    contract_quantity_kg_m2: tuple[float, ...] = ()


def _causal_mask(n_regimes: int, n_channels: int = N_DISTURBANCE_CHANNELS) -> np.ndarray:
    """Boolean (n_regimes, n_regimes*n_channels) mask: row r is 1 only for columns j*n_channels+c
    with j < r. Regime 0 is all zero -> its lever is the plain constant a_0 (non-anticipative).

    Physical meaning: a decision committed in regime ``r`` may depend only on disturbances of
    regimes **before** it — the "already observed" clause of the design ``u_t = a_t + Σ_j B_tj ŵ_j``.
    ``_causal_mask`` is a pure function of ``(n_regimes, n_channels)``.
    """

    mask = np.zeros((n_regimes, n_regimes * n_channels), dtype=bool)
    for r in range(n_regimes):
        for j in range(r):
            mask[r, j * n_channels : (j + 1) * n_channels] = True
    return mask


def _regime_map(n_days: int, regime_length_days: int) -> np.ndarray:
    """Binary (n_days × n_regimes) map expanding per-regime values to per-day values."""

    n_regimes = (n_days + regime_length_days - 1) // regime_length_days
    matrix = np.zeros((n_days, n_regimes), dtype=float)
    for day in range(n_days):
        matrix[day, day // regime_length_days] = 1.0
    return matrix


@dataclass(frozen=True)
class _Assembled:
    """Internal: a built LP plus handles needed to read the solution."""

    problem: object
    temperature: object
    light: object
    co2: object
    delivered: list
    shortfall: list
    committed: list
    #: On the affine branch these are the rule matrices ``(B_temperature, B_light, B_co2)``; on
    #: the two-stage path it is None and the ``temperature``/``light``/``co2`` handles are the
    #: lever variables. On the affine branch those same handles hold the ``a`` (intercept)
    #: vectors, so ``solve_stochastic_plan`` reads the reported plan unchanged.
    affine: tuple | None = None


def _assemble_affine(cp, scenarios, inputs: PlanningInputs, *, fixed_plan=None) -> "_Assembled":
    """The causal affine decision-rule assembly (``affine_rule=True``).

    Committed levers ``u_{r,s} = a_r + B_r @ (causal_mask * w_s)`` replace the two-stage
    first-stage variables: an intercept vector ``a`` (the reported plan) plus, per lever, a
    dense rule matrix ``B`` acting on each scenario's masked disturbance vector ``mw_s``. The
    causality mask zeroes the columns for regimes ``>= r``, so a decision committed in regime
    ``r`` reacts only to disturbances already observed before it, and regime 0's lever is the
    plain constant ``a_0`` — scenario-independent within a solve (non-anticipative). Gas price
    is a scenario-constant market price known at replan time; under the pinned channel order it
    is an "already observed" channel in ``w_s``, and the uniform causal mask applies the same
    ``j < r`` rule to it. The objective and tie-break ramp read the ``a`` vectors exactly as the
    two-stage path reads its levers, so the reported plan is the intercept vector; the B matrix
    and per-scenario lever values are internal, exposed via ``_Assembled.affine`` for tests.

    ``fixed_plan`` is a two-stage concept; under an affine rule it pins ``a`` to the plan's
    per-regime values and ``B`` to zero, evaluating the baseline (intercept) part of the policy
    so ``stochastic_value_metrics`` stays well-defined on the affine path's intercepts.
    """

    n_days = inputs.n_days
    n_regimes = inputs.n_regimes()
    regime_map = _regime_map(n_days, inputs.regime_length_days)
    c = inputs.coefficients
    n_channels = N_DISTURBANCE_CHANNELS

    # intercepts (the reported plan) and dense rule matrices, per lever
    a_temperature = cp.Variable(n_regimes, name="a_temperature_c")
    a_light = cp.Variable(n_regimes, name="a_light_w_m2")
    a_co2 = cp.Variable(n_regimes, name="a_co2_ppm")
    B_temperature = cp.Variable((n_regimes, n_regimes * n_channels), name="B_temperature_c")
    B_light = cp.Variable((n_regimes, n_regimes * n_channels), name="B_light_w_m2")
    B_co2 = cp.Variable((n_regimes, n_regimes * n_channels), name="B_co2_ppm")

    if fixed_plan is None:
        # The intercepts ARE the committed (reported) plan, so they must be feasible setpoints,
        # bounded exactly as the two-stage path bounds its lever variables. Without these bounds
        # the tie-break ramp on ``a`` is unbounded: when disturbances are nonzero only
        # ``u_s = a + B @ mw_s`` is bounded per scenario, so ``a`` could drift to -infinity while
        # ``B`` compensates, and the epsilon ``ramp @ a`` term would make the LP unbounded.
        constraints = [
            a_temperature >= inputs.min_temperature_c,
            a_temperature <= inputs.max_temperature_c,
            a_light >= 0.0,
            a_light <= inputs.max_light_w_m2,
            a_co2 >= 0.0,
            a_co2 <= inputs.max_co2_ppm,
        ]
    else:
        # pin the intercepts to the plan and the rule matrix to zero: with B == 0 the per-scenario
        # lever collapses to the plan's per-regime values — evaluating the baseline (intercept)
        # part of the policy. Without the B pin the evaluation would re-choose the rule knowing
        # the ensemble, which would make the EEV-style comparison dishonest.
        constraints = [
            a_temperature == np.asarray(fixed_plan[0], dtype=float),
            a_light == np.asarray(fixed_plan[1], dtype=float),
            a_co2 == np.asarray(fixed_plan[2], dtype=float),
            B_temperature == 0.0,
            B_light == 0.0,
            B_co2 == 0.0,
        ]

    causal_mask = _causal_mask(n_regimes, n_channels)
    scenario_levers = []
    for w_s in inputs.scenario_disturbances:
        # masked constant: row r of mw_s is w_s with the columns for regimes >= r zeroed, so the
        # per-regime lever reacts only to already-observed disturbances; regime 0 sees only zeros
        mw_s = causal_mask * np.asarray(w_s, dtype=float)
        u_temperature_s = a_temperature + cp.sum(cp.multiply(B_temperature, mw_s), axis=1)
        u_light_s = a_light + cp.sum(cp.multiply(B_light, mw_s), axis=1)
        u_co2_s = a_co2 + cp.sum(cp.multiply(B_co2, mw_s), axis=1)
        if fixed_plan is None:
            # the lever bounds are per-scenario under an affine rule
            constraints.append(u_temperature_s >= inputs.min_temperature_c)
            constraints.append(u_temperature_s <= inputs.max_temperature_c)
            constraints.append(u_light_s >= 0.0)
            constraints.append(u_light_s <= inputs.max_light_w_m2)
            constraints.append(u_co2_s >= 0.0)
            constraints.append(u_co2_s <= inputs.max_co2_ppm)
        scenario_levers.append((u_temperature_s, u_light_s, u_co2_s))

    # First-stage commitment per contract (identical to the two-stage path).
    committed_out = []
    for index, contract in enumerate(inputs.contracts):
        if not inputs.optimize_contract_quantity:
            committed_out.append(contract.quantity_kg_m2)
            continue
        q = cp.Variable(nonneg=True)
        if fixed_plan is not None and len(fixed_plan) > 3:
            constraints.append(q == float(fixed_plan[3][index]))
        else:
            constraints.append(q <= contract.quantity_kg_m2)
        committed_out.append(q)

    expected_terms = []
    scenario_margins = []
    delivered_out = []
    shortfall_out = []
    for s_index, scenario in enumerate(scenarios):
        # the committed lever for THIS scenario: the daily expansion of u_s (per-scenario because
        # u_s depends on the scenario's masked disturbance)
        u_temperature_s, u_light_s, u_co2_s = scenario_levers[s_index]
        temperature_daily = regime_map @ u_temperature_s
        light_daily = regime_map @ u_light_s
        co2_daily = regime_map @ u_co2_s

        # degree-day timing is per-scenario under an affine rule (temperature_daily varies by
        # scenario), so the delivery-timing constraints are enforced scenario by scenario
        cumulative_dd = inputs.initial_degree_days + cp.cumsum(
            temperature_daily - inputs.base_temperature_c
        )
        for due_day, cdd_req in inputs.cdd_required_per_contract.items():
            constraints.append(cumulative_dd[due_day - 1] >= cdd_req)

        outdoor = np.asarray(scenario.period_outdoor_temperature_c, dtype=float)
        solar_dli = np.asarray(scenario.period_solar_light_sum_mol_m2_day, dtype=float)

        dli_daily = solar_dli + inputs.light_w_to_mol_m2_day * light_daily
        biomass_rate = c.biomass_kg_per_light_mol * dli_daily + c.biomass_kg_per_co2_ppm * co2_daily
        potential_yield = inputs.initial_biomass_kg_m2 + cp.cumsum(biomass_rate)

        spot_price = (
            scenario.spot_price_per_kg
            if getattr(scenario, "spot_price_per_kg", None) is not None
            else inputs.spot_price_per_kg
        )

        if inputs.settlement == "cumulative_offtake":
            # The signed off-take agreement: the whole crop sells at the nominal price and the
            # asymmetric deviation cost is charged on the CUMULATIVE position at every date.
            # There is no harvest-timing decision — the position is what the plant has grown.
            # With a cost-and-penalty objective the crop is not a source of income to the
            # planner: the obligation is the only reason to grow anything. Dropping the term
            # (rather than pricing it) is what stops a profitable lever being saturated
            # regardless of the contract, which would make every planning mode identical.
            scenario_revenue = (
                0.0
                if inputs.objective == "cost_and_penalty"
                else inputs.contracts[0].price_per_kg * potential_yield[n_days - 1]
            )
            scenario_penalty = 0.0
            cumulative_light = inputs.initial_light_mol + cp.cumsum(dli_daily)
            for contract in inputs.contracts:
                if inputs.yield_response is None:
                    realized = potential_yield[contract.due_period - 1]
                else:
                    # Production follows the MEASURED concave response, not a linear coefficient.
                    # The affine pieces' minimum is the concave interpolant, so bounding the
                    # variable above by every piece reproduces it exactly while keeping the
                    # program linear. It is an upper bound rather than an equality because
                    # equality with a concave function is not convex; under a cost objective the
                    # shortfall side (which wants the bound tight) is therefore exact, and the
                    # surplus side is optimistic. See yield_response for the declared limits.
                    pieces = inputs.yield_response.anchored_segments(
                        day=inputs.replan_day + contract.due_period,
                        realized_yield_kg_m2=inputs.initial_biomass_kg_m2,
                        realized_light_mol=inputs.initial_light_mol,
                        replan_day=inputs.replan_day,
                    )
                    realized = cp.Variable()
                    for slope, intercept in pieces:
                        constraints.append(
                            realized
                            <= slope * cumulative_light[contract.due_period - 1] + intercept
                        )
                shortfall = cp.Variable(nonneg=True)
                surplus = cp.Variable(nonneg=True)
                constraints.append(shortfall >= contract.lower_band_kg_m2() - realized)
                constraints.append(surplus >= realized - contract.upper_band_kg_m2())
                scenario_penalty = (
                    scenario_penalty
                    + contract.shortfall_penalty_per_kg * shortfall
                    + contract.surplus_penalty_per_kg * surplus
                )
                delivered_out.append(realized)
                shortfall_out.append(shortfall)
        else:
            harvest = cp.Variable(n_days, nonneg=True)
            cumulative_harvest = cp.cumsum(harvest)
            constraints.append(cumulative_harvest <= potential_yield)

            scenario_revenue = 0.0
            scenario_penalty = 0.0
            cumulative_contract_delivery = 0.0
            for contract, committed in zip(inputs.contracts, committed_out):
                deliver = cp.Variable(nonneg=True)
                constraints.append(
                    deliver
                    <= cumulative_harvest[contract.due_period - 1] - cumulative_contract_delivery
                )
                constraints.append(deliver <= committed)
                cumulative_contract_delivery = cumulative_contract_delivery + deliver
                scenario_revenue = scenario_revenue + contract.price_per_kg * deliver

                shortfall = cp.Variable(nonneg=True)
                constraints.append(shortfall >= committed - deliver)
                scenario_penalty = (
                    scenario_penalty + contract.shortfall_penalty_per_kg * shortfall
                )

                delivered_out.append(deliver)
                shortfall_out.append(shortfall)

            surplus = cumulative_harvest[n_days - 1] - cumulative_contract_delivery
            scenario_revenue = scenario_revenue + spot_price * surplus

        # lamps offset heating: deficit = max(T - T_out - k*light, 0), still affine inside pos()
        deficit = cp.pos(
            temperature_daily
            - cp.Constant(outdoor)
            - c.heating_offset_c_per_light_w * light_daily
        )
        # the fitted coefficient is already FUEL kWh per degree-day (no second efficiency divide)
        gas_kwh = c.gas_kwh_per_degreeday_m2 * cp.sum(deficit)
        gas_cost = scenario.gas_price_per_kwh * gas_kwh
        light_cost = inputs.electricity_price_per_kwh * inputs.light_kwh_per_w * cp.sum(light_daily)
        co2_cost = inputs.co2_price_per_kg * inputs.co2_kg_per_ppm * cp.sum(co2_daily)

        scenario_margin = scenario_revenue - scenario_penalty - gas_cost - light_cost - co2_cost
        expected_terms.append(scenario.probability * scenario_margin)
        scenario_margins.append((scenario.probability, scenario_margin))

    objective_expr = cp.sum(cp.hstack(expected_terms))
    if inputs.cvar_weight > 0.0:
        # Rockafellar-Uryasev: CVaR_alpha(margin) = max_eta { eta - (1/alpha) E[(eta - margin)+] }
        # Blending it with the expectation keeps the problem an LP and makes the grower
        # risk-averse: a forward contract converts uncertain spot revenue into certain revenue,
        # which is exactly why forward contracts exist and what a risk-neutral objective misses.
        eta = cp.Variable()
        shortfalls = []
        for probability, margin in scenario_margins:
            u = cp.Variable(nonneg=True)
            constraints.append(u >= eta - margin)
            shortfalls.append(probability * u)
        cvar = eta - cp.sum(cp.hstack(shortfalls)) / inputs.cvar_alpha
        objective_expr = (1.0 - inputs.cvar_weight) * objective_expr + inputs.cvar_weight * cvar
    if inputs.tie_break_weight > 0.0 and n_regimes > 0:
        # The LP is degenerate in the TIMING of light/CO2: production accumulates linearly and the
        # contract is due at the end, so only the total matters — many schedules are exactly
        # optimal and each solver picks a different vertex. This epsilon term breaks those ties
        # deterministically, preferring to apply light/CO2 EARLIEST (banking biomass sooner reduces
        # exposure to bad late-season weather). Under an affine rule it reads the INTERCEPT
        # vectors (the reported plan), which is what the degenerate timing lives in; it is a
        # declared modelling choice, and is far too small to trade against real margin.
        ramp = np.arange(n_regimes, dtype=float) / max(n_regimes, 1)
        objective_expr = objective_expr - inputs.tie_break_weight * (ramp @ a_light + ramp @ a_co2)
    objective = cp.Maximize(objective_expr)
    problem = cp.Problem(objective, constraints)
    return _Assembled(
        problem,
        a_temperature,
        a_light,
        a_co2,
        delivered_out,
        shortfall_out,
        committed_out,
        affine=(B_temperature, B_light, B_co2),
    )


def _assemble(cp, scenarios, inputs: PlanningInputs, *, fixed_plan=None) -> "_Assembled":
    """Build the two-stage daily/regime LP over ``scenarios``.

    First-stage levers are always cvxpy variables; when ``fixed_plan`` is given they are pinned
    by equality constraints (so only the recourse is free) — used to evaluate a fixed plan's
    expected cost. This keeps one assembly path for every metric.

    When ``inputs.affine_rule`` is True the assembly is dispatched to ``_assemble_affine`` (the
    causal affine decision-rule branch); the two-stage path below is untouched and stays the
    byte-identical baseline.
    """

    if inputs.affine_rule and inputs.scenario_disturbances is not None:
        return _assemble_affine(cp, scenarios, inputs, fixed_plan=fixed_plan)

    n_days = inputs.n_days
    n_regimes = inputs.n_regimes()
    regime_map = _regime_map(n_days, inputs.regime_length_days)
    c = inputs.coefficients

    temperature = cp.Variable(n_regimes, name="temperature_c")
    light = cp.Variable(n_regimes, name="light_w_m2", nonneg=True)
    co2 = cp.Variable(n_regimes, name="co2_ppm", nonneg=True)

    if fixed_plan is None:
        constraints = [
            temperature >= inputs.min_temperature_c,
            temperature <= inputs.max_temperature_c,
            light <= inputs.max_light_w_m2,
            co2 <= inputs.max_co2_ppm,
        ]
    else:
        # pin the first stage to a given plan; only recourse remains free
        constraints = [
            temperature == np.asarray(fixed_plan[0], dtype=float),
            light == np.asarray(fixed_plan[1], dtype=float),
            co2 == np.asarray(fixed_plan[2], dtype=float),
        ]

    temperature_daily = regime_map @ temperature
    light_daily = regime_map @ light
    co2_daily = regime_map @ co2

    cumulative_dd = inputs.initial_degree_days + cp.cumsum(
        temperature_daily - inputs.base_temperature_c
    )
    for due_day, cdd_req in inputs.cdd_required_per_contract.items():
        constraints.append(cumulative_dd[due_day - 1] >= cdd_req)

    # First-stage commitment per contract. When optimized this is a newsvendor decision: the
    # configured quantity becomes the CAP the buyer will take and the grower chooses how much of
    # it to commit, before the weather is known (one variable shared by every scenario).
    committed_out = []
    for index, contract in enumerate(inputs.contracts):
        if not inputs.optimize_contract_quantity:
            committed_out.append(contract.quantity_kg_m2)
            continue
        q = cp.Variable(nonneg=True)
        if fixed_plan is not None and len(fixed_plan) > 3:
            # the commitment is FIRST STAGE: when evaluating a fixed plan it must be pinned too,
            # otherwise the evaluation would re-choose it knowing the ensemble (and VSS collapses)
            constraints.append(q == float(fixed_plan[3][index]))
        else:
            constraints.append(q <= contract.quantity_kg_m2)
        committed_out.append(q)

    expected_terms = []
    scenario_margins = []
    delivered_out = []
    shortfall_out = []
    for scenario in scenarios:
        outdoor = np.asarray(scenario.period_outdoor_temperature_c, dtype=float)
        solar_dli = np.asarray(scenario.period_solar_light_sum_mol_m2_day, dtype=float)

        dli_daily = solar_dli + inputs.light_w_to_mol_m2_day * light_daily
        biomass_rate = c.biomass_kg_per_light_mol * dli_daily + c.biomass_kg_per_co2_ppm * co2_daily
        potential_yield = inputs.initial_biomass_kg_m2 + cp.cumsum(biomass_rate)

        spot_price = (
            scenario.spot_price_per_kg
            if getattr(scenario, "spot_price_per_kg", None) is not None
            else inputs.spot_price_per_kg
        )

        if inputs.settlement == "cumulative_offtake":
            # The signed off-take agreement: the whole crop sells at the nominal price and the
            # asymmetric deviation cost is charged on the CUMULATIVE position at every date.
            # There is no harvest-timing decision — the position is what the plant has grown.
            # With a cost-and-penalty objective the crop is not a source of income to the
            # planner: the obligation is the only reason to grow anything. Dropping the term
            # (rather than pricing it) is what stops a profitable lever being saturated
            # regardless of the contract, which would make every planning mode identical.
            scenario_revenue = (
                0.0
                if inputs.objective == "cost_and_penalty"
                else inputs.contracts[0].price_per_kg * potential_yield[n_days - 1]
            )
            scenario_penalty = 0.0
            cumulative_light = inputs.initial_light_mol + cp.cumsum(dli_daily)
            for contract in inputs.contracts:
                if inputs.yield_response is None:
                    realized = potential_yield[contract.due_period - 1]
                else:
                    # Production follows the MEASURED concave response, not a linear coefficient.
                    # The affine pieces' minimum is the concave interpolant, so bounding the
                    # variable above by every piece reproduces it exactly while keeping the
                    # program linear. It is an upper bound rather than an equality because
                    # equality with a concave function is not convex; under a cost objective the
                    # shortfall side (which wants the bound tight) is therefore exact, and the
                    # surplus side is optimistic. See yield_response for the declared limits.
                    pieces = inputs.yield_response.anchored_segments(
                        day=inputs.replan_day + contract.due_period,
                        realized_yield_kg_m2=inputs.initial_biomass_kg_m2,
                        realized_light_mol=inputs.initial_light_mol,
                        replan_day=inputs.replan_day,
                    )
                    realized = cp.Variable()
                    for slope, intercept in pieces:
                        constraints.append(
                            realized <= slope * cumulative_light[contract.due_period - 1] + intercept
                        )
                shortfall = cp.Variable(nonneg=True)
                surplus = cp.Variable(nonneg=True)
                constraints.append(shortfall >= contract.lower_band_kg_m2() - realized)
                constraints.append(surplus >= realized - contract.upper_band_kg_m2())
                scenario_penalty = (
                    scenario_penalty
                    + contract.shortfall_penalty_per_kg * shortfall
                    + contract.surplus_penalty_per_kg * surplus
                )
                delivered_out.append(realized)
                shortfall_out.append(shortfall)
        else:
            harvest = cp.Variable(n_days, nonneg=True)
            cumulative_harvest = cp.cumsum(harvest)
            constraints.append(cumulative_harvest <= potential_yield)

            scenario_revenue = 0.0
            scenario_penalty = 0.0
            cumulative_contract_delivery = 0.0
            for contract, committed in zip(inputs.contracts, committed_out):
                deliver = cp.Variable(nonneg=True)
                constraints.append(
                    deliver
                    <= cumulative_harvest[contract.due_period - 1] - cumulative_contract_delivery
                )
                constraints.append(deliver <= committed)
                cumulative_contract_delivery = cumulative_contract_delivery + deliver
                scenario_revenue = scenario_revenue + contract.price_per_kg * deliver

                shortfall = cp.Variable(nonneg=True)
                constraints.append(shortfall >= committed - deliver)
                scenario_penalty = (
                    scenario_penalty + contract.shortfall_penalty_per_kg * shortfall
                )

                delivered_out.append(deliver)
                shortfall_out.append(shortfall)

            surplus = cumulative_harvest[n_days - 1] - cumulative_contract_delivery
            scenario_revenue = scenario_revenue + spot_price * surplus

        # lamps offset heating: deficit = max(T - T_out - k*light, 0), still affine inside pos()
        deficit = cp.pos(
            temperature_daily
            - cp.Constant(outdoor)
            - c.heating_offset_c_per_light_w * light_daily
        )
        # the fitted coefficient is already FUEL kWh per degree-day (no second efficiency divide)
        gas_kwh = c.gas_kwh_per_degreeday_m2 * cp.sum(deficit)
        gas_cost = scenario.gas_price_per_kwh * gas_kwh
        light_cost = inputs.electricity_price_per_kwh * inputs.light_kwh_per_w * cp.sum(light_daily)
        co2_cost = inputs.co2_price_per_kg * inputs.co2_kg_per_ppm * cp.sum(co2_daily)

        scenario_margin = scenario_revenue - scenario_penalty - gas_cost - light_cost - co2_cost
        expected_terms.append(scenario.probability * scenario_margin)
        scenario_margins.append((scenario.probability, scenario_margin))

    objective_expr = cp.sum(cp.hstack(expected_terms))
    if inputs.cvar_weight > 0.0:
        # Rockafellar-Uryasev: CVaR_alpha(margin) = max_eta { eta - (1/alpha) E[(eta - margin)+] }
        # Blending it with the expectation keeps the problem an LP and makes the grower
        # risk-averse: a forward contract converts uncertain spot revenue into certain revenue,
        # which is exactly why forward contracts exist and what a risk-neutral objective misses.
        eta = cp.Variable()
        shortfalls = []
        for probability, margin in scenario_margins:
            u = cp.Variable(nonneg=True)
            constraints.append(u >= eta - margin)
            shortfalls.append(probability * u)
        cvar = eta - cp.sum(cp.hstack(shortfalls)) / inputs.cvar_alpha
        objective_expr = (1.0 - inputs.cvar_weight) * objective_expr + inputs.cvar_weight * cvar
    if inputs.tie_break_weight > 0.0 and n_regimes > 0:
        # The LP is degenerate in the TIMING of light/CO2: production accumulates linearly and the
        # contract is due at the end, so only the total matters — many schedules are exactly
        # optimal and each solver picks a different vertex. This epsilon term breaks those ties
        # deterministically, preferring to apply light/CO2 EARLIEST (banking biomass sooner reduces
        # exposure to bad late-season weather). It is a declared modelling choice, and is far too
        # small to trade against real margin.
        ramp = np.arange(n_regimes, dtype=float) / max(n_regimes, 1)
        objective_expr = objective_expr - inputs.tie_break_weight * (ramp @ light + ramp @ co2)
    objective = cp.Maximize(objective_expr)
    problem = cp.Problem(objective, constraints)
    return _Assembled(
        problem, temperature, light, co2, delivered_out, shortfall_out, committed_out
    )


def _solve(problem, cp) -> None:
    """Solve with HiGHS (LP-native and deterministic); fall back to the default if unavailable."""

    if "HIGHS" in cp.installed_solvers():
        problem.solve(solver="HIGHS")
    else:
        problem.solve()


def solve_stochastic_plan(inputs: PlanningInputs) -> PlanningResult:
    """Assemble and solve the two-stage daily/regime LP; return the committed plan."""

    cp = require_cvxpy()
    built = _assemble(cp, inputs.scenarios, inputs)
    _solve(built.problem, cp)

    def _scalars(variables):
        return tuple(float(v.value) if v.value is not None else 0.0 for v in variables)

    def _vector(variable):
        return tuple(float(x) for x in variable.value) if variable.value is not None else tuple()

    return PlanningResult(
        status=built.problem.status,
        expected_margin=float(built.problem.value)
        if built.problem.value is not None
        else float("nan"),
        temperature_c=_vector(built.temperature),
        light_w_m2=_vector(built.light),
        co2_ppm=_vector(built.co2),
        per_scenario_delivered_kg_m2=_scalars(built.delivered),
        per_scenario_shortfall_kg_m2=_scalars(built.shortfall),
        contract_quantity_kg_m2=tuple(
            float(q.value) if hasattr(q, "value") else float(q) for q in built.committed
        ),
    )


@dataclass(frozen=True)
class StochasticValueMetrics:
    """Value-of-stochastic-solution diagnostics (all in currency/m², margins).

    RP  — recourse-problem value: expected margin of the stochastic plan.
    EEV — expected result of the expected-value (mean-forecast) plan.
    WS  — wait-and-see: mean of per-scenario perfect-information optima.
    VSS = RP - EEV (gain from planning stochastically vs. the mean forecast; >= 0).
    EVPI = WS - RP (value of perfect information; >= 0).
    """

    rp: float
    eev: float
    ws: float
    vss: float
    evpi: float


def _mean_scenario(scenarios) -> PlanningScenario:
    """Collapse the ensemble to one mean scenario (per-day mean weather, mean gas price)."""

    temps = np.mean([s.period_outdoor_temperature_c for s in scenarios], axis=0)
    solar = np.mean([s.period_solar_light_sum_mol_m2_day for s in scenarios], axis=0)
    gas = float(np.mean([s.gas_price_per_kwh for s in scenarios]))
    return PlanningScenario(
        period_outdoor_temperature_c=tuple(float(x) for x in temps),
        period_solar_light_sum_mol_m2_day=tuple(float(x) for x in solar),
        gas_price_per_kwh=gas,
        probability=1.0,
    )


def solve_mean_value_plan(inputs: PlanningInputs) -> tuple:
    """Solve the deterministic problem on the mean scenario.

    Returns the full first stage ``(T, light, CO2, committed_quantity)`` — the commitment is part
    of the here-and-now decision, so it must travel with the plan for the EEV evaluation to be
    honest (otherwise it would be re-chosen with knowledge of the ensemble and VSS would collapse
    to zero).
    """

    if inputs.affine_rule:
        raise ValueError(
            "solve_mean_value_plan is undefined under affine_rule=True: the mean scenario "
            "collapses the ensemble and an affine rule over a single scenario is undefined — "
            "scenario_disturbances is ensemble-shaped and a wrong-number silent read is worse "
            "than a loud refusal"
        )
    cp = require_cvxpy()
    built = _assemble(cp, (_mean_scenario(inputs.scenarios),), inputs)
    _solve(built.problem, cp)
    return (
        tuple(float(x) for x in built.temperature.value),
        tuple(float(x) for x in built.light.value),
        tuple(float(x) for x in built.co2.value),
        tuple(float(q.value) if hasattr(q, "value") else float(q) for q in built.committed),
    )


def evaluate_fixed_plan(inputs: PlanningInputs, plan: tuple) -> float:
    """Expected margin over the full ensemble with the first stage pinned to ``plan``."""

    cp = require_cvxpy()
    built = _assemble(cp, inputs.scenarios, inputs, fixed_plan=plan)
    _solve(built.problem, cp)
    return float(built.problem.value)


def wait_and_see_value(inputs: PlanningInputs) -> float:
    """Mean of per-scenario perfect-information optima (each solved with probability 1)."""

    if inputs.affine_rule:
        raise ValueError(
            "wait_and_see_value is undefined under affine_rule=True: each perfect-information "
            "solve is a single scenario and an affine rule over a collapsed scenario set is "
            "undefined — scenario_disturbances is ensemble-shaped and a wrong-number silent "
            "read is worse than a loud refusal"
        )
    cp = require_cvxpy()
    total = 0.0
    for scenario in inputs.scenarios:
        built = _assemble(cp, (replace(scenario, probability=1.0),), inputs)
        _solve(built.problem, cp)
        total += scenario.probability * float(built.problem.value)
    return total


def stochastic_value_metrics(inputs: PlanningInputs) -> StochasticValueMetrics:
    """Compute RP, EEV, WS and the derived VSS / EVPI for the planning instance."""

    if inputs.affine_rule:
        raise ValueError(
            "stochastic_value_metrics is undefined under affine_rule=True: EEV and WS solve "
            "mean/single scenarios, where an affine rule is undefined (see "
            "solve_mean_value_plan and wait_and_see_value)"
        )
    rp = solve_stochastic_plan(inputs).expected_margin
    eev = evaluate_fixed_plan(inputs, solve_mean_value_plan(inputs))
    ws = wait_and_see_value(inputs)
    return StochasticValueMetrics(rp=rp, eev=eev, ws=ws, vss=rp - eev, evpi=ws - rp)
