import csv
import tempfile
import unittest
from pathlib import Path

from tools.compare_tick_outcomes import compare


FIELDS = [
    "signal_time_utc", "symbol", "direction", "outcome", "score",
    "bos", "sweep", "fvg", "sr_confluence", "entry_price", "stop_loss",
    "take_profit", "risk_price", "realized_r", "mfe_r", "mae_r",
]


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def row(time: str, **changes: str) -> dict[str, str]:
    result = {
        "signal_time_utc": time, "symbol": "EURUSD", "direction": "BUY",
        "outcome": "TIMEOUT", "score": "75", "bos": "0", "sweep": "1",
        "fvg": "0", "sr_confluence": "0", "entry_price": "1.1000",
        "stop_loss": "1.0990", "take_profit": "1.1020", "risk_price": "0.001",
        "realized_r": "0.5", "mfe_r": "0.8", "mae_r": "-0.2",
    }
    result.update(changes)
    return result


class CompareTickOutcomesTests(unittest.TestCase):
    def test_paired_comparison_counts_changes_and_outcomes(self):
        with tempfile.TemporaryDirectory() as directory:
            default = Path(directory) / "default.csv"
            zero = Path(directory) / "zero.csv"
            write_csv(default, [row("2024-01-01T00:00:00Z"), row("2024-01-02T00:00:00Z")])
            write_csv(zero, [
                row("2024-01-01T00:00:00Z", entry_price="1.1001"),
                row("2024-01-02T00:00:00Z", outcome="TARGET", realized_r="2.0"),
            ])
            result = compare(default, zero)
            self.assertEqual(result["paired_candidates"], 2)
            self.assertEqual(result["rows_with_any_change"], 2)
            self.assertEqual(result["changed_fields"]["entry_price"], 1)
            self.assertEqual(result["changed_fields"]["outcome"], 1)
            self.assertEqual(len(result["outcome_changes"]), 1)
            self.assertAlmostEqual(result["default_delay"]["total_realized_r"], 1.0)
            self.assertAlmostEqual(result["zero_delay"]["total_realized_r"], 2.5)

    def test_mismatched_candidate_sets_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            default = Path(directory) / "default.csv"
            zero = Path(directory) / "zero.csv"
            write_csv(default, [row("2024-01-01T00:00:00Z")])
            write_csv(zero, [row("2024-01-02T00:00:00Z")])
            with self.assertRaisesRegex(ValueError, "candidate sets differ"):
                compare(default, zero)

    def test_duplicate_candidate_keys_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            default = Path(directory) / "default.csv"
            zero = Path(directory) / "zero.csv"
            duplicate = row("2024-01-01T00:00:00Z")
            write_csv(default, [duplicate, duplicate])
            write_csv(zero, [duplicate])
            with self.assertRaisesRegex(ValueError, "duplicate candidate key"):
                compare(default, zero)


if __name__ == "__main__":
    unittest.main()
