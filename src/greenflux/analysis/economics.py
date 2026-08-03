"""Economics for greenhouse planning: energy tariff, crop contracts, margins.

No cvxpy, no simulator dependency. Monetizes a ForwardConsumptionLedger and settles
fixed delivery contracts. Prices are illustrative constants, not a real tariff feed.
"""

from __future__ import annotations

from dataclasses import dataclass

from greenflux.simulators.forward import ForwardConsumptionLedger


@dataclass(frozen=True)
class EnergyTariff:
    """Flat prices for the priced consumption/production streams (currency per unit)."""

    gas_price_per_kwh: float
    electricity_price_per_kwh: float
    co2_price_per_kg: float
    produce_price_per_kg: float

    def energy_cost_from_ledger(self, ledger: ForwardConsumptionLedger) -> float:
        """Total priced energy/CO2 cost of a forward run (currency per m²)."""

        return (
            self.gas_price_per_kwh * ledger.fuel_gas_kwh_m2
            + self.electricity_price_per_kwh * ledger.fan_electricity_kwh_m2
            + self.co2_price_per_kg * ledger.co2_dosed_kg_m2
        )


@dataclass(frozen=True)
class CropContract:
    """A fixed delivery obligation: quantity due by a period, priced, penalized on shortfall.

    ``tolerance_fraction`` (α) and ``surplus_penalty_per_kg`` model the off-take dead band used in
    the wholesale agreements literature: deliveries inside ``[(1-α)Q, (1+α)Q]`` are unpenalized,
    a deficit below the lower bound is covered by the buyer at ``shortfall_penalty_per_kg`` and an
    excess above the upper bound is taken at a discount of ``surplus_penalty_per_kg`` off the
    nominal price. Both default to 0, which recovers the plain "penalize the deficit" contract.
    """

    quantity_kg_m2: float
    due_period: int
    price_per_kg: float
    shortfall_penalty_per_kg: float
    surplus_penalty_per_kg: float = 0.0
    tolerance_fraction: float = 0.0

    def __post_init__(self) -> None:
        if not (0.0 <= self.tolerance_fraction < 1.0):
            raise ValueError("tolerance_fraction must be in [0, 1)")
        if self.surplus_penalty_per_kg < 0.0:
            raise ValueError("surplus_penalty_per_kg must be non-negative")

    def lower_band_kg_m2(self) -> float:
        """Smallest delivery that incurs no shortfall penalty."""

        return (1.0 - self.tolerance_fraction) * self.quantity_kg_m2

    def upper_band_kg_m2(self) -> float:
        """Largest delivery still taken at the nominal price."""

        return (1.0 + self.tolerance_fraction) * self.quantity_kg_m2


def margin_from_ledger(
    ledger: ForwardConsumptionLedger, *, production_kg_m2: float, tariff: EnergyTariff
) -> float:
    """Realized margin = produce revenue − energy cost (currency per m²)."""

    revenue = tariff.produce_price_per_kg * production_kg_m2
    return revenue - tariff.energy_cost_from_ledger(ledger)


def contract_settlement(
    contract: CropContract, *, delivered_kg_m2: float
) -> tuple[float, float]:
    """Return (revenue, penalty) for a delivery against a contract.

    Revenue prices delivered quantity up to the tolerance band's upper bound (anything above it
    is surplus, settled separately at spot — see :func:`contract_surplus_kg_m2`). The penalty is
    the asymmetric piecewise-linear deviation cost: ``λ_inf`` per kg below the lower bound plus
    ``λ_sup`` per kg above the upper bound. With the default zero band this is exactly the old
    "price up to Q, penalize the deficit" settlement.
    """

    priced = min(delivered_kg_m2, contract.upper_band_kg_m2())
    revenue = contract.price_per_kg * priced
    shortfall = max(contract.lower_band_kg_m2() - delivered_kg_m2, 0.0)
    surplus = contract_surplus_kg_m2(contract, delivered_kg_m2=delivered_kg_m2)
    penalty = (
        contract.shortfall_penalty_per_kg * shortfall
        + contract.surplus_penalty_per_kg * surplus
    )
    return revenue, penalty


def contract_surplus_kg_m2(contract: CropContract, *, delivered_kg_m2: float) -> float:
    """Quantity delivered beyond the tolerance band — the part settled at spot, not at λ0."""

    return max(delivered_kg_m2 - contract.upper_band_kg_m2(), 0.0)


def contract_shortfall_kg_m2(contract: CropContract, *, delivered_kg_m2: float) -> float:
    """Quantity short of the tolerance band — the penalized deficit, not the raw gap to Q."""

    return max(contract.lower_band_kg_m2() - delivered_kg_m2, 0.0)


# --- off-take agreements: a schedule of deliveries settled on the CUMULATIVE position ---


@dataclass(frozen=True)
class DeliveryOutcome:
    """One scheduled delivery date, scored on cumulative yield against the cumulative target."""

    due_period: int
    cumulative_target_kg_m2: float
    cumulative_yield_kg_m2: float
    shortfall_kg_m2: float
    surplus_kg_m2: float
    penalty: float

    def deviation_kg_m2(self) -> float:
        """Signed distance of the cumulative position from the cumulative target."""

        return self.cumulative_yield_kg_m2 - self.cumulative_target_kg_m2


@dataclass(frozen=True)
class OfftakeSettlement:
    """Revenue and asymmetric deviation penalty for a whole off-take schedule."""

    revenue: float
    penalty: float
    per_delivery: tuple[DeliveryOutcome, ...]

    def total_shortfall_kg_m2(self) -> float:
        return sum(d.shortfall_kg_m2 for d in self.per_delivery)

    def mean_absolute_deviation_kg_m2(self) -> float:
        """Mean |cumulative yield − cumulative target| across delivery dates."""

        if not self.per_delivery:
            return 0.0
        return sum(abs(d.deviation_kg_m2()) for d in self.per_delivery) / len(self.per_delivery)


def offtake_schedule(
    *,
    due_periods,
    quantity_kg_m2: float,
    price_per_kg: float,
    shortfall_penalty_per_kg: float,
    surplus_penalty_per_kg: float = 0.0,
    tolerance_fraction: float = 0.0,
) -> tuple[CropContract, ...]:
    """Build a delivery schedule whose ``quantity_kg_m2`` is the **cumulative** target.

    ``quantity_kg_m2`` is the per-date obligation ``M_d / A``; the returned contracts carry the
    running total ``Y_d^target``. Storing the cumulative target (rather than the increment) is
    what lets a shrinking-horizon planner drop past dates without losing the obligation they
    carried: the remaining contracts still state the full position the grower must reach.
    """

    running = 0.0
    out = []
    for due in sorted(due_periods):
        running += quantity_kg_m2
        out.append(
            CropContract(
                quantity_kg_m2=running,
                due_period=int(due),
                price_per_kg=price_per_kg,
                shortfall_penalty_per_kg=shortfall_penalty_per_kg,
                surplus_penalty_per_kg=surplus_penalty_per_kg,
                tolerance_fraction=tolerance_fraction,
            )
        )
    return tuple(out)


def offtake_penalty_amplification(contracts: tuple[CropContract, ...]) -> dict:
    """How many times a deviation appearing at one date is charged before the season ends.

    A cumulative target is compared with the cumulative position at **every** remaining delivery
    date, so a kilogram missing from the first date is charged again at each subsequent one. The
    effective rate is therefore ``λ_inf × n_d``, not ``λ_inf`` — nine times the headline figure
    for a nine-date schedule. The same applies to surplus at ``λ_sup``.

    This is a property of the cumulative formulation, not a bug, but it makes the *stated* penalty
    rate a poor guide to the incentive actually faced, and it makes the contract far harsher at
    the start of the delivery season than at the end. Reported so the asymmetry is visible.
    """

    if not contracts:
        raise ValueError("an off-take schedule needs at least one delivery")
    ordered = sorted(contracts, key=lambda c: c.due_period)
    n = len(ordered)
    first, last = ordered[0], ordered[-1]
    return {
        "n_deliveries": n,
        "charges_per_date": {c.due_period: n - i for i, c in enumerate(ordered)},
        "effective_shortfall_penalty_first_date": first.shortfall_penalty_per_kg * n,
        "effective_shortfall_penalty_last_date": last.shortfall_penalty_per_kg,
        "effective_surplus_penalty_first_date": first.surplus_penalty_per_kg * n,
        "effective_surplus_penalty_last_date": last.surplus_penalty_per_kg,
        # above the band an extra kg earns λ0 once but is charged λ_sup at every remaining date,
        # so it stops paying once n_d exceeds this
        "surplus_breakeven_remaining_dates": (
            first.price_per_kg / first.surplus_penalty_per_kg
            if first.surplus_penalty_per_kg > 0
            else float("inf")
        ),
        "tolerance_band_kg_m2": {
            c.due_period: round(c.tolerance_fraction * c.quantity_kg_m2, 6) for c in ordered
        },
    }


def offtake_settlement(
    contracts: tuple[CropContract, ...],
    *,
    cumulative_yield_at,
    final_yield_kg_m2: float,
) -> OfftakeSettlement:
    """Settle a delivery schedule on cumulative yield (the off-take-agreement convention).

    Each contract's ``quantity_kg_m2`` is read as the **cumulative** target at its ``due_period``
    (see :func:`offtake_schedule`). At every scheduled date the cumulative yield is compared with
    that target and the asymmetric piecewise-linear deviation cost applies around the
    ``tolerance_fraction`` dead band. Revenue is the season's production priced once at the
    nominal rate — surplus is not discarded, it is discounted through the surplus penalty.

    This is deliberately *not* the incremental "deliver up to Q, sell the rest at spot"
    settlement of :func:`contract_settlement`: a cumulative contract carries a running position,
    so being ahead at one date is still being ahead at the next, and being behind is penalized
    again at every date the deficit persists.

    ``cumulative_yield_at`` maps a ``due_period`` to the cumulative yield available by then.
    """

    if not contracts:
        raise ValueError("an off-take schedule needs at least one delivery")
    prices = {c.price_per_kg for c in contracts}
    if len(prices) > 1:
        raise ValueError("off-take settlement assumes one nominal price across the schedule")
    price_per_kg = prices.pop()

    per_delivery = []
    penalty_total = 0.0
    for contract in sorted(contracts, key=lambda c: c.due_period):
        realized = cumulative_yield_at(contract.due_period)
        shortfall = contract_shortfall_kg_m2(contract, delivered_kg_m2=realized)
        surplus = contract_surplus_kg_m2(contract, delivered_kg_m2=realized)
        penalty = (
            contract.shortfall_penalty_per_kg * shortfall
            + contract.surplus_penalty_per_kg * surplus
        )
        penalty_total += penalty
        per_delivery.append(
            DeliveryOutcome(
                due_period=contract.due_period,
                cumulative_target_kg_m2=contract.quantity_kg_m2,
                cumulative_yield_kg_m2=realized,
                shortfall_kg_m2=shortfall,
                surplus_kg_m2=surplus,
                penalty=penalty,
            )
        )
    return OfftakeSettlement(
        revenue=price_per_kg * final_yield_kg_m2,
        penalty=penalty_total,
        per_delivery=tuple(per_delivery),
    )
