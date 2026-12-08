import csv
import io
import math
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.label_tick_outcomes import Candidate, make_state, result_row, update_state
from tools.replay_exit_policies import (
    POLICIES,
    main,
    replay_symbol,
    verify_baseline,
)


T0 = datetime(2024, 1, 1, tzinfo=timezone.utc)
RAW_HEADERS = ["Exness", "Symbol", "Timestamp", "Bid", "Ask"]


def make_candidate(horizon_seconds=3, direction="BUY"):
    return Candidate(
        T0, T0, T0 + timedelta(seconds=horizon_seconds),
        "EURUSD", direction, 75, 95.0, 105.0, 1.0,
        99.0, 101.0, 0, 1, 0, 0, True,
    )


def timestamp(seconds):
    return (T0 + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


def make_tick(second, bid, ask):
    return {
        "Exness": "test",
        "Symbol": "EURUSD",
        "Timestamp": timestamp(second),
        "Bid": str(bid),
        "Ask": str(ask),
    }


def write_ticks(path, ticks):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=RAW_HEADERS)
        writer.writeheader()
        writer.writerows(ticks)


def baseline_row(candidate, ticks):
    entry_tick = ticks[0]
    state = make_state(
        candidate,
        float(entry_tick["Bid"]),
        float(entry_tick["Ask"]),
        T0,
    )
    for tick in ticks:
        update_state(
            state,
            float(tick["Bid"]),
            float(tick["Ask"]),
            datetime.fromisoformat(tick["Timestamp"].replace("Z", "+00:00")),
        )
        if state.status != "OPEN":
            break
    if state.status == "OPEN":
        result = result_row(state, None, "TIMEOUT")
    else:
        result = result_row(state, state.last_tick_time, state.status)
    return {
        **result,
        "signal_time_utc": timestamp(0),
        "entry_time_utc": timestamp(0),
        "exit_time_utc": result["exit_time_utc"],
        "symbol": "EURUSD",
        "direction": candidate.direction,
        "entry_price": str(state.entry),
        "stop_loss": str(state.stop),
        "take_profit": str(state.target),
        "risk_price": str(state.risk),
        "realized_r": str(result["realized_r"]),
    }


class ReplayExitPoliciesTests(unittest.TestCase):
    def test_baseline_matches_and_alternatives_use_executable_quotes(self):
        candidate = make_candidate()
        ticks = [
            make_tick(0, 100.0, 100.2),
            make_tick(1, 103.0, 103.2),
            make_tick(2, 100.0, 100.2),
            make_tick(3, 100.3, 100.5),
            make_tick(4, 100.4, 100.6),
        ]
        source_baseline = baseline_row(candidate, ticks[:4])

        with tempfile.TemporaryDirectory() as directory:
            raw_path = Path(directory) / "ticks.csv"
            write_ticks(raw_path, ticks)
            results = replay_symbol(
                [candidate],
                {(timestamp(0), "EURUSD", "BUY"): source_baseline},
                raw_path,
            )

        self.assertEqual(len(results), len(POLICIES))
        self.assertEqual(verify_baseline(
            {(timestamp(0), "EURUSD", "BUY"): source_baseline},
            results,
        ), 1)
        by_policy = {row["policy"]: row for row in results}
        self.assertAlmostEqual(float(by_policy["TP_0.5R"]["realized_r"]), 0.5)
        self.assertEqual(by_policy["TP_0.5R"]["exit_time_utc"], timestamp(1))
        self.assertEqual(by_policy["BE_0.5R"]["outcome"], "BREAKEVEN_STOP")
        self.assertEqual(
            by_policy["BE_0.5R"]["breakeven_trigger_time_utc"], timestamp(1)
        )
        self.assertEqual(by_policy["BE_0.5R"]["breakeven_trigger_quote"], 103.0)
        self.assertAlmostEqual(
            by_policy["BE_0.5R"]["breakeven_trigger_r"],
            (103.0 - float(source_baseline["entry_price"]))
            / float(source_baseline["risk_price"]),
        )
        self.assertEqual(
            by_policy["BE_0.5R"]["breakeven_stop_price"],
            float(source_baseline["entry_price"]),
        )
        self.assertAlmostEqual(float(by_policy["BE_0.5R"]["realized_r"]),
                               (100.0 - 100.2) / float(source_baseline["risk_price"]))

    def test_breakeven_threshold_not_reached_keeps_original_stop(self):
        candidate = make_candidate()
        ticks = [
            make_tick(0, 100.0, 100.2),
            make_tick(1, 100.5, 100.7),
            make_tick(2, 94.7, 94.9),
        ]
        source_baseline = baseline_row(candidate, ticks)

        with tempfile.TemporaryDirectory() as directory:
            raw_path = Path(directory) / "ticks.csv"
            write_ticks(raw_path, ticks)
            results = replay_symbol(
                [candidate],
                {(timestamp(0), "EURUSD", "BUY"): source_baseline},
                raw_path,
            )

        be_result = next(row for row in results if row["policy"] == "BE_0.5R")
        self.assertEqual(be_result["outcome"], "STOP")
        self.assertFalse(be_result["breakeven_armed"])
        self.assertEqual(be_result["breakeven_trigger_time_utc"], "")
        self.assertIsNone(be_result["breakeven_stop_price"])

    def test_breakeven_stop_gap_uses_observed_quote(self):
        candidate = make_candidate(horizon_seconds=4)
        ticks = [
            make_tick(0, 100.0, 100.2),
            make_tick(1, 103.0, 103.2),
            make_tick(2, 94.0, 94.2),
            make_tick(3, 94.1, 94.3),
            make_tick(4, 94.2, 94.4),
        ]
        source_baseline = baseline_row(candidate, ticks[:3])

        with tempfile.TemporaryDirectory() as directory:
            raw_path = Path(directory) / "ticks.csv"
            write_ticks(raw_path, ticks)
            results = replay_symbol(
                [candidate],
                {(timestamp(0), "EURUSD", "BUY"): source_baseline},
                raw_path,
            )

        be_result = next(row for row in results if row["policy"] == "BE_0.5R")
        self.assertEqual(be_result["outcome"], "BREAKEVEN_STOP")
        self.assertEqual(be_result["exit_time_utc"], timestamp(2))
        self.assertLess(float(be_result["realized_r"]), -1.0)
        self.assertAlmostEqual(float(be_result["exit_price"]), 94.0)

    def test_sell_breakeven_trigger_uses_ask_after_threshold(self):
        candidate = make_candidate(horizon_seconds=4, direction="SELL")
        ticks = [
            make_tick(0, 100.0, 100.2),
            # Bid suggests the threshold was reached; Ask has not reached it yet.
            make_tick(1, 96.0, 97.6),
            make_tick(2, 95.0, 97.3),
            make_tick(3, 99.9, 100.1),
        ]
        source_baseline = baseline_row(candidate, ticks)

        with tempfile.TemporaryDirectory() as directory:
            raw_path = Path(directory) / "ticks.csv"
            write_ticks(raw_path, ticks)
            results = replay_symbol(
                [candidate],
                {(timestamp(0), "EURUSD", "SELL"): source_baseline},
                raw_path,
            )

        be_result = next(row for row in results if row["policy"] == "BE_0.5R")
        entry = float(source_baseline["entry_price"])
        risk = float(source_baseline["risk_price"])
        self.assertEqual(be_result["outcome"], "BREAKEVEN_STOP")
        self.assertEqual(be_result["breakeven_trigger_time_utc"], timestamp(2))
        self.assertEqual(be_result["breakeven_trigger_quote"], 97.3)
        self.assertAlmostEqual(be_result["breakeven_trigger_r"], (entry - 97.3) / risk)
        self.assertEqual(be_result["breakeven_stop_price"], entry)

    def test_sell_breakeven_gap_uses_ask_not_bid(self):
        candidate = make_candidate(horizon_seconds=4, direction="SELL")
        ticks = [
            make_tick(0, 100.0, 100.2),
            make_tick(1, 96.8, 97.0),
            # Ask gaps above entry while Bid remains below the breakeven stop.
            make_tick(2, 99.9, 100.5),
        ]
        source_baseline = baseline_row(candidate, ticks)

        with tempfile.TemporaryDirectory() as directory:
            raw_path = Path(directory) / "ticks.csv"
            write_ticks(raw_path, ticks)
            results = replay_symbol(
                [candidate],
                {(timestamp(0), "EURUSD", "SELL"): source_baseline},
                raw_path,
            )

        be_result = next(row for row in results if row["policy"] == "BE_0.5R")
        entry = float(source_baseline["entry_price"])
        risk = float(source_baseline["risk_price"])
        self.assertEqual(be_result["outcome"], "BREAKEVEN_STOP")
        self.assertEqual(be_result["exit_time_utc"], timestamp(2))
        self.assertAlmostEqual(float(be_result["exit_price"]), 100.5)
        self.assertAlmostEqual(float(be_result["realized_r"]), (entry - 100.5) / risk)
        self.assertGreater(float(be_result["realized_r"]), -1.0)

    def test_data_end_candidates_are_censored_and_excluded_from_finite_results(self):
        candidate = make_candidate(horizon_seconds=3)
        complete_ticks = [
            make_tick(0, 100.0, 100.2),
            make_tick(1, 100.1, 100.3),
            make_tick(2, 94.7, 94.9),
        ]
        source_baseline = baseline_row(candidate, complete_ticks)
        archive_ticks = complete_ticks[:2]

        with tempfile.TemporaryDirectory() as directory:
            raw_path = Path(directory) / "ticks.csv"
            write_ticks(raw_path, archive_ticks)
            results = replay_symbol(
                [candidate],
                {(timestamp(0), "EURUSD", "BUY"): source_baseline},
                raw_path,
            )

        self.assertEqual(len(results), len(POLICIES))
        self.assertEqual({row["policy"] for row in results}, set(POLICIES))
        self.assertTrue(all(row["outcome"] == "DATA_END_CENSORED" for row in results))
        self.assertTrue(all(math.isnan(float(row["realized_r"])) for row in results))
        completed_results = [
            row for row in results if math.isfinite(float(row["realized_r"]))
        ]
        self.assertEqual(completed_results, [])

    def test_timeout_uses_last_quote_at_or_before_horizon(self):
        candidate = make_candidate(horizon_seconds=2)
        ticks = [
            make_tick(0, 100.0, 100.2),
            make_tick(1, 100.1, 100.3),
            make_tick(2, 100.2, 100.4),
            make_tick(3, 90.0, 90.2),
        ]
        source_baseline = baseline_row(candidate, ticks[:3])

        with tempfile.TemporaryDirectory() as directory:
            raw_path = Path(directory) / "ticks.csv"
            write_ticks(raw_path, ticks)
            results = replay_symbol(
                [candidate],
                {(timestamp(0), "EURUSD", "BUY"): source_baseline},
                raw_path,
            )

        baseline = next(row for row in results if row["policy"] == "BASELINE")
        self.assertEqual(baseline["outcome"], "TIMEOUT")
        self.assertEqual(baseline["exit_time_utc"], timestamp(2))
        self.assertEqual(baseline["timeout_exit_quote"], 100.2)
        self.assertAlmostEqual(
            float(baseline["realized_r"]),
            (100.2 - float(source_baseline["entry_price"]))
            / float(source_baseline["risk_price"]),
        )

    def test_sell_original_stop_uses_ask_at_stop_level(self):
        candidate = make_candidate(horizon_seconds=3, direction="SELL")
        ticks = [
            make_tick(0, 100.0, 100.2),
            # Ask reaches the stop while Bid remains below it.
            make_tick(1, 105.0, 105.2),
        ]
        source_baseline = baseline_row(candidate, ticks)

        with tempfile.TemporaryDirectory() as directory:
            raw_path = Path(directory) / "ticks.csv"
            write_ticks(raw_path, ticks)
            results = replay_symbol(
                [candidate],
                {(timestamp(0), "EURUSD", "SELL"): source_baseline},
                raw_path,
            )

        baseline = next(row for row in results if row["policy"] == "BASELINE")
        entry = float(source_baseline["entry_price"])
        risk = float(source_baseline["risk_price"])
        self.assertEqual(baseline["outcome"], "STOP")
        self.assertAlmostEqual(float(baseline["exit_price"]), 105.2)
        self.assertAlmostEqual(float(baseline["realized_r"]), (entry - 105.2) / risk)

    def test_baseline_mismatch_rejects_alternative_results(self):
        baseline = {
            "signal_time_utc": timestamp(0),
            "symbol": "EURUSD",
            "direction": "BUY",
            "outcome": "TIMEOUT",
            "realized_r": "0.5",
        }
        replay = [{
            "signal_time_utc": timestamp(0),
            "symbol": "EURUSD",
            "direction": "BUY",
            "policy": "BASELINE",
            "outcome": "STOP",
            "realized_r": -1.0,
        }]
        with self.assertRaisesRegex(ValueError, "baseline replay mismatch"):
            verify_baseline(
                {(timestamp(0), "EURUSD", "BUY"): baseline},
                replay,
            )

    def test_baseline_parity_checks_exit_time_and_shared_prices(self):
        key = (timestamp(0), "EURUSD", "BUY")
        baseline = {
            "signal_time_utc": timestamp(0),
            "symbol": "EURUSD",
            "direction": "BUY",
            "outcome": "STOP",
            "realized_r": "-1",
            "exit_time_utc": timestamp(1),
            "exit_price": "95.0",
            "mfe_r": "0.2",
            "mae_r": "-1.0",
        }
        for field, value in (
            ("exit_time_utc", timestamp(2)),
            ("exit_price", 94.9),
            ("mfe_r", 0.3),
            ("mae_r", -0.9),
        ):
            with self.subTest(field=field):
                replay = {
                    **baseline,
                    "policy": "BASELINE",
                    field: value,
                }
                with self.assertRaisesRegex(ValueError, field):
                    verify_baseline({key: baseline}, [replay])

    def test_non_finite_tolerance_is_rejected_by_cli(self):
        for value in ("nan", "inf", "-inf"):
            with self.subTest(value=value):
                stderr = io.StringIO()
                with patch.object(
                    sys, "argv", ["replay_exit_policies.py", "--month", "2024_09",
                                  f"--tolerance={value}"]
                ), self.assertRaises(SystemExit) as exc, unittest.mock.patch(
                    "sys.stderr", stderr
                ):
                    main()
                self.assertEqual(exc.exception.code, 2)
                self.assertIn("finite and non-negative", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
