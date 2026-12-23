import unittest

from calc_stats import mean, median


class MeanTests(unittest.TestCase):
    def test_mean_basic(self):
        self.assertAlmostEqual(mean([2, 4, 6]), 4.0)

    def test_mean_single(self):
        self.assertAlmostEqual(mean([7]), 7.0)


class MedianTests(unittest.TestCase):
    def test_median_odd(self):
        self.assertEqual(median([5, 1, 3]), 3)

    def test_median_even(self):
        self.assertEqual(median([1, 2, 3, 4]), 2.5)


if __name__ == "__main__":
    unittest.main()
