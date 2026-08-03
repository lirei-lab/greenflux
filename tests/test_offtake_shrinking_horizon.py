"""The shrinking horizon must drop past delivery dates without dropping what they obliged."""

import unittest

from greenflux.analysis.economics import offtake_schedule
from greenflux.studies.planning_common import _remaining_offtake


def _schedule(n=4, first=7, interval=7, quantity=0.03):
    return offtake_schedule(
        due_periods=[first + interval * i for i in range(n)],
        quantity_kg_m2=quantity,
        price_per_kg=95.0,
        shortfall_penalty_per_kg=95.0,
        surplus_penalty_per_kg=19.0,
        tolerance_fraction=0.05,
    )


class RemainingOfftakeTest(unittest.TestCase):
    def test_week_zero_keeps_the_whole_schedule_unshifted(self):
        contracts = _schedule()
        remaining = _remaining_offtake(
            contracts, week=0, regime_length_days=7, n_remaining=28
        )
        self.assertEqual([c.due_period for c in remaining], [7, 14, 21, 28])
        self.assertEqual(
            [c.quantity_kg_m2 for c in remaining], [c.quantity_kg_m2 for c in contracts]
        )

    def test_past_dates_drop_and_the_rest_rebase_onto_the_remaining_horizon(self):
        remaining = _remaining_offtake(
            _schedule(), week=2, regime_length_days=7, n_remaining=14
        )
        self.assertEqual([c.due_period for c in remaining], [7, 14])

    def test_the_cumulative_obligation_survives_the_shrink(self):
        """A date that survives must still demand the FULL running total, not its increment."""

        remaining = _remaining_offtake(
            _schedule(), week=2, regime_length_days=7, n_remaining=14
        )
        # third and fourth deliveries: cumulative targets 0.09 and 0.12, not 0.03 each
        self.assertAlmostEqual(remaining[0].quantity_kg_m2, 0.09)
        self.assertAlmostEqual(remaining[1].quantity_kg_m2, 0.12)

    def test_penalty_terms_are_carried_unchanged(self):
        remaining = _remaining_offtake(
            _schedule(), week=1, regime_length_days=7, n_remaining=21
        )
        for contract in remaining:
            self.assertAlmostEqual(contract.tolerance_fraction, 0.05)
            self.assertAlmostEqual(contract.surplus_penalty_per_kg, 19.0)
            self.assertAlmostEqual(contract.shortfall_penalty_per_kg, 95.0)

    def test_a_date_beyond_the_remaining_horizon_is_clamped_to_its_end(self):
        remaining = _remaining_offtake(
            _schedule(), week=2, regime_length_days=7, n_remaining=10
        )
        self.assertEqual([c.due_period for c in remaining], [7, 10])

    def test_the_final_obligation_is_never_forgotten_once_every_date_has_passed(self):
        contracts = _schedule()
        remaining = _remaining_offtake(
            contracts, week=4, regime_length_days=7, n_remaining=3
        )
        self.assertEqual(len(remaining), 1)
        self.assertAlmostEqual(remaining[0].quantity_kg_m2, contracts[-1].quantity_kg_m2)
        self.assertEqual(remaining[0].due_period, 3)

    def test_a_single_legacy_contract_is_handled_like_a_one_date_schedule(self):
        contracts = _schedule(n=1, first=28)
        remaining = _remaining_offtake(
            contracts, week=1, regime_length_days=7, n_remaining=21
        )
        self.assertEqual([c.due_period for c in remaining], [21])


class DailyRegimeTest(unittest.TestCase):
    """regime_length_days = 1 is what lets a schedule land on days that are not week multiples.

    The paper this feeds replans every 24 h and delivers on days 60, 67, ... 116 — none of which
    is a multiple of 7, so a weekly regime cannot express its contract at all.
    """

    def _daily_schedule(self):
        return offtake_schedule(
            due_periods=[60 + 7 * i for i in range(9)],
            quantity_kg_m2=0.0228,
            price_per_kg=95.0,
            shortfall_penalty_per_kg=95.0,
            surplus_penalty_per_kg=19.0,
            tolerance_fraction=0.05,
        )

    def test_a_daily_regime_admits_delivery_days_a_weekly_one_cannot(self):
        from greenflux.studies.params import PlanningStudyParams

        base = dict(
            horizon_days=120, regime_length_days=1, calibration_window_days=7.0,
            base_temperature_c=10.0, boiler_efficiency=0.9, rated_heat_w_m2=300.0,
            calibration_dt_s=900.0, calibration_setpoints_c=[16.0, 18.0],
            calibration_light_w_m2=[0.0, 120.0], min_temperature_c=16.0,
            max_temperature_c=24.0, max_light_w_m2=120.0, light_w_to_mol_m2_day=0.2,
            max_co2_ppm=400.0, electricity_price_per_kwh=0.05, co2_price_per_kg=0.08,
            spot_price_per_kg=95.0, light_kwh_per_w=0.024, co2_kg_per_ppm=1e-4,
            cdd_required=300.0, n_scenarios=20, temperature_season_sigma_c=2.0,
            temperature_ar1_rho=0.7, solar_season_sigma=0.35, gas_price_mean=0.06,
            gas_price_sigma_log=0.3, seed=7,
            offtake=dict(first_delivery_day=60, interval_days=7, n_deliveries=9,
                         quantity_kg_m2=0.0228, price_per_kg=95.0,
                         shortfall_penalty_per_kg=95.0, surplus_penalty_per_kg=19.0,
                         tolerance_fraction=0.05),
        )
        daily = PlanningStudyParams.from_mapping(base)
        self.assertEqual([c.due_period for c in daily.contracts][:3], [60, 67, 74])

        with self.assertRaises(ValueError):
            PlanningStudyParams.from_mapping({**base, "regime_length_days": 7})

    def test_shrinking_a_daily_horizon_rebases_every_date(self):
        remaining = _remaining_offtake(
            self._daily_schedule(), week=59, regime_length_days=1, n_remaining=61
        )
        # day 59 has passed; day 60 is tomorrow, i.e. step 1 of the remaining horizon
        self.assertEqual([c.due_period for c in remaining][:3], [1, 8, 15])
        self.assertEqual(len(remaining), 9)

    def test_the_cumulative_target_is_intact_after_a_daily_shrink(self):
        full = self._daily_schedule()
        remaining = _remaining_offtake(full, week=80, regime_length_days=1, n_remaining=40)
        self.assertEqual([c.due_period for c in remaining], [1, 8, 15, 22, 29, 36])
        self.assertAlmostEqual(remaining[0].quantity_kg_m2, full[3].quantity_kg_m2)
        self.assertAlmostEqual(remaining[-1].quantity_kg_m2, full[-1].quantity_kg_m2)

    def test_a_daily_ledger_reads_every_delivery_day(self):
        from greenflux.analysis.receding_horizon import _cumulative_yield_lookup

        ledger = tuple(0.001 * (i + 1) for i in range(120))
        at = _cumulative_yield_lookup(ledger, week_days=1.0)
        for due in (60, 67, 116):
            self.assertAlmostEqual(at(due), 0.001 * due)


if __name__ == "__main__":
    unittest.main()
