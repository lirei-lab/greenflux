import math
import unittest

from greenflux.analysis.rank_statistics import average_ranks, spearman_rank_correlation


class AverageRanksTest(unittest.TestCase):
    def test_distinct_values_rank_in_ascending_order(self):
        self.assertEqual(average_ranks([30.0, 10.0, 20.0]), [3.0, 1.0, 2.0])

    def test_ties_share_the_mean_of_the_ranks_they_span(self):
        self.assertEqual(average_ranks([5.0, 1.0, 5.0, 2.0]), [3.5, 1.0, 3.5, 2.0])


class SpearmanRankCorrelationTest(unittest.TestCase):
    def test_identical_ordering_is_one(self):
        self.assertAlmostEqual(spearman_rank_correlation([1, 2, 3, 4], [10, 20, 30, 40]), 1.0)

    def test_reversed_ordering_is_minus_one(self):
        self.assertAlmostEqual(spearman_rank_correlation([1, 2, 3, 4], [40, 30, 20, 10]), -1.0)

    def test_it_reads_ordering_not_level(self):
        # a monotone but wildly nonlinear relation still ranks perfectly
        self.assertAlmostEqual(spearman_rank_correlation([1, 2, 3, 4], [1, 8, 27, 1e6]), 1.0)

    def test_one_extreme_value_cannot_carry_it(self):
        rho = spearman_rank_correlation([1, 2, 3, 4, 5], [2, 1, 4, 3, -1e9])
        self.assertGreater(rho, -1.0)
        self.assertLess(rho, 0.0)

    def test_fewer_than_three_pairs_is_undefined(self):
        self.assertIsNone(spearman_rank_correlation([1.0, 2.0], [2.0, 1.0]))

    def test_a_constant_sample_is_undefined(self):
        self.assertIsNone(spearman_rank_correlation([1.0, 2.0, 3.0], [5.0, 5.0, 5.0]))

    def test_mismatched_lengths_raise(self):
        with self.assertRaises(ValueError):
            spearman_rank_correlation([1.0, 2.0, 3.0], [1.0, 2.0])

    def test_a_non_finite_value_raises(self):
        with self.assertRaises(ValueError):
            spearman_rank_correlation([1.0, math.nan, 3.0], [1.0, 2.0, 3.0])


if __name__ == "__main__":
    unittest.main()
