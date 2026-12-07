import csv
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from analyze_tick_paths import analyze_symbol


T0 = datetime(2024, 1, 1, tzinfo=timezone.utc)


def candidate(direction="BUY"):
    return {
        "signal_time_utc": "2024-01-01T00:00:00Z",
        "symbol": "XAUUSD",
        "direction": direction,
        "outcome": "TIMEOUT",
        "entry_time_utc": "2024-01-01T00:00:00Z",
        "exit_time_utc": "2024-01-01T00:02:00Z",
        "horizon_end_utc": "2024-01-01T00:02:00Z",
        "_entry_dt": T0,
        "_horizon_dt": T0 + timedelta(minutes=2),
        "_end_dt": T0 + timedelta(minutes=2),
        "_entry": 100.0,
        "_risk": 1.0,
        "_direction": direction,
        "mfe_r": "1.0",
        "mae_r": "-0.5",
        "realized_r": "0.2",
    }


class TickPathAnalysisTests(unittest.TestCase):
    def run_ticks(self, direction, ticks):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ticks.csv"
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(["Exness", "Symbol", "Timestamp", "Bid", "Ask"])
                for minute, bid, ask in ticks:
                    writer.writerow([
                        "Exness", "XAUUSD",
                        (T0 + timedelta(minutes=minute)).isoformat().replace("+00:00", "Z"),
                        bid, ask,
                    ])
            return analyze_symbol([candidate(direction)], path)[0]

    def test_buy_favourable_threshold_precedes_adverse(self):
        result = self.run_ticks("BUY", [(0, 100.0, 100.0), (1, 100.6, 100.6),
                                        (2, 99.4, 99.4), (3, 99.4, 99.4)])
        self.assertEqual(result["threshold_order"], "FAVOURABLE_FIRST")
        self.assertEqual(result["mfe_0_5r_time"], "2024-01-01T00:01:00Z")
        self.assertEqual(result["mae_minus_0_5r_time"], "2024-01-01T00:02:00Z")
        self.assertAlmostEqual(result["timeout_exit_r"], -0.6)

    def test_sell_uses_ask_for_executable_exit(self):
        result = self.run_ticks("SELL", [(0, 100.0, 100.0), (1, 100.6, 100.6),
                                         (2, 99.4, 99.4), (3, 99.4, 99.4)])
        self.assertEqual(result["threshold_order"], "ADVERSE_FIRST")
        self.assertAlmostEqual(result["timeout_exit_r"], 0.6)

    def test_no_threshold_crossings_are_reported(self):
        result = self.run_ticks("BUY", [(0, 100.0, 100.0), (1, 100.2, 100.2),
                                        (2, 99.9, 99.9), (3, 99.9, 99.9)])
        self.assertEqual(result["threshold_order"], "NEITHER_0.5R_THRESHOLD")


if __name__ == "__main__":
    unittest.main()
