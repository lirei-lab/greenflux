import unittest
from dataclasses import replace

from greenflux.analysis.economics import (
    CropContract,
    EnergyTariff,
    contract_settlement,
    contract_surplus_kg_m2,
    margin_from_ledger,
    offtake_penalty_amplification,
    offtake_schedule,
    offtake_settlement,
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


class OfftakeToleranceBandTest(unittest.TestCase):
    """The off-take dead band: no penalty inside [(1-a)Q, (1+a)Q], asymmetric outside."""

    def _contract(self):
        return CropContract(
            quantity_kg_m2=5.0,
            due_period=8,
            price_per_kg=10.0,
            shortfall_penalty_per_kg=10.0,
            surplus_penalty_per_kg=2.0,
            tolerance_fraction=0.05,
        )

    def test_inside_the_band_is_unpenalized_on_both_sides(self):
        contract = self._contract()
        for delivered in (4.80, 5.0, 5.20):
            rev, penalty = contract_settlement(contract, delivered_kg_m2=delivered)
            self.assertAlmostEqual(penalty, 0.0, msg=f"delivered={delivered}")
            self.assertAlmostEqual(rev, 10.0 * delivered, msg=f"delivered={delivered}")

    def test_shortfall_is_measured_from_the_lower_band(self):
        contract = self._contract()
        rev, penalty = contract_settlement(contract, delivered_kg_m2=4.0)
        self.assertAlmostEqual(rev, 40.0)
        self.assertAlmostEqual(penalty, 10.0 * (4.75 - 4.0))

    def test_surplus_beyond_the_upper_band_is_discounted_not_free(self):
        contract = self._contract()
        rev, penalty = contract_settlement(contract, delivered_kg_m2=6.0)
        # priced at the contract rate up to the upper band; the excess is settled elsewhere
        self.assertAlmostEqual(rev, 10.0 * 5.25)
        self.assertAlmostEqual(penalty, 2.0 * (6.0 - 5.25))
        self.assertAlmostEqual(contract_surplus_kg_m2(contract, delivered_kg_m2=6.0), 0.75)

    def test_surplus_below_the_upper_band_is_not_surplus(self):
        contract = self._contract()
        self.assertAlmostEqual(contract_surplus_kg_m2(contract, delivered_kg_m2=5.2), 0.0)

    def test_defaults_preserve_the_legacy_settlement(self):
        legacy = CropContract(
            quantity_kg_m2=5.0, due_period=8, price_per_kg=2.0, shortfall_penalty_per_kg=3.0
        )
        self.assertEqual(legacy.tolerance_fraction, 0.0)
        self.assertEqual(legacy.surplus_penalty_per_kg, 0.0)
        self.assertAlmostEqual(contract_surplus_kg_m2(legacy, delivered_kg_m2=7.0), 2.0)
        self.assertEqual(contract_settlement(legacy, delivered_kg_m2=7.0), (10.0, 0.0))

    def test_negative_tolerance_rejected(self):
        with self.assertRaises(ValueError):
            CropContract(
                quantity_kg_m2=5.0,
                due_period=8,
                price_per_kg=2.0,
                shortfall_penalty_per_kg=3.0,
                tolerance_fraction=-0.1,
            )


class OfftakeScheduleTest(unittest.TestCase):
    """A schedule of deliveries settled on the CUMULATIVE position, as off-take contracts are."""

    def _schedule(self, n=3, quantity=0.5, tolerance=0.05):
        return offtake_schedule(
            due_periods=[60 + 7 * i for i in range(n)],
            quantity_kg_m2=quantity,
            price_per_kg=10.0,
            shortfall_penalty_per_kg=10.0,
            surplus_penalty_per_kg=2.0,
            tolerance_fraction=tolerance,
        )

    def test_targets_accumulate_over_the_schedule(self):
        self.assertEqual(
            [(c.due_period, c.quantity_kg_m2) for c in self._schedule()],
            [(60, 0.5), (67, 1.0), (74, 1.5)],
        )

    def test_a_shrunk_schedule_keeps_the_full_cumulative_obligation(self):
        # dropping past dates must not reduce what the remaining dates demand
        remaining = self._schedule()[1:]
        self.assertEqual([c.quantity_kg_m2 for c in remaining], [1.0, 1.5])

    def test_on_target_schedule_pays_nominal_and_penalizes_nothing(self):
        schedule = self._schedule()
        exact = {60: 0.5, 67: 1.0, 74: 1.5}
        s = offtake_settlement(
            schedule, cumulative_yield_at=exact.__getitem__, final_yield_kg_m2=1.5
        )
        self.assertAlmostEqual(s.revenue, 15.0)
        self.assertAlmostEqual(s.penalty, 0.0)
        self.assertAlmostEqual(s.mean_absolute_deviation_kg_m2(), 0.0)

    def test_running_behind_is_penalized_at_every_date_it_persists(self):
        schedule = self._schedule()
        behind = {60: 0.4, 67: 0.9, 74: 1.5}  # 0.1 short at the first two dates, recovered by the third
        s = offtake_settlement(
            schedule, cumulative_yield_at=behind.__getitem__, final_yield_kg_m2=1.5
        )
        # bands are 0.475 / 0.95 / 1.425 -> deficits 0.075 and 0.05, none at the last date
        self.assertAlmostEqual(s.penalty, 10.0 * (0.075 + 0.05))
        self.assertAlmostEqual(s.total_shortfall_kg_m2(), 0.125)
        self.assertEqual([d.shortfall_kg_m2 > 0 for d in s.per_delivery], [True, True, False])

    def test_running_ahead_is_discounted_not_free(self):
        schedule = self._schedule()
        ahead = {60: 0.7, 67: 1.2, 74: 1.7}
        s = offtake_settlement(
            schedule, cumulative_yield_at=ahead.__getitem__, final_yield_kg_m2=1.7
        )
        # upper bands 0.525 / 1.05 / 1.575 -> surpluses 0.175, 0.15, 0.125
        self.assertAlmostEqual(s.penalty, 2.0 * (0.175 + 0.15 + 0.125))
        self.assertAlmostEqual(s.revenue, 17.0)  # all of it is still sold

    def test_the_dead_band_absorbs_small_deviations_on_both_sides(self):
        schedule = self._schedule()
        inside = {60: 0.49, 67: 1.04, 74: 1.46}
        s = offtake_settlement(
            schedule, cumulative_yield_at=inside.__getitem__, final_yield_kg_m2=1.46
        )
        self.assertAlmostEqual(s.penalty, 0.0)
        self.assertGreater(s.mean_absolute_deviation_kg_m2(), 0.0)

    def test_mean_absolute_deviation_is_the_papers_delivery_accuracy_metric(self):
        schedule = self._schedule()
        y = {60: 0.45, 67: 1.05, 74: 1.5}
        s = offtake_settlement(schedule, cumulative_yield_at=y.__getitem__, final_yield_kg_m2=1.5)
        self.assertAlmostEqual(s.mean_absolute_deviation_kg_m2(), (0.05 + 0.05 + 0.0) / 3)

    def test_mixed_prices_rejected(self):
        a, b, c = self._schedule()
        with self.assertRaises(ValueError):
            offtake_settlement(
                (a, replace(b, price_per_kg=11.0), c),
                cumulative_yield_at=lambda d: 1.0,
                final_yield_kg_m2=1.0,
            )

    def test_empty_schedule_rejected(self):
        with self.assertRaises(ValueError):
            offtake_settlement((), cumulative_yield_at=lambda d: 1.0, final_yield_kg_m2=1.0)


class PenaltyAmplificationTest(unittest.TestCase):
    """A cumulative target charges the same deviation once per remaining delivery date."""

    def _schedule(self, n=9):
        return offtake_schedule(
            due_periods=[60 + 7 * i for i in range(n)],
            quantity_kg_m2=0.5,
            price_per_kg=10.0,
            shortfall_penalty_per_kg=10.0,
            surplus_penalty_per_kg=2.0,
            tolerance_fraction=0.05,
        )

    def test_the_first_date_is_charged_once_per_delivery(self):
        a = offtake_penalty_amplification(self._schedule())
        self.assertEqual(a["charges_per_date"][60], 9)
        self.assertEqual(a["charges_per_date"][116], 1)

    def test_the_effective_rate_is_n_times_the_stated_one(self):
        a = offtake_penalty_amplification(self._schedule())
        self.assertAlmostEqual(a["effective_shortfall_penalty_first_date"], 90.0)
        self.assertAlmostEqual(a["effective_shortfall_penalty_last_date"], 10.0)
        self.assertAlmostEqual(a["effective_surplus_penalty_first_date"], 18.0)

    def test_surplus_stops_paying_beyond_the_breakeven_horizon(self):
        """Above the band a kg earns lambda_0 once and is charged lambda_sup every date."""

        a = offtake_penalty_amplification(self._schedule())
        self.assertAlmostEqual(a["surplus_breakeven_remaining_dates"], 5.0)

    def test_the_tolerance_band_widens_with_the_cumulative_target(self):
        a = offtake_penalty_amplification(self._schedule())
        band = a["tolerance_band_kg_m2"]
        self.assertAlmostEqual(band[60], 0.025)
        self.assertAlmostEqual(band[116], 0.225)
        # early deviations face a narrower band AND more charges: harsher at both ends
        self.assertLess(band[60], band[116])

    def test_a_measured_amplification_matches_a_hand_settlement(self):
        """Cross-check: a deficit present at every date costs n x lambda_inf per kg."""

        schedule = self._schedule(n=3)
        deficit = 0.1
        behind = {c.due_period: c.lower_band_kg_m2() - deficit for c in schedule}
        s = offtake_settlement(
            schedule, cumulative_yield_at=behind.__getitem__, final_yield_kg_m2=1.4
        )
        self.assertAlmostEqual(s.penalty, 10.0 * deficit * 3)

    def test_empty_schedule_rejected(self):
        with self.assertRaises(ValueError):
            offtake_penalty_amplification(())


class SpotPriceIsInertUnderOfftakeTest(unittest.TestCase):
    """Pinned so the dead parameter is a documented property, not an accident."""

    def test_offtake_revenue_ignores_any_spot_channel(self):
        schedule = offtake_schedule(
            due_periods=[7], quantity_kg_m2=1.0, price_per_kg=10.0,
            shortfall_penalty_per_kg=10.0, surplus_penalty_per_kg=2.0,
        )
        s = offtake_settlement(
            schedule, cumulative_yield_at=lambda d: 3.0, final_yield_kg_m2=3.0
        )
        # the whole crop is sold at the nominal price; the excess is discounted, not re-priced
        self.assertAlmostEqual(s.revenue, 30.0)
        self.assertAlmostEqual(s.penalty, 2.0 * (3.0 - 1.0))


if __name__ == "__main__":
    unittest.main()
