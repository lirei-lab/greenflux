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
    """A fixed delivery obligation: quantity due by a period, priced, penalized on shortfall."""

    quantity_kg_m2: float
    due_period: int
    price_per_kg: float
    shortfall_penalty_per_kg: float


def margin_from_ledger(
    ledger: ForwardConsumptionLedger, *, production_kg_m2: float, tariff: EnergyTariff
) -> float:
    """Realized margin = produce revenue − energy cost (currency per m²)."""

    revenue = tariff.produce_price_per_kg * production_kg_m2
    return revenue - tariff.energy_cost_from_ledger(ledger)


def contract_settlement(
    contract: CropContract, *, delivered_kg_m2: float
) -> tuple[float, float]:
    """Return (revenue, shortfall_penalty) for a delivery against a contract.

    Revenue prices delivered quantity up to the contract quantity (surplus is settled
    separately at spot). Shortfall = unmet quantity, penalized per kg.
    """

    priced = min(delivered_kg_m2, contract.quantity_kg_m2)
    revenue = contract.price_per_kg * priced
    shortfall = max(contract.quantity_kg_m2 - delivered_kg_m2, 0.0)
    penalty = contract.shortfall_penalty_per_kg * shortfall
    return revenue, penalty
