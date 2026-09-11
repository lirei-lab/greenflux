"""Receding-horizon (MPC) driver — pure control flow over injected plant/planner callables.

The driver knows nothing about the simulator or the LP: the study runner injects ``step_week``
(advance the plant one week) and ``plan_remaining`` / ``plan_open_loop`` (solve the planner).
This keeps the closed-loop logic unit-testable without physics.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from typing import Callable

from greenflux.analysis.economics import (
    CropContract,
    DeliveryOutcome,
    contract_settlement,
    contract_surplus_kg_m2,
    offtake_settlement,
)

MODES = ("open_loop", "stochastic_mpc", "deterministic_mpc", "adaptive_mpc")

#: Mirrors ``stochastic_planning.SETTLEMENTS`` — the planner and the scorer must agree, or the
#: closed loop optimises one contract and is graded on another.
SETTLEMENTS = ("incremental", "cumulative_offtake")


def raising_plan_remaining(
    mode: str = "open_loop",
) -> Callable[[int, float, float], "WeekSetpoints"]:
    """A ``plan_remaining`` stand-in for modes that must never invoke a planner.

    ``open_loop`` runs from ``plan_open_loop``'s fixed schedule, so ``run_closed_loop`` never
    calls its ``plan_remaining``. Handing it a fully functional ``stochastic_mpc`` planner
    instead — as every call site used to — is correct only for as long as that dispatch holds:
    a future change would silently produce an ``open_loop`` result that is really
    ``stochastic_mpc``, and ``value_of_feedback`` would collapse to ~0 with nothing raised.
    """

    def plan_remaining(week: int, initial_biomass: float, initial_degree_days: float):
        raise AssertionError(
            f"plan_remaining was invoked for mode '{mode}', which must run from the open-loop "
            f"schedule; run_closed_loop's dispatch has changed (week={week})"
        )

    return plan_remaining


@dataclass(frozen=True)
class WeekSetpoints:
    """One week's committed management targets."""

    temperature_c: float
    light_w_m2: float
    co2_ppm: float


@dataclass(frozen=True)
class StepOutcome:
    """What the plant did over one executed week."""

    new_state: object
    biomass_gain_kg_m2: float
    gas_kwh_m2: float
    degree_days: float


@dataclass(frozen=True)
class SeasonEconomics:
    """The realized season's money, decomposed the way the off-take literature reports it."""

    revenue: float
    penalty: float
    gas_cost: float
    light_cost: float
    co2_cost: float

    def margin(self) -> float:
        return self.revenue - self.penalty - self.gas_cost - self.light_cost - self.co2_cost

    def resource_cost(self) -> float:
        """Electricity + CO2 — what the planner's first objective term actually buys."""

        return self.gas_cost + self.light_cost + self.co2_cost


@dataclass(frozen=True)
class RecedingHorizonResult:
    """Closed-/open-loop realized outcome, scored on the plant trajectory."""

    mode: str
    realized_margin: float
    weekly_setpoints: tuple[WeekSetpoints, ...]
    realized_biomass_kg_m2: float
    realized_gas_kwh_m2: float
    delivered_kg_m2: float
    shortfall_kg_m2: float
    status: str
    economics: SeasonEconomics | None = None
    per_delivery: tuple[DeliveryOutcome, ...] = ()
    cumulative_biomass_by_week: tuple[float, ...] = ()

    def delivery_shortfall_count(self) -> int:
        """Scheduled dates whose cumulative position fell below the tolerance band."""

        return sum(1 for d in self.per_delivery if d.shortfall_kg_m2 > 0.0)

    def mean_absolute_delivery_deviation_kg_m2(self) -> float:
        if not self.per_delivery:
            return 0.0
        return sum(abs(d.deviation_kg_m2()) for d in self.per_delivery) / len(self.per_delivery)


def _input_costs(
    *,
    total_gas_kwh: float,
    weekly_setpoints,
    gas_price_per_kwh: float,
    electricity_price_per_kwh: float,
    light_kwh_per_w: float,
    co2_price_per_kg: float,
    co2_kg_per_ppm: float,
    week_days: float,
) -> tuple[float, float, float]:
    """(gas, electricity, CO2) cost of the committed season — shared by both settlements."""

    gas_cost = gas_price_per_kwh * total_gas_kwh
    light_cost = (
        electricity_price_per_kwh
        * light_kwh_per_w
        * sum(s.light_w_m2 * week_days for s in weekly_setpoints)
    )
    co2_cost = (
        co2_price_per_kg
        * co2_kg_per_ppm
        * sum(s.co2_ppm * week_days for s in weekly_setpoints)
    )
    return gas_cost, light_cost, co2_cost


def _cumulative_yield_lookup(cumulative_by_week, *, week_days: float):
    """Map a delivery day onto the cumulative position measured at a week boundary.

    Delivery dates must fall on those boundaries: reading a mid-week date off a weekly ledger
    would silently score the contract against a position the plant had not reached yet.
    """

    def cumulative_yield_at(due_period: int) -> float:
        if due_period <= 0 or due_period % week_days != 0:
            raise ValueError(
                f"delivery day {due_period} is not on a {week_days:g}-day regime boundary"
            )
        index = int(due_period // week_days) - 1
        if index >= len(cumulative_by_week):
            raise ValueError(
                f"delivery day {due_period} falls beyond the {len(cumulative_by_week)} "
                "weeks executed"
            )
        return cumulative_by_week[index]

    return cumulative_yield_at


def run_closed_loop(
    *,
    mode: str,
    n_weeks: int,
    initial_state,
    plan_open_loop: Callable[[], tuple],
    plan_remaining: Callable[[int, float, float], WeekSetpoints],
    step_week: Callable[[object, WeekSetpoints, int], StepOutcome],
    contracts: tuple[CropContract, ...],
    spot_price_per_kg: float,
    gas_price_per_kwh: float,
    electricity_price_per_kwh: float,
    light_kwh_per_w: float,
    co2_price_per_kg: float,
    co2_kg_per_ppm: float,
    week_days: float,
    settlement: str = "incremental",
) -> RecedingHorizonResult:
    """Run the season under one of :data:`MODES` and score the realized trajectory.

    ``settlement`` must match the one the planner optimised (see
    ``stochastic_planning.SETTLEMENTS``). ``incremental`` scores the season total against a
    single contract; ``cumulative_offtake`` scores the cumulative position at every scheduled
    delivery date against the asymmetric tolerance band.

    ``spot_price_per_kg`` applies to ``incremental`` only. Under ``cumulative_offtake`` the whole
    crop is sold at the contract's nominal price and surplus is discounted through
    ``surplus_penalty_per_kg``, so there is no separate spot channel and this argument is
    deliberately unused — see :func:`offtake_settlement`.
    """

    if mode not in MODES:
        raise ValueError(f"unknown mode '{mode}'; expected one of {MODES}")
    if n_weeks <= 0:
        raise ValueError("n_weeks must be positive")
    if settlement not in SETTLEMENTS:
        raise ValueError(f"unknown settlement '{settlement}'; expected one of {SETTLEMENTS}")
    if not contracts:
        raise ValueError("at least one contract is required")
    if settlement == "incremental" and len(contracts) != 1:
        raise ValueError(
            "incremental settlement scores the season total against exactly one contract; "
            "use settlement='cumulative_offtake' for a delivery schedule"
        )

    open_schedule = plan_open_loop() if mode == "open_loop" else None
    state = initial_state
    banked_biomass = 0.0
    banked_dd = 0.0
    total_gas = 0.0
    committed: list[WeekSetpoints] = []
    cumulative_by_week: list[float] = []

    for week in range(n_weeks):
        if mode == "open_loop":
            setpoints = open_schedule[week]
        else:
            setpoints = plan_remaining(week, banked_biomass, banked_dd)
        committed.append(setpoints)
        outcome = step_week(state, setpoints, week)
        state = outcome.new_state
        banked_biomass += outcome.biomass_gain_kg_m2
        banked_dd += outcome.degree_days
        total_gas += outcome.gas_kwh_m2
        cumulative_by_week.append(banked_biomass)

    gas_cost, light_cost, co2_cost = _input_costs(
        total_gas_kwh=total_gas,
        weekly_setpoints=tuple(committed),
        gas_price_per_kwh=gas_price_per_kwh,
        electricity_price_per_kwh=electricity_price_per_kwh,
        light_kwh_per_w=light_kwh_per_w,
        co2_price_per_kg=co2_price_per_kg,
        co2_kg_per_ppm=co2_kg_per_ppm,
        week_days=week_days,
    )

    if settlement == "cumulative_offtake":
        settled = offtake_settlement(
            contracts,
            cumulative_yield_at=_cumulative_yield_lookup(
                tuple(cumulative_by_week), week_days=week_days
            ),
            final_yield_kg_m2=banked_biomass,
        )
        revenue = settled.revenue
        penalty = settled.penalty
        per_delivery = settled.per_delivery
        delivered = banked_biomass
        shortfall = settled.total_shortfall_kg_m2()
    else:
        contract = contracts[0]
        revenue, penalty = contract_settlement(contract, delivered_kg_m2=banked_biomass)
        revenue += spot_price_per_kg * contract_surplus_kg_m2(
            contract, delivered_kg_m2=banked_biomass
        )
        per_delivery = ()
        delivered = min(banked_biomass, contract.quantity_kg_m2)
        shortfall = max(contract.quantity_kg_m2 - banked_biomass, 0.0)

    economics = SeasonEconomics(
        revenue=revenue,
        penalty=penalty,
        gas_cost=gas_cost,
        light_cost=light_cost,
        co2_cost=co2_cost,
    )
    return RecedingHorizonResult(
        mode=mode,
        realized_margin=economics.margin(),
        weekly_setpoints=tuple(committed),
        realized_biomass_kg_m2=banked_biomass,
        realized_gas_kwh_m2=total_gas,
        delivered_kg_m2=delivered,
        shortfall_kg_m2=shortfall,
        status="ok",
        economics=economics,
        per_delivery=per_delivery,
        cumulative_biomass_by_week=tuple(cumulative_by_week),
    )


@dataclass(frozen=True)
class MonteCarloResult:
    """Aggregated realized outcomes of :data:`MODES` over many realized paths.

    ``per_mode_reliability`` carries the *constraint-satisfaction* view of the same runs — how
    often a delivery date is missed, rather than how much money the average season made. On this
    repository's evidence that view survives plant changes that move the margin freely, so it is
    reported alongside the margin rather than derived from it.

    ``per_mode_configuration`` records HOW each mode's planner was configured (conditioned
    ensemble? affine rule actually active?). Without it a reader of the aggregate cannot tell
    whether the adaptive arm was conditioned or was a duplicate of ``stochastic_mpc``.

    ``adaptive_mpc`` (the affine-rule mode) is aggregated alongside the other modes
    (per_mode_mean/std/worst, economics, reliability) but is NOT yet differenced here — the
    value-of-multistage paired difference is Phase 5's measurement.
    """

    n_paths: int
    per_mode_mean: dict
    per_mode_std: dict
    per_mode_worst: dict
    value_of_feedback_mean: float
    value_of_stochastic_in_loop_mean: float
    stochastic_win_rate: float
    per_mode_economics: dict | None = None
    per_mode_reliability: dict | None = None
    value_of_feedback_se: float = 0.0
    value_of_stochastic_in_loop_se: float = 0.0
    per_mode_configuration: dict | None = None
    # per-path realized margins, in path order: the pairing a per-mode mean averages away, and
    # the input a surrogate-vs-plant ordering check needs
    per_mode_margins: dict | None = None


def _paired_standard_error(differences) -> float:
    """SE of a PAIRED difference: modes share the weather path, so the pairing kills its variance.

    Reporting the per-mode spread instead would badly overstate the uncertainty on the
    comparison — that spread is dominated by which weather path was drawn, which both modes saw.
    """

    if len(differences) < 2:
        return 0.0
    return statistics.pstdev(differences) / math.sqrt(len(differences))


def summarize_mode_economics(results) -> dict:
    """Mean revenue / penalty / gas / electricity / CO2 across a mode's realized seasons."""

    scored = [r.economics for r in results if r.economics is not None]
    if not scored:
        return {}
    n = len(scored)
    return {
        "revenue": sum(e.revenue for e in scored) / n,
        "penalty": sum(e.penalty for e in scored) / n,
        "gas_cost": sum(e.gas_cost for e in scored) / n,
        "electricity_cost": sum(e.light_cost for e in scored) / n,
        "co2_cost": sum(e.co2_cost for e in scored) / n,
        "resource_cost": sum(e.resource_cost() for e in scored) / n,
    }


def summarize_mode_reliability(results) -> dict:
    """Constraint-satisfaction metrics for a mode: how often, and by how much, dates are missed.

    ``delivery_shortfall_probability`` is over delivery *events* (path x scheduled date);
    ``season_shortfall_probability`` is over seasons (any missed date at all). The two differ
    sharply when misses cluster inside a few bad seasons, which is exactly what a grower who
    signed a delivery schedule cares about.
    """

    with_schedule = [r for r in results if r.per_delivery]
    if not with_schedule:
        return {}
    events = [d for r in with_schedule for d in r.per_delivery]
    n_seasons = len(with_schedule)
    return {
        "n_delivery_events": len(events),
        "delivery_shortfall_probability": sum(1 for d in events if d.shortfall_kg_m2 > 0.0)
        / len(events),
        "season_shortfall_probability": sum(
            1 for r in with_schedule if r.delivery_shortfall_count() > 0
        )
        / n_seasons,
        "mean_absolute_delivery_deviation_kg_m2": sum(
            abs(d.deviation_kg_m2()) for d in events
        )
        / len(events),
        "mean_shortfall_kg_m2": sum(d.shortfall_kg_m2 for d in events) / len(events),
        "worst_season_shortfall_kg_m2": max(
            sum(d.shortfall_kg_m2 for d in r.per_delivery) for r in with_schedule
        ),
    }


def _configuration_mapping(configuration) -> dict:
    """``static_mapping()`` plus the first path's per-replan diagnostics, when it has any.

    Duck-typed: ``replans`` is optional, and its elements need only expose ``to_mapping()``.
    ``analysis`` therefore still knows nothing about ``studies.planning_common``.
    """

    mapping = configuration.static_mapping()
    replans = getattr(configuration, "replans", None)
    if replans:
        mapping["replans_first_path"] = [d.to_mapping() for d in replans]
    return mapping


def monte_carlo_modes(
    *,
    realized_paths,
    make_step_week,
    make_plan_remaining,
    plan_open_loop,
    economics_for_path,
    n_weeks: int,
    initial_state,
) -> MonteCarloResult:
    """Run every mode in :data:`MODES` over each realized path; aggregate.

    ``make_plan_remaining(mode, path)`` must return ``(plan_remaining, configuration)``.
    ``configuration`` is either ``None`` or an object exposing ``signature()`` (the build-time
    facts, compared across paths) and ``static_mapping()`` (the reportable view), optionally with
    a ``replans`` log — duck-typed so that ``analysis`` keeps no dependency on ``studies``.
    """

    paths = list(realized_paths)
    if not paths:
        raise ValueError("realized_paths must be non-empty")

    runs = {mode: [] for mode in MODES}
    configurations: dict = {}
    for path in paths:
        step_week = make_step_week(path)
        economics = economics_for_path(path)
        for mode in MODES:
            if mode == "open_loop":
                # open_loop runs from the fixed schedule; a real planner here would silently
                # cover for a dispatch regression (see raising_plan_remaining)
                plan_remaining, configuration = raising_plan_remaining(mode), None
            else:
                plan_remaining, configuration = make_plan_remaining(mode, path)
            if configuration is not None:
                previous = configurations.get(mode)
                if previous is not None and previous[0] != configuration.signature():
                    raise ValueError(
                        f"mode '{mode}' was configured differently across realized paths "
                        f"({previous[0]} vs {configuration.signature()}); the paired comparison "
                        "would confound configuration with weather"
                    )
            r = run_closed_loop(
                mode=mode,
                n_weeks=n_weeks,
                initial_state=initial_state,
                plan_open_loop=plan_open_loop,
                # the planner gets a FORECAST of this path: sharp near-term, decaying to
                # climatology. Non-anticipativity is preserved by the decay, not by ignorance.
                plan_remaining=plan_remaining,
                step_week=step_week,
                **economics,
            )
            # recorded AFTER the season, because the per-replan diagnostics are appended by the
            # planner as it runs. Only the first path's are kept: they are path-specific, and
            # this is the arm most studies actually report (`n_physics_paths` is 0 in half the
            # shipped configs), so without them the day-0 spread collapse is invisible here
            # while the physics sweep and the parity gate both surface it.
            if configuration is not None and mode not in configurations:
                configurations[mode] = (
                    configuration.signature(),
                    _configuration_mapping(configuration),
                )
            runs[mode].append(r)

    margins = {m: [r.realized_margin for r in v] for m, v in runs.items()}

    def _mean(xs):
        return sum(xs) / len(xs)

    per_mode_mean = {m: _mean(v) for m, v in margins.items()}
    per_mode_std = {m: (statistics.pstdev(v) if len(v) > 1 else 0.0) for m, v in margins.items()}
    per_mode_worst = {m: min(v) for m, v in margins.items()}
    feedback = [s - o for s, o in zip(margins["stochastic_mpc"], margins["open_loop"])]
    stochastic = [s - d for s, d in zip(margins["stochastic_mpc"], margins["deterministic_mpc"])]
    wins = sum(1 for x in stochastic if x >= 0.0)
    return MonteCarloResult(
        n_paths=len(paths),
        per_mode_mean=per_mode_mean,
        per_mode_std=per_mode_std,
        per_mode_worst=per_mode_worst,
        value_of_feedback_mean=_mean(feedback),
        value_of_stochastic_in_loop_mean=_mean(stochastic),
        value_of_feedback_se=_paired_standard_error(feedback),
        value_of_stochastic_in_loop_se=_paired_standard_error(stochastic),
        stochastic_win_rate=wins / len(paths),
        per_mode_economics={m: summarize_mode_economics(v) for m, v in runs.items()},
        per_mode_reliability={m: summarize_mode_reliability(v) for m, v in runs.items()},
        per_mode_configuration=(
            {mode: mapping for mode, (_sig, mapping) in configurations.items()}
            if configurations
            else None
        ),
        per_mode_margins={mode: list(values) for mode, values in margins.items()},
    )
