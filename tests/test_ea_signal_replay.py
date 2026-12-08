import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from ea_signal_replay import Bar, atr_sma, confirmed_pivots, engulfing, rejection


def make_bar(i, op=10.0, hi=11.0, lo=9.0, close=10.0):
    t = datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=15*i)
    return Bar(t, "TEST", op, hi, lo, close,
               op+0.1, hi+0.1, lo+0.1, close+0.1, 0.1, 10)


class SignalReplayTests(unittest.TestCase):
    def test_pivot_requires_right_confirmation_bars(self):
        bars = [make_bar(i) for i in range(9)]
        # A strict high at index 4, with three lower highs on each side.
        bars[1] = make_bar(1, hi=10.5)
        bars[2] = make_bar(2, hi=10.7)
        bars[3] = make_bar(3, hi=10.8)
        bars[4] = make_bar(4, hi=12.0)
        bars[5] = make_bar(5, hi=10.8)
        bars[6] = make_bar(6, hi=10.7)
        bars[7] = make_bar(7, hi=10.5)
        early = confirmed_pivots(bars[:7], 6, True, 3, 3)
        self.assertEqual(early, [])
        confirmed = confirmed_pivots(bars, 8, True, 3, 3)
        self.assertEqual([(p.index, p.price) for p in confirmed], [(4, 12.0)])

    def test_atr_uses_only_available_closed_bars(self):
        bars = [make_bar(i, op=10, hi=12, lo=9, close=11) for i in range(16)]
        self.assertEqual(atr_sma(bars, 14, 14), 3.0)
        self.assertEqual(atr_sma(bars, 13, 14), 0.0)

    def test_bullish_engulfing(self):
        bars = [make_bar(0), make_bar(1, op=10, close=9),
                make_bar(2, op=8.5, close=10.5)]
        self.assertTrue(engulfing(bars, 2, True))

    def test_bearish_engulfing(self):
        bars = [make_bar(0), make_bar(1, op=9, close=10),
                make_bar(2, op=10.5, close=8.5)]
        self.assertTrue(engulfing(bars, 2, False))

    def test_rejection_requires_nonzero_body_and_range(self):
        flat = make_bar(0, op=10, hi=10, lo=10, close=10)
        self.assertFalse(rejection(flat, True))


if __name__ == "__main__":
    unittest.main()
