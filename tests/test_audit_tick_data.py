import csv
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from tools.audit_tick_data import (
    EXPECTED_HEADERS,
    assess_research_window,
    audit_file,
    find_synchronized_gaps,
    main,
)
from tools.check_tick_research_eligibility import main as eligibility_main


def write_ticks(path: Path, rows, headers=EXPECTED_HEADERS):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def tick(timestamp, bid, ask, symbol="EURUSD"):
    return {
        "Exness": "Exness",
        "Symbol": symbol,
        "Timestamp": timestamp,
        "Bid": str(bid),
        "Ask": str(ask),
    }


class TickArchiveAuditTests(unittest.TestCase):
    def test_file_audit_reports_duplicates_gaps_quotes_sessions_and_spreads(self):
        rows = [
            tick("2025-01-02T08:00:00.000Z", 1.1000, 1.1002),
            tick("2025-01-02T08:00:00.000Z", 1.1000, 1.1002),
            tick("2025-01-02T08:10:00.000Z", 1.1000, 1.1004),
            tick("2025-01-02T08:09:59.000Z", 1.1000, 1.1002),
            tick("2025-01-06T08:20:00.000Z", 1.1010, 1.1009),
            tick("2025-01-06T08:21:00.000Z", 1.1000, 1.1000),
            tick("2025-01-06T08:22:00.000Z", 0, 1.1001),
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "EURUSD_2025_01.csv"
            write_ticks(path, rows)
            original = path.read_bytes()

            result = audit_file(path, "EURUSD", 300, 3600)
            self.assertEqual(path.read_bytes(), original)

        verified = result["verified"]
        self.assertEqual(verified["row_count"], 7)
        self.assertEqual(verified["valid_bid_ask_rows"], 5)
        self.assertEqual(verified["chronological_order"]["duplicate_timestamp_rows"], 1)
        self.assertEqual(verified["chronological_order"]["out_of_order_adjacent_pairs"], 1)
        self.assertEqual(
            verified["chronological_order"]["same_timestamp_same_quote_rows"],
            1,
        )
        self.assertEqual(
            verified["chronological_order"]["same_timestamp_different_quote_rows"],
            0,
        )
        self.assertEqual(
            verified["chronological_order"]["exact_repeated_record_rows"],
            1,
        )
        self.assertEqual(verified["unchanged_consecutive_valid_quotes"], 0)
        self.assertEqual(verified["invalid_quote_rows"], 2)
        self.assertEqual(verified["crossed_quote_rows"], 1)
        self.assertEqual(verified["spread"]["zero_spread_rows"], 1)
        self.assertEqual(verified["spread"]["negative_spread_rows"], 1)
        self.assertEqual(len(verified["time_gaps"]["intervals"]), 2)
        self.assertTrue(verified["time_gaps"]["intervals"][1]["crosses_weekend"])
        self.assertEqual(verified["active_utc_date_count"], 2)
        self.assertEqual(
            verified["session_spreads"]["sessions"]["Asia_Tokyo"]["spread_count"],
            5,
        )
        self.assertEqual(
            verified["session_spreads"]["sessions"]["Europe_London"]["spread_count"],
            5,
        )
        self.assertEqual(verified["spread"]["wide_spread_rows"], 1)

    def test_separates_same_timestamp_quote_updates_and_exact_repeated_rows(self):
        rows = [
            tick("2025-01-02T08:00:00.000Z", 1.1000, 1.1002),
            tick("2025-01-02T08:00:00.000Z", 1.1000, 1.1002),
            tick("2025-01-02T08:00:00.000Z", 1.1001, 1.1003),
            tick("2025-01-02T08:00:00.000Z", 1.1000, 1.1002),
            tick("2025-01-02T08:00:00.000Z", 1.1001, 1.1003),
            tick("2025-01-02T08:00:00.000Z", 1.1001, 1.1003),
            tick("2025-01-02T08:00:00.001Z", 1.1001, 1.1003),
        ]
        rows[4]["Exness"] = "Different source label"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "EURUSD_2025_01.csv"
            write_ticks(path, rows)
            original = path.read_bytes()

            result = audit_file(path, "EURUSD", 300, 3600)

            self.assertEqual(path.read_bytes(), original)

        verified = result["verified"]
        chronology = verified["chronological_order"]
        self.assertEqual(chronology["duplicate_timestamp_rows"], 5)
        self.assertEqual(chronology["same_timestamp_same_quote_rows"], 2)
        self.assertEqual(chronology["same_timestamp_different_quote_rows"], 3)
        self.assertEqual(chronology["exact_repeated_record_rows"], 3)
        self.assertEqual(verified["unchanged_consecutive_valid_quotes"], 1)

    def test_year_audit_marks_missing_months_and_inconsistent_schema(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "archive"
            write_ticks(
                root / "EURUSD" / "EURUSD_2025_01.csv",
                [tick("2025-01-02T08:00:00.000Z", 1.1, 1.1002)],
            )
            write_ticks(
                root / "EURUSD" / "EURUSD_2025_02.csv",
                [tick("2025-02-02T08:00:00.000Z", 1.1, 1.1002)],
                headers=[*EXPECTED_HEADERS, "Flags"],
            )
            output = Path(directory) / "audit.json"
            arguments = [
                "audit_tick_data.py",
                "--input-dir", str(root),
                "--year", "2025",
                "--symbols", "EURUSD",
                "--output", str(output),
            ]
            with patch.object(sys, "argv", arguments), redirect_stdout(StringIO()):
                status = main()

            report = json.loads(output.read_text(encoding="utf-8"))
            summary_text = output.with_name("audit_summary.md").read_text(
                encoding="utf-8"
            )

        self.assertEqual(status, 2)
        self.assertEqual(len(report["months"]), 12)
        self.assertEqual(
            report["months"]["2025_02"]["instruments"]["EURUSD"]["status"],
            "header_error",
        )
        self.assertEqual(
            report["months"]["2025_03"]["instruments"]["EURUSD"]["status"],
            "missing_file",
        )
        self.assertEqual(report["overall_status"], "incomplete")
        self.assertIn("2025_01", summary_text)
        self.assertIn("Missing files", summary_text)
        self.assertIn("JSON report", summary_text)
        self.assertIn("Synchronized-gap candidates", summary_text)
        self.assertIn(
            "same_timestamp_different_quote_rows",
            report["months"]["2025_01"]["instruments"]["EURUSD"]["verified"][
                "chronological_order"
            ],
        )

    def test_out_of_order_file_uses_global_duplicate_detection(self):
        rows = [
            tick("2025-01-02T08:00:00.000Z", 1.1, 1.1002),
            tick("2025-01-02T08:10:00.000Z", 1.1, 1.1002),
            tick("2025-01-02T08:00:00.000Z", 1.1, 1.1002),
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "EURUSD_2025_01.csv"
            write_ticks(path, rows)

            result = audit_file(path, "EURUSD", 300, 3600)

        chronology = result["verified"]["chronological_order"]
        self.assertEqual(chronology["out_of_order_adjacent_pairs"], 1)
        self.assertEqual(chronology["duplicate_timestamp_rows"], 1)
        self.assertEqual(chronology["globally_unique_timestamps"], 2)
        self.assertEqual(chronology["same_timestamp_same_quote_rows"], 1)
        self.assertEqual(chronology["same_timestamp_different_quote_rows"], 0)
        self.assertEqual(chronology["exact_repeated_record_rows"], 1)

    def test_ordered_file_counts_adjacent_duplicate_timestamps(self):
        rows = [
            tick("2025-01-02T08:00:00.000Z", 1.1, 1.1002),
            tick("2025-01-02T08:00:00.000Z", 1.1, 1.1002),
            tick("2025-01-02T08:10:00.000Z", 1.1, 1.1002),
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "EURUSD_2025_01.csv"
            write_ticks(path, rows)

            result = audit_file(path, "EURUSD", 300, 3600)

        chronology = result["verified"]["chronological_order"]
        self.assertEqual(chronology["out_of_order_adjacent_pairs"], 0)
        self.assertEqual(chronology["duplicate_timestamp_rows"], 1)
        self.assertEqual(chronology["globally_unique_timestamps"], 2)

    def test_finds_synchronized_gaps_without_claiming_market_closure(self):
        monthly = {
            "instruments": {
                "EURUSD": {
                    "verified": {
                        "time_gaps": {
                            "intervals": [{
                                "previous_timestamp": "2025-01-03T11:45:33.338+00:00",
                                "next_timestamp": "2025-01-03T12:48:33.494+00:00",
                                "seconds": 3780.156,
                            }]
                        }
                    }
                },
                "XAUUSD": {
                    "verified": {
                        "time_gaps": {
                            "intervals": [{
                                "previous_timestamp": "2025-01-03T11:45:38.263+00:00",
                                "next_timestamp": "2025-01-03T12:48:42.471+00:00",
                                "seconds": 3784.208,
                            }]
                        }
                    }
                },
            }
        }

        gaps = find_synchronized_gaps(monthly, tolerance_seconds=60)

        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["symbols"], ["EURUSD", "XAUUSD"])
        self.assertEqual(gaps[0]["classification"], "synchronized_candidate")
        self.assertIn("2025-01-03T11:45:38.263", gaps[0]["shared_interval"]["start"])
        self.assertNotIn("scheduled_closure", gaps[0])
        monthly["instruments"]["XAUUSD"]["verified"]["time_gaps"]["intervals"][0][
            "previous_timestamp"
        ] = "2025-01-03T11:47:00+00:00"
        self.assertEqual(find_synchronized_gaps(monthly, tolerance_seconds=60), [])

    def test_research_window_is_ineligible_only_when_it_overlaps_a_gap(self):
        report = {
            "months": {
                "2025_01": {
                    "instruments": {
                        "EURUSD": {
                            "status": "completed_no_findings",
                            "verified": {
                                "earliest_timestamp": "2025-01-03T10:00:00+00:00",
                                "latest_timestamp": "2025-01-03T14:00:00+00:00",
                                "chronological_order": {
                                    "out_of_order_adjacent_pairs": 0,
                                },
                                "time_gaps": {
                                    "intervals": [{
                                        "previous_timestamp": "2025-01-03T11:45:00+00:00",
                                        "next_timestamp": "2025-01-03T12:48:00+00:00",
                                        "seconds": 3780,
                                    }]
                                }
                            }
                        }
                    }
                }
            }
        }

        blocked = assess_research_window(
            report,
            "EURUSD",
            "2025-01-03T11:30:00Z",
            "2025-01-03T13:00:00Z",
        )
        clear_before = assess_research_window(
            report,
            "EURUSD",
            "2025-01-03T10:00:00Z",
            "2025-01-03T11:45:00Z",
        )
        clear_after = assess_research_window(
            report,
            "EURUSD",
            "2025-01-03T12:48:00Z",
            "2025-01-03T13:00:00Z",
        )

        self.assertFalse(blocked["eligible"])
        self.assertEqual(blocked["status"], "ineligible_gap_overlap")
        self.assertEqual(len(blocked["overlapping_gaps"]), 1)
        self.assertTrue(clear_before["eligible"])
        self.assertTrue(clear_after["eligible"])

    def test_research_window_requires_aware_ordered_timestamps(self):
        with self.assertRaises(ValueError):
            assess_research_window(
                {"months": {}},
                "EURUSD",
                "2025-01-03T10:00:00",
                "2025-01-03T11:00:00Z",
            )
        with self.assertRaises(ValueError):
            assess_research_window(
                {"months": {}},
                "EURUSD",
                "2025-01-03T11:00:00Z",
                "2025-01-03T10:00:00Z",
            )

    def test_research_window_fails_closed_for_missing_or_out_of_order_audit(self):
        incomplete = assess_research_window(
            {"months": {}},
            "EURUSD",
            "2025-01-03T10:00:00Z",
            "2025-01-03T11:00:00Z",
        )
        out_of_order = assess_research_window(
            {
                "months": {
                    "2025_01": {
                        "instruments": {
                            "EURUSD": {
                                "status": "completed_with_findings",
                                "verified": {
                                    "earliest_timestamp": "2025-01-03T10:00:00+00:00",
                                    "latest_timestamp": "2025-01-03T14:00:00+00:00",
                                    "chronological_order": {
                                        "out_of_order_adjacent_pairs": 1,
                                    },
                                    "time_gaps": {"intervals": []},
                                },
                            }
                        }
                    }
                }
            },
            "EURUSD",
            "2025-01-03T10:00:00Z",
            "2025-01-03T11:00:00Z",
        )

        self.assertFalse(incomplete["eligible"])
        self.assertFalse(out_of_order["eligible"])
        self.assertIn(
            "out_of_order_source_rows",
            {blocker["type"] for blocker in out_of_order["blockers"]},
        )

    def test_eligibility_cli_returns_nonzero_for_gap_overlap(self):
        report = {
            "months": {
                "2025_01": {
                    "instruments": {
                        "EURUSD": {
                            "status": "completed_no_findings",
                            "verified": {
                                "earliest_timestamp": "2025-01-03T10:00:00+00:00",
                                "latest_timestamp": "2025-01-03T14:00:00+00:00",
                                "chronological_order": {
                                    "out_of_order_adjacent_pairs": 0,
                                },
                                "time_gaps": {
                                    "intervals": [{
                                        "previous_timestamp": "2025-01-03T11:45:00+00:00",
                                        "next_timestamp": "2025-01-03T12:48:00+00:00",
                                        "seconds": 3780,
                                    }]
                                },
                            },
                        }
                    }
                }
            }
        }
        with tempfile.TemporaryDirectory() as directory:
            report_path = Path(directory) / "audit.json"
            report_path.write_text(json.dumps(report), encoding="utf-8")
            arguments = [
                "check_tick_research_eligibility.py",
                str(report_path),
                "--symbol", "EURUSD",
                "--start", "2025-01-03T11:30:00Z",
                "--end", "2025-01-03T13:00:00Z",
            ]
            output = StringIO()
            with patch.object(sys, "argv", arguments), redirect_stdout(output):
                status = eligibility_main()

            arguments = [
                "check_tick_research_eligibility.py",
                str(report_path),
                "--symbol", "EURUSD",
                "--start", "2025-01-03T13:00:00Z",
                "--end", "2025-01-03T14:00:00Z",
            ]
            clear_output = StringIO()
            with patch.object(sys, "argv", arguments), redirect_stdout(clear_output):
                clear_status = eligibility_main()

        self.assertEqual(status, 2)
        self.assertFalse(json.loads(output.getvalue())["eligible"])
        self.assertEqual(clear_status, 0)
        self.assertTrue(json.loads(clear_output.getvalue())["eligible"])


if __name__ == "__main__":
    unittest.main()
