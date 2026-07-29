import unittest

from greenflux.analysis.humidity_control import choose_roof_opening


class ChooseRoofOpeningTest(unittest.TestCase):
    """The controller picks the CHEAPEST opening whose prediction satisfies the limit."""

    CANDIDATES = (0.0, 0.1, 0.3, 0.6, 1.0)

    def _predictor(self, table):
        """table: roof -> list of predicted RH (one entry = deterministic, many = scenarios)."""

        return lambda roof: table[roof]

    def test_picks_the_smallest_opening_that_satisfies_the_limit(self):
        table = {0.0: [95.0], 0.1: [90.0], 0.3: [80.0], 0.6: [70.0], 1.0: [65.0]}
        roof = choose_roof_opening(
            self.CANDIDATES, self._predictor(table), limit=85.0, epsilon=0.0
        )
        self.assertEqual(roof, 0.3)  # not 0.6: ventilating more only costs gas

    def test_deterministic_accepts_a_prediction_exactly_at_the_limit(self):
        table = {0.0: [95.0], 0.1: [85.0], 0.3: [80.0], 0.6: [70.0], 1.0: [65.0]}
        roof = choose_roof_opening(
            self.CANDIDATES, self._predictor(table), limit=85.0, epsilon=0.0
        )
        self.assertEqual(roof, 0.1)

    def test_chance_constraint_needs_more_ventilation_than_the_mean(self):
        """The mechanism under test: satisfying the MEAN violates ~half the time.

        At roof 0.1 the scenarios straddle the limit (mean 85), so a deterministic controller
        planning on the mean would accept it while half the futures violate. With epsilon = 0.1
        the controller must open further.
        """

        scenarios = {
            0.0: [100.0, 95.0, 90.0, 105.0, 98.0],
            0.1: [80.0, 90.0, 85.0, 92.0, 78.0],   # mean 85, but 3/5 above the limit
            0.3: [70.0, 78.0, 74.0, 80.0, 72.0],   # all below
            0.6: [60.0, 65.0, 62.0, 66.0, 61.0],
            1.0: [55.0, 58.0, 56.0, 59.0, 57.0],
        }
        deterministic = choose_roof_opening(
            self.CANDIDATES, lambda r: [sum(scenarios[r]) / len(scenarios[r])],
            limit=85.0, epsilon=0.0,
        )
        chance = choose_roof_opening(
            self.CANDIDATES, self._predictor(scenarios), limit=85.0, epsilon=0.1
        )
        self.assertEqual(deterministic, 0.1)  # satisfies the mean...
        self.assertEqual(chance, 0.3)  # ...but the chance constraint needs more
        self.assertGreater(chance, deterministic)

    def test_falls_back_to_the_widest_opening_when_nothing_satisfies(self):
        table = {r: [99.0] for r in self.CANDIDATES}
        roof = choose_roof_opening(
            self.CANDIDATES, self._predictor(table), limit=85.0, epsilon=0.0
        )
        self.assertEqual(roof, 1.0)

    def test_rejects_bad_arguments(self):
        with self.assertRaises(ValueError):
            choose_roof_opening((), lambda r: [50.0], limit=85.0, epsilon=0.0)
        with self.assertRaises(ValueError):
            choose_roof_opening(self.CANDIDATES, lambda r: [50.0], limit=85.0, epsilon=1.5)


if __name__ == "__main__":
    unittest.main()
