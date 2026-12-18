import unittest

import test_support  # noqa: F401
from agent.distance import REMOTE_DISTANCE_LABEL, format_distance


class DistanceFormattingTests(unittest.TestCase):
    def test_rounding_and_remote_threshold(self):
        self.assertEqual(format_distance(2.34), "2.3 km")
        self.assertEqual(format_distance(2.35), "2.4 km")
        self.assertEqual(format_distance(9.96), "10.0 km")
        self.assertEqual(format_distance(10.49), "10 km")
        self.assertEqual(format_distance(10.5), "11 km")
        self.assertEqual(format_distance(10.6), "11 km")
        self.assertEqual(format_distance(100), "100 km")
        self.assertEqual(format_distance(100.01), REMOTE_DISTANCE_LABEL)


if __name__ == "__main__":
    unittest.main()
