import csv
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from validate_m15_bars import validate_file

FIELDS = [
    "bar_open_utc", "symbol",
    "bid_open", "bid_high", "bid_low", "bid_close",
    "ask_open", "ask_high", "ask_low", "ask_close",
    "spread_open", "spread_close", "spread_min", "spread_max",
    "tick_count", "first_tick_utc", "last_tick_utc",
]


def valid_row():
    return {
        "bar_open_utc": "2024-01-02T10:00:00Z",
        "symbol": "EURUSD",
        "bid_open": "1.10000", "bid_high": "1.10100",
        "bid_low": "1.09900", "bid_close": "1.10050",
        "ask_open": "1.10006", "ask_high": "1.10106",
        "ask_low": "1.09906", "ask_close": "1.10056",
        "spread_open": "0.00006", "spread_close": "0.00006",
        "spread_min": "0.00005", "spread_max": "0.00008",
        "tick_count": "20",
        "first_tick_utc": "2024-01-02T10:00:01Z",
        "last_tick_utc": "2024-01-02T10:14:59Z",
    }


class ValidateM15BarsTests(unittest.TestCase):
    def run_rows(self, rows):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.csv"
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=FIELDS)
                writer.writeheader()
                writer.writerows(rows)
            return validate_file(path)

    def test_valid_bar_passes(self):
        result = self.run_rows([valid_row()])
        self.assertTrue(result["passed"], result["errors"])
        self.assertEqual(result["rows"], 1)
        self.assertEqual(result["missing_m15_intervals_between_rows"], 0)

    def test_unaligned_bar_fails(self):
        row = valid_row()
        row["bar_open_utc"] = "2024-01-02T10:01:00Z"
        result = self.run_rows([row])
        self.assertFalse(result["passed"])
        self.assertIn("not UTC M15-aligned", result["errors"][0])

    def test_ask_below_bid_fails(self):
        row = valid_row()
        row["ask_open"] = "1.09990"
        result = self.run_rows([row])
        self.assertFalse(result["passed"])
        self.assertTrue(any("ask_open is below bid_open" in e for e in result["errors"]))

    def test_invalid_ohlc_fails(self):
        row = valid_row()
        row["bid_high"] = "1.09950"
        result = self.run_rows([row])
        self.assertFalse(result["passed"])
        self.assertTrue(any("OHLC relationship is invalid" in e for e in result["errors"]))

    def test_tick_outside_bar_fails(self):
        row = valid_row()
        row["last_tick_utc"] = "2024-01-02T10:15:00Z"
        result = self.run_rows([row])
        self.assertFalse(result["passed"])
        self.assertTrue(any("last tick lies outside" in e for e in result["errors"]))

    def test_gap_is_reported_not_filled(self):
        first = valid_row()
        second = valid_row()
        second["bar_open_utc"] = "2024-01-02T10:30:00Z"
        second["first_tick_utc"] = "2024-01-02T10:30:01Z"
        second["last_tick_utc"] = "2024-01-02T10:44:59Z"
        result = self.run_rows([first, second])
        self.assertTrue(result["passed"], result["errors"])
        self.assertEqual(result["missing_m15_intervals_between_rows"], 1)
        self.assertEqual(result["rows"], 2)

    def test_duplicate_bar_fails(self):
        row = valid_row()
        result = self.run_rows([row, row])
        self.assertFalse(result["passed"])
        self.assertTrue(any("duplicate or out of order" in e for e in result["errors"]))


if __name__ == "__main__":
    unittest.main()
