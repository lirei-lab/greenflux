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


if __name__ == "__main__":
    unittest.main()
