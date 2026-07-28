"""Receding-horizon (MPC) driver — pure control flow over injected plant/planner callables.

The driver knows nothing about the simulator or the LP: the study runner injects ``step_week``
(advance the plant one week) and ``plan_remaining`` / ``plan_open_loop`` (solve the planner).
This keeps the closed-loop logic unit-testable without physics.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from typing import Callable

from greenflux.analysis.economics import CropContract, contract_settlement

MODES = ("open_loop", "stochastic_mpc", "deterministic_mpc")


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


def _realized_margin(
    *,
    total_biomass: float,
    total_gas_kwh: float,
    weekly_setpoints,
    contract: CropContract,
    spot_price_per_kg: float,
    gas_price_per_kwh: float,
    electricity_price_per_kwh: float,
    light_kwh_per_w: float,
    co2_price_per_kg: float,
    co2_kg_per_ppm: float,
    week_days: float,
) -> tuple[float, float, float]:
    """Score a delivered season. Returns (margin, delivered, shortfall)."""

    delivered = min(total_biomass, contract.quantity_kg_m2)
    revenue, penalty = contract_settlement(contract, delivered_kg_m2=total_biomass)
    surplus = max(total_biomass - contract.quantity_kg_m2, 0.0)
    revenue = revenue + spot_price_per_kg * surplus
    gas_cost = gas_price_per_kwh * total_gas_kwh
    light_cost = electricity_price_per_kwh * light_kwh_per_w * sum(
        s.light_w_m2 * week_days for s in weekly_setpoints
    )
    co2_cost = co2_price_per_kg * co2_kg_per_ppm * sum(
        s.co2_ppm * week_days for s in weekly_setpoints
    )
    margin = revenue - penalty - gas_cost - light_cost - co2_cost
    shortfall = max(contract.quantity_kg_m2 - total_biomass, 0.0)
    return margin, delivered, shortfall


def run_closed_loop(
    *,
    mode: str,
    n_weeks: int,
    initial_state,
    plan_open_loop: Callable[[], tuple],
    plan_remaining: Callable[[int, float, float], WeekSetpoints],
    step_week: Callable[[object, WeekSetpoints, int], StepOutcome],
    contract: CropContract,
    spot_price_per_kg: float,
    gas_price_per_kwh: float,
    electricity_price_per_kwh: float,
    light_kwh_per_w: float,
    co2_price_per_kg: float,
    co2_kg_per_ppm: float,
    week_days: float,
) -> RecedingHorizonResult:
    """Run the season under one of the three modes and score the realized trajectory."""

    if mode not in MODES:
        raise ValueError(f"unknown mode '{mode}'; expected one of {MODES}")
    if n_weeks <= 0:
        raise ValueError("n_weeks must be positive")

    open_schedule = plan_open_loop() if mode == "open_loop" else None
    state = initial_state
    banked_biomass = 0.0
    banked_dd = 0.0
    total_gas = 0.0
    committed: list[WeekSetpoints] = []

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

    margin, delivered, shortfall = _realized_margin(
        total_biomass=banked_biomass,
        total_gas_kwh=total_gas,
        weekly_setpoints=tuple(committed),
        contract=contract,
        spot_price_per_kg=spot_price_per_kg,
        gas_price_per_kwh=gas_price_per_kwh,
        electricity_price_per_kwh=electricity_price_per_kwh,
        light_kwh_per_w=light_kwh_per_w,
        co2_price_per_kg=co2_price_per_kg,
        co2_kg_per_ppm=co2_kg_per_ppm,
        week_days=week_days,
    )
    return RecedingHorizonResult(
        mode=mode,
        realized_margin=margin,
        weekly_setpoints=tuple(committed),
        realized_biomass_kg_m2=banked_biomass,
        realized_gas_kwh_m2=total_gas,
        delivered_kg_m2=delivered,
        shortfall_kg_m2=shortfall,
        status="ok",
    )


@dataclass(frozen=True)
class MonteCarloResult:
    """Aggregated realized outcomes of the three modes over many realized paths."""

    n_paths: int
    per_mode_mean: dict
    per_mode_std: dict
    per_mode_worst: dict
    value_of_feedback_mean: float
    value_of_stochastic_in_loop_mean: float
    stochastic_win_rate: float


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
    """Run open_loop/stochastic_mpc/deterministic_mpc over each realized path; aggregate."""

    paths = list(realized_paths)
    if not paths:
        raise ValueError("realized_paths must be non-empty")

    margins = {"open_loop": [], "stochastic_mpc": [], "deterministic_mpc": []}
    for path in paths:
        step_week = make_step_week(path)
        economics = economics_for_path(path)
        for mode, stochastic in (
            ("open_loop", True),
            ("stochastic_mpc", True),
            ("deterministic_mpc", False),
        ):
            r = run_closed_loop(
                mode=mode,
                n_weeks=n_weeks,
                initial_state=initial_state,
                plan_open_loop=plan_open_loop,
                # the planner gets a FORECAST of this path: sharp near-term, decaying to
                # climatology. Non-anticipativity is preserved by the decay, not by ignorance.
                plan_remaining=make_plan_remaining(stochastic, path),
                step_week=step_week,
                **economics,
            )
            margins[mode].append(r.realized_margin)

    def _mean(xs):
        return sum(xs) / len(xs)

    per_mode_mean = {m: _mean(v) for m, v in margins.items()}
    per_mode_std = {m: (statistics.pstdev(v) if len(v) > 1 else 0.0) for m, v in margins.items()}
    per_mode_worst = {m: min(v) for m, v in margins.items()}
    vof = _mean([s - o for s, o in zip(margins["stochastic_mpc"], margins["open_loop"])])
    vos = _mean(
        [s - d for s, d in zip(margins["stochastic_mpc"], margins["deterministic_mpc"])]
    )
    wins = sum(
        1 for s, d in zip(margins["stochastic_mpc"], margins["deterministic_mpc"]) if s >= d
    )
    return MonteCarloResult(
        n_paths=len(paths),
        per_mode_mean=per_mode_mean,
        per_mode_std=per_mode_std,
        per_mode_worst=per_mode_worst,
        value_of_feedback_mean=vof,
        value_of_stochastic_in_loop_mean=vos,
        stochastic_win_rate=wins / len(paths),
    )
