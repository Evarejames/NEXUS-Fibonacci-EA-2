import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from label_tick_outcomes import Candidate, make_state, update_state, result_row


T0 = datetime(2024, 1, 1, tzinfo=timezone.utc)


def candidate(direction="BUY"):
    return Candidate(
        T0, T0 + timedelta(minutes=15), T0 + timedelta(minutes=135),
        "XAUUSD", direction, 80, 95.0, 105.0, 1.0,
        99.0, 101.0, 1, 0, 1, 0, True,
    )


class TickOutcomeTests(unittest.TestCase):
    def test_buy_enters_ask_and_exits_on_bid(self):
        state = make_state(candidate("BUY"), bid=100.0, ask=100.2, ts=T0)
        self.assertEqual(state.entry, 100.2)
        self.assertEqual(state.last_exit_quote, 100.0)
        update_state(state, bid=state.target, ask=state.target + 0.2,
                     ts=T0 + timedelta(seconds=1))
        self.assertEqual(state.status, "TARGET")

    def test_sell_enters_bid_and_exits_on_ask(self):
        state = make_state(candidate("SELL"), bid=100.0, ask=100.2, ts=T0)
        self.assertEqual(state.entry, 100.0)
        self.assertEqual(state.last_exit_quote, 100.2)
        update_state(state, bid=state.stop - 0.2, ask=state.stop,
                     ts=T0 + timedelta(seconds=1))
        self.assertEqual(state.status, "STOP")

    def test_gap_crossing_both_levels_is_ambiguous(self):
        state = make_state(candidate("BUY"), bid=100.0, ask=100.2, ts=T0)
        state.previous_exit_quote = state.stop - 1.0
        update_state(state, bid=state.target + 1.0, ask=state.target + 1.2,
                     ts=T0 + timedelta(seconds=1))
        self.assertEqual(state.status, "GAP_AMBIGUOUS")
        row = result_row(state, T0 + timedelta(seconds=1), state.status)
        self.assertNotEqual(row["realized_r"], row["realized_r"])  # NaN

    def test_stop_hit_is_minus_one_r_before_costs(self):
        state = make_state(candidate("BUY"), bid=100.0, ask=100.2, ts=T0)
        update_state(state, bid=state.stop, ask=state.stop + 0.2,
                     ts=T0 + timedelta(seconds=1))
        row = result_row(state, T0 + timedelta(seconds=1), state.status)
        self.assertEqual(row["outcome"], "STOP")
        self.assertEqual(row["realized_r"], -1.0)


if __name__ == "__main__":
    unittest.main()
