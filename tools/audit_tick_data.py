#!/usr/bin/env python3
"""Audit Exness monthly bid/ask tick CSVs without modifying the source files.

Uses only the Python standard library. Exact spread percentiles are computed
in memory after streaming each CSV. Duplicate timestamps are counted globally
using a temporary SQLite index. Large time gaps are flagged for review, not
automatically classified as missing data (weekends/session closures are normal).
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sqlite3
import statistics
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = ROOT / "data" / "raw" / "exness"
DEFAULT_OUTPUT = ROOT / "data" / "reports" / "september_2024_tick_audit.json"
EXPECTED_HEADERS = ["Exness", "Symbol", "Timestamp", "Bid", "Ask"]
# Broad plausibility guards, not broker-specific price limits.
PRICE_BOUNDS = {"XAUUSD": (100.0, 10000.0), "EURUSD": (0.5, 2.0)}
GAP_WARNING_SECONDS = 300.0
GAP_SEVERE_SECONDS = 3600.0


def parse_timestamp(raw: str) -> datetime:
    value = raw.strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    dt = datetime.fromisoformat(value)
    # Preserve the source's wall-clock value when no timezone is supplied.
    # Naive timestamps are explicitly reported as timezone-unverified.
    return dt


def percentile(sorted_values: list[float], p: float) -> float | None:
    if not sorted_values:
        return None
    # Linear interpolation, equivalent to the common inclusive percentile.
    pos = (len(sorted_values) - 1) * p
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return sorted_values[lo]
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo)


def decimals_in(raw: str) -> int | None:
    value = raw.strip().lower()
    if "e" in value:
        return None
    if "." not in value:
        return 0
    return len(value.rsplit(".", 1)[1])


def audit_file(path: Path, expected_symbol: str, gap_warning: float,
               gap_severe: float) -> dict[str, Any]:
    result: dict[str, Any] = {
        "file": str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path),
        "instrument": expected_symbol,
        "status": "not_audited",
        "verified": {},
        "issues": [],
        "assumptions_and_limits": [
            "Price plausibility bounds are broad sanity checks, not authoritative broker limits.",
            "A gap above the configured threshold is a review flag; weekends and session closures can explain gaps.",
            "Naive timestamps are not assigned a timezone. Their timezone must be confirmed from source documentation.",
            "Spread percentiles are exact for all rows with valid positive bid/ask values.",
            "Raw CSV files are opened read-only and are never rewritten."
        ],
    }
    if not path.is_file():
        result["status"] = "missing_file"
        result["issues"].append("Input CSV does not exist.")
        return result

    row_count = 0
    valid_price_rows = 0
    invalid_rows = 0
    blank_bid = blank_ask = 0
    nonnumeric_bid = nonnumeric_ask = 0
    nonpositive_prices = 0
    implausible_bid = implausible_ask = 0
    symbol_mismatch = 0
    zero_spread = negative_spread = positive_spread = 0
    out_of_order = 0
    gap_count = severe_gap_count = 0
    max_gap = 0.0
    max_gap_pair: dict[str, str] | None = None
    first_ts: datetime | None = None
    last_ts: datetime | None = None
    min_ts: datetime | None = None
    max_ts: datetime | None = None
    exness_values: Counter[str] = Counter()
    blank_exness = 0
    previous_ts: datetime | None = None
    previous_ts_order: datetime | None = None
    min_ts_order: datetime | None = None
    max_ts_order: datetime | None = None
    timestamp_error_rows = 0
    invalid_price_rows = 0
    nonfinite_price_rows = 0
    timezone_counts: Counter[str] = Counter()
    timestamp_examples: Counter[str] = Counter()
    bid_decimal_counts: Counter[str] = Counter()
    ask_decimal_counts: Counter[str] = Counter()
    spreads: list[float] = []
    duplicate_timestamps = 0
    unique_timestamps = 0
    bounds = PRICE_BOUNDS[expected_symbol]

    # SQLite gives a global duplicate-timestamp count without keeping millions
    # of Python datetime objects in RAM. The temporary database is outside repo.
    with tempfile.TemporaryDirectory(prefix="nexus_tick_audit_") as tmp:
        db_path = Path(tmp) / "timestamps.sqlite3"
        conn = sqlite3.connect(db_path)
        conn.execute("PRAGMA journal_mode=OFF")
        conn.execute("PRAGMA synchronous=OFF")
        conn.execute("CREATE TABLE seen (ts TEXT PRIMARY KEY)")
        try:
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                headers = reader.fieldnames
                result["verified"]["headers"] = headers
                if headers != EXPECTED_HEADERS:
                    result["status"] = "header_error"
                    result["issues"].append(
                        f"Header mismatch. Expected {EXPECTED_HEADERS!r}; found {headers!r}."
                    )
                    return result

                for line_number, row in enumerate(reader, start=2):
                    row_count += 1
                    symbol = (row.get("Symbol") or "").strip().upper()
                    if symbol != expected_symbol:
                        symbol_mismatch += 1
                    raw_exness = (row.get("Exness") or "").strip()
                    if not raw_exness:
                        blank_exness += 1
                    else:
                        exness_values[raw_exness] += 1
                    raw_ts = (row.get("Timestamp") or "").strip()
                    try:
                        ts = parse_timestamp(raw_ts)
                        timestamp_examples[type(ts).__name__ + ("_aware" if ts.tzinfo else "_naive")] += 1
                    except (ValueError, TypeError, OverflowError):
                        invalid_rows += 1
                        timestamp_error_rows += 1
                        result["issues"].append(f"Unparseable timestamp at CSV line {line_number}.")
                        continue

                    if ts.tzinfo is None:
                        timezone_counts["naive_unspecified"] += 1
                    else:
                        timezone_counts[str(ts.tzinfo)] += 1

                    ts_order = (ts.astimezone(timezone.utc).replace(tzinfo=None)
                                if ts.tzinfo is not None else ts)
                    if min_ts_order is None or ts_order < min_ts_order:
                        min_ts, min_ts_order = ts, ts_order
                    if max_ts_order is None or ts_order > max_ts_order:
                        max_ts, max_ts_order = ts, ts_order
                    ts_key = (ts.astimezone(timezone.utc).isoformat(timespec="microseconds")
                              if ts.tzinfo is not None else "NAIVE:" + ts.isoformat(timespec="microseconds"))
                    cur = conn.execute("INSERT OR IGNORE INTO seen(ts) VALUES (?)", (ts_key,))
                    if cur.rowcount == 0:
                        duplicate_timestamps += 1
                    else:
                        unique_timestamps += 1

                    if first_ts is None:
                        first_ts = ts
                    if previous_ts_order is not None:
                        delta = (ts_order - previous_ts_order).total_seconds()
                        if delta < 0:
                            out_of_order += 1
                        elif delta > gap_warning:
                            gap_count += 1
                            if delta > gap_severe:
                                severe_gap_count += 1
                            if delta > max_gap:
                                max_gap = delta
                                max_gap_pair = {
                                    "previous": previous_ts.isoformat(),
                                    "next": ts.isoformat(),
                                    "seconds": delta,
                                }
                    previous_ts = ts
                    previous_ts_order = ts_order
                    last_ts = ts

                    raw_bid = (row.get("Bid") or "").strip()
                    raw_ask = (row.get("Ask") or "").strip()
                    if not raw_bid:
                        blank_bid += 1
                    if not raw_ask:
                        blank_ask += 1
                    bid = ask = None
                    bad_price_row = False
                    try:
                        bid = float(raw_bid)
                    except (ValueError, TypeError):
                        nonnumeric_bid += 1
                        bad_price_row = True
                    try:
                        ask = float(raw_ask)
                    except (ValueError, TypeError):
                        nonnumeric_ask += 1
                        bad_price_row = True
                    if bid is not None and not math.isfinite(bid):
                        nonfinite_price_rows += 1
                        bad_price_row = True
                    if ask is not None and not math.isfinite(ask):
                        nonfinite_price_rows += 1
                        bad_price_row = True
                    if bad_price_row:
                        invalid_rows += 1
                        invalid_price_rows += 1
                        continue
                    if bid <= 0 or ask <= 0:
                        nonpositive_prices += 1
                    if not (bounds[0] <= bid <= bounds[1]):
                        implausible_bid += 1
                    if not (bounds[0] <= ask <= bounds[1]):
                        implausible_ask += 1
                    if symbol != expected_symbol:
                        continue

                    spread = ask - bid
                    spreads.append(spread)
                    if spread == 0:
                        zero_spread += 1
                    elif spread < 0:
                        negative_spread += 1
                    else:
                        positive_spread += 1
                    valid_price_rows += 1
                    bd, ad = decimals_in(raw_bid), decimals_in(raw_ask)
                    if bd is not None:
                        bid_decimal_counts[str(bd)] += 1
                    if ad is not None:
                        ask_decimal_counts[str(ad)] += 1

            conn.commit()
        finally:
            conn.close()

    spreads.sort()
    result["verified"].update({
        "row_count": row_count,
        "valid_bid_ask_rows": valid_price_rows,
        "invalid_rows": invalid_rows,
        "invalid_timestamp_rows": timestamp_error_rows,
        "invalid_price_rows": invalid_price_rows,
        "nonfinite_price_fields": nonfinite_price_rows,
        "symbol_mismatch_rows": symbol_mismatch,
        "earliest_timestamp": min_ts.isoformat() if min_ts else None,
        "latest_timestamp": max_ts.isoformat() if max_ts else None,
        "first_row_timestamp": first_ts.isoformat() if first_ts else None,
        "last_row_timestamp": last_ts.isoformat() if last_ts else None,
        "exness_field": {"blank_rows": blank_exness, "value_counts": dict(exness_values)},
        "timestamp_timezone_counts": dict(timezone_counts),
        "mixed_naive_and_timezone_aware_timestamps": ("naive_unspecified" in timezone_counts and any(k != "naive_unspecified" for k in timezone_counts)),
        "timestamp_type_counts": dict(timestamp_examples),
        "chronological_order": {
            "out_of_order_adjacent_pairs": out_of_order,
            "globally_unique_timestamps": unique_timestamps,
            "duplicate_timestamp_rows": duplicate_timestamps,
        },
        "spread": {
            "unit": "price units (Ask - Bid), not pips",
            "count": len(spreads),
            "minimum": min(spreads) if spreads else None,
            "median": percentile(spreads, 0.50),
            "mean": statistics.fmean(spreads) if spreads else None,
            "p95": percentile(spreads, 0.95),
            "maximum": max(spreads) if spreads else None,
            "zero_spread_rows": zero_spread,
            "negative_spread_rows": negative_spread,
            "positive_spread_rows": positive_spread,
        },
        "missing_and_invalid_prices": {
            "blank_bid": blank_bid,
            "blank_ask": blank_ask,
            "nonnumeric_bid": nonnumeric_bid,
            "nonnumeric_ask": nonnumeric_ask,
            "nonpositive_price_rows": nonpositive_prices,
            "nonfinite_or_unparseable_price_rows_in_invalid_count": invalid_rows,
        },
        "price_plausibility": {
            "broad_bounds_used": {"minimum": bounds[0], "maximum": bounds[1]},
            "bid_outside_bounds": implausible_bid,
            "ask_outside_bounds": implausible_ask,
        },
        "price_decimal_places": {
            "bid": dict(bid_decimal_counts),
            "ask": dict(ask_decimal_counts),
        },
        "time_gaps": {
            "warning_threshold_seconds": gap_warning,
            "severe_threshold_seconds": gap_severe,
            "gaps_above_warning": gap_count,
            "gaps_above_severe": severe_gap_count,
            "largest_gap": max_gap_pair,
        },
    })

    if headers != EXPECTED_HEADERS:
        result["issues"].append("CSV header did not match expected schema.")
    if row_count == 0:
        result["issues"].append("CSV contains no data rows.")
    if result["verified"].get("mixed_naive_and_timezone_aware_timestamps"):
        result["issues"].append("Timestamp column mixes timezone-naive and timezone-aware values; ordering uses UTC for aware values and wall-clock values for naive values.")
    if blank_exness:
        result["issues"].append(f"{blank_exness} rows have a blank Exness field.")
    if invalid_rows:
        result["issues"].append(f"{invalid_rows} rows had invalid timestamps or prices.")
    if symbol_mismatch:
        result["issues"].append(f"{symbol_mismatch} rows have a Symbol value different from {expected_symbol}.")
    if duplicate_timestamps:
        result["issues"].append(f"{duplicate_timestamps} rows repeat a timestamp already seen.")
    if out_of_order:
        result["issues"].append(f"{out_of_order} adjacent timestamp pairs are not chronological.")
    if zero_spread:
        result["issues"].append(f"{zero_spread} rows have zero spread.")
    if negative_spread:
        result["issues"].append(f"{negative_spread} rows have negative spread (Ask < Bid).")
    if blank_bid or blank_ask or nonnumeric_bid or nonnumeric_ask or nonpositive_prices:
        result["issues"].append("Missing, nonnumeric, or nonpositive bid/ask values were detected.")
    if implausible_bid or implausible_ask:
        result["issues"].append("Some prices fall outside broad sanity bounds; inspect source and instrument units.")
    if gap_count:
        result["issues"].append(f"{gap_count} adjacent gaps exceed {gap_warning:g} seconds; inspect session closures and missing data.")
    result["status"] = "completed_with_findings" if result["issues"] else "completed_no_findings"
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--symbols", nargs="+", choices=["XAUUSD", "EURUSD"],
                        default=["XAUUSD", "EURUSD"])
    parser.add_argument("--month", default="2024_09",
                        help="Filename month suffix, e.g. 2024_09")
    parser.add_argument("--gap-warning-seconds", type=float, default=GAP_WARNING_SECONDS)
    parser.add_argument("--gap-severe-seconds", type=float, default=GAP_SEVERE_SECONDS)
    args = parser.parse_args()

    if args.gap_warning_seconds <= 0 or args.gap_severe_seconds < args.gap_warning_seconds:
        parser.error("Gap thresholds must be positive and severe >= warning.")

    report: dict[str, Any] = {
        "report_name": "NEXUS September 2024 Exness tick data quality audit",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "audit_script": "tools/audit_tick_data.py",
        "configuration": {
            "input_directory": str(args.input_dir),
            "month_suffix": args.month,
            "gap_warning_seconds": args.gap_warning_seconds,
            "gap_severe_seconds": args.gap_severe_seconds,
            "expected_headers": EXPECTED_HEADERS,
            "percentile_method": "linear interpolation on sorted valid spreads",
            "duplicate_method": "global exact timestamp-key check using temporary SQLite primary key",
        },
        "instruments": {},
        "overall_status": "completed",
        "limitations": [
            "Audit results describe this downloaded feed and month only; they do not establish another broker's execution conditions.",
            "Broad price bounds are heuristic checks, not authoritative reference prices.",
            "Time-gap flags do not prove missing ticks because scheduled market closures and feed outages can both create gaps.",
            "Timestamp timezone is reported as encoded; no timezone is inferred for naive timestamps.",
        ],
    }

    for symbol in args.symbols:
        path = args.input_dir / f"{symbol}_{args.month}.csv"
        item = audit_file(path, symbol, args.gap_warning_seconds, args.gap_severe_seconds)
        report["instruments"][symbol] = item
        if item["status"] in {"missing_file", "header_error", "not_audited"}:
            report["overall_status"] = "incomplete"
        elif item["status"] == "completed_with_findings" and report["overall_status"] == "completed":
            report["overall_status"] = "completed_with_findings"

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, ensure_ascii=False, allow_nan=False)
        handle.write("\n")

    print(json.dumps({
        "overall_status": report["overall_status"],
        "report_path": str(args.output),
        "instruments": {
            symbol: {
                "status": item["status"],
                "rows": item.get("verified", {}).get("row_count"),
                "valid_bid_ask_rows": item.get("verified", {}).get("valid_bid_ask_rows"),
                "earliest": item.get("verified", {}).get("earliest_timestamp"),
                "latest": item.get("verified", {}).get("latest_timestamp"),
                "issues": item.get("issues", []),
            }
            for symbol, item in report["instruments"].items()
        },
    }, indent=2, ensure_ascii=False))
    return 0 if report["overall_status"] != "incomplete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
