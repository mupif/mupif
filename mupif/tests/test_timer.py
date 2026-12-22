import time
import unittest
import mupif as mp


class Timer_TestCase(unittest.TestCase):
    def test_interval(self):
        # time.clock, used before, was removed in Python 3.8
        with mp.Timer() as t:
            time.sleep(.05)
        self.assertGreaterEqual(t.interval, .04)
        self.assertLess(t.interval, 5)
        self.assertAlmostEqual(t.end-t.start, t.interval)


if __name__ == '__main__':
    unittest.main()
