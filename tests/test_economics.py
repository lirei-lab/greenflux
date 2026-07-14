import unittest

from greenflux.analysis.economics import (
    CropContract,
    EnergyTariff,
    contract_settlement,
    margin_from_ledger,
)
from greenflux.simulators.forward import ForwardConsumptionLedger


def _ledger(**kw) -> ForwardConsumptionLedger:
    base = dict(
        heat_delivered_kwh_m2=0.0,
        fuel_gas_kwh_m2=0.0,
        heating_hours_at_capacity=0.0,
        fan_electricity_kwh_m2=0.0,
        ventilation_open_hours=0.0,
        ventilation_hours_at_capacity=0.0,
        co2_dosed_kg_m2=0.0,
        co2_source_fuel_kwh_m2=0.0,
        co2_dosing_hours=0.0,
    )
    base.update(kw)
    return ForwardConsumptionLedger(**base)


class EnergyTariffTest(unittest.TestCase):
    def test_energy_cost_sums_priced_streams(self):
        tariff = EnergyTariff(
            gas_price_per_kwh=0.05,
            electricity_price_per_kwh=0.20,
            co2_price_per_kg=0.10,
            produce_price_per_kg=1.50,
        )
        ledger = _ledger(
            fuel_gas_kwh_m2=10.0, fan_electricity_kwh_m2=2.0, co2_dosed_kg_m2=3.0
        )
        # 10*0.05 + 2*0.20 + 3*0.10 = 0.5 + 0.4 + 0.3 = 1.2
        self.assertAlmostEqual(tariff.energy_cost_from_ledger(ledger), 1.2)

    def test_margin_is_revenue_minus_energy_cost(self):
        tariff = EnergyTariff(
            gas_price_per_kwh=0.05,
            electricity_price_per_kwh=0.20,
            co2_price_per_kg=0.10,
            produce_price_per_kg=1.50,
        )
        ledger = _ledger(fuel_gas_kwh_m2=10.0)
        # revenue 4 kg * 1.5 = 6.0 ; cost 0.5 ; margin 5.5
        self.assertAlmostEqual(margin_from_ledger(ledger, production_kg_m2=4.0, tariff=tariff), 5.5)


class CropContractTest(unittest.TestCase):
    def test_settlement_full_delivery(self):
        contract = CropContract(
            quantity_kg_m2=5.0, due_period=8, price_per_kg=2.0, shortfall_penalty_per_kg=3.0
        )
        rev, penalty = contract_settlement(contract, delivered_kg_m2=5.0)
        self.assertAlmostEqual(rev, 10.0)
        self.assertAlmostEqual(penalty, 0.0)

    def test_settlement_shortfall_penalized(self):
        contract = CropContract(
            quantity_kg_m2=5.0, due_period=8, price_per_kg=2.0, shortfall_penalty_per_kg=3.0
        )
        rev, penalty = contract_settlement(contract, delivered_kg_m2=3.0)
        self.assertAlmostEqual(rev, 6.0)
        self.assertAlmostEqual(penalty, 6.0)

    def test_over_delivery_not_over_paid(self):
        contract = CropContract(
            quantity_kg_m2=5.0, due_period=8, price_per_kg=2.0, shortfall_penalty_per_kg=3.0
        )
        rev, penalty = contract_settlement(contract, delivered_kg_m2=7.0)
        self.assertAlmostEqual(rev, 10.0)  # capped at quantity*price; surplus valued elsewhere
        self.assertAlmostEqual(penalty, 0.0)


if __name__ == "__main__":
    unittest.main()
