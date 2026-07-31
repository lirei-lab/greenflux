"""The lower-bound chooser mirrors the humidity one, and the mirror must actually be a mirror."""

import unittest

from greenflux.analysis.humidity_control import (
    choose_actuation_for_lower_bound,
    choose_roof_opening,
)


class LowerBoundControllerTest(unittest.TestCase):
    CANDIDATES = (0.0, 0.25, 0.5, 0.75, 1.0)

    def _predict(self, gain):
        """Temperature rises linearly with actuation; the ensemble spans +/- 2 K."""
        return lambda a: [10.0 + gain * a + offset for offset in (-2.0, 0.0, 2.0)]

    def test_a_deterministic_controller_takes_the_cheapest_that_meets_the_mean(self):
        chosen = choose_actuation_for_lower_bound(
            self.CANDIDATES, lambda a: [10.0 + 8.0 * a], limit=12.0, epsilon=0.0
        )
        self.assertEqual(chosen, 0.25)

    def test_tolerating_no_violation_costs_more_than_tolerating_a_third(self):
        strict = choose_actuation_for_lower_bound(
            self.CANDIDATES, self._predict(8.0), limit=12.0, epsilon=0.0
        )
        lax = choose_actuation_for_lower_bound(
            self.CANDIDATES, self._predict(8.0), limit=12.0, epsilon=0.34
        )
        self.assertGreater(strict, lax)

    def test_it_saturates_rather_than_failing_when_nothing_is_feasible(self):
        chosen = choose_actuation_for_lower_bound(
            self.CANDIDATES, lambda a: [0.0], limit=99.0, epsilon=0.0
        )
        self.assertEqual(chosen, max(self.CANDIDATES))

    def test_it_is_the_mirror_of_the_humidity_chooser(self):
        """Negating the state and the limit must turn one problem into the other exactly."""
        for gain in (4.0, 8.0, 20.0):
            with self.subTest(gain=gain):
                lower = choose_actuation_for_lower_bound(
                    self.CANDIDATES, self._predict(gain), limit=12.0, epsilon=0.34
                )
                upper = choose_roof_opening(
                    self.CANDIDATES,
                    lambda a, g=gain: [-v for v in self._predict(g)(a)],
                    limit=-12.0,
                    epsilon=0.34,
                )
                self.assertEqual(lower, upper)

    def test_it_rejects_an_empty_candidate_set_and_a_bad_epsilon(self):
        with self.assertRaises(ValueError):
            choose_actuation_for_lower_bound((), lambda a: [1.0], limit=0.0, epsilon=0.0)
        with self.assertRaises(ValueError):
            choose_actuation_for_lower_bound((0.0,), lambda a: [1.0], limit=0.0, epsilon=1.5)


if __name__ == "__main__":
    unittest.main()
