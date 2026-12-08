#!/usr/bin/env python3
"""Audit Exness monthly bid/ask tick CSVs without modifying the source files.

Uses only the Python standard library. Exact spread percentiles are computed
in memory after streaming each CSV. Timestamp collisions and exact repeated
records are reported separately. Large time gaps are flagged for review, not
automatically classified as missing data or scheduled closures.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sqlite3
import statistics
import tempfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = ROOT / "data" / "raw" / "exness"
EXPECTED_HEADERS = ["Exness", "Symbol", "Timestamp", "Bid", "Ask"]
# Broad plausibility guards, not broker-specific price limits.
PRICE_BOUNDS = {"XAUUSD": (100.0, 10000.0), "EURUSD": (0.5, 2.0)}
GAP_WARNING_SECONDS = 300.0
GAP_SEVERE_SECONDS = 3600.0
SYNCHRONIZED_GAP_TOLERANCE_SECONDS = 60.0
SESSION_WINDOWS = {
    "Asia_Tokyo": (ZoneInfo("Asia/Tokyo"), 9, 18),
    "Europe_London": (ZoneInfo("Europe/London"), 8, 17),
    "NorthAmerica_NewYork": (ZoneInfo("America/New_York"), 8, 17),
}


def session_names(ts: datetime) -> list[str]:
    if ts.tzinfo is None:
        return ["Timezone_Unspecified"]

    active = []
    for name, (zone, start_hour, end_hour) in SESSION_WINDOWS.items():
        local_time = ts.astimezone(zone).timetz().replace(tzinfo=None)
        if start_hour <= local_time.hour < end_hour:
            active.append(name)
    return active or ["Outside_named_sessions"]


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


def timestamp_key(ts: datetime) -> str:
    if ts.tzinfo is not None:
        return ts.astimezone(timezone.utc).isoformat(timespec="microseconds")
    return "NAIVE:" + ts.isoformat(timespec="microseconds")


def quote_signature(raw_bid: str, raw_ask: str) -> tuple[str, float | str, float | str]:
    try:
        bid, ask = float(raw_bid), float(raw_ask)
    except (ValueError, TypeError):
        return "raw", raw_bid, raw_ask
    if math.isfinite(bid) and math.isfinite(ask):
        return "numeric", bid, ask
    return "raw", raw_bid, raw_ask


def aware_utc(raw_timestamp: str) -> datetime | None:
    ts = parse_timestamp(raw_timestamp)
    if ts.tzinfo is None:
        return None
    return ts.astimezone(timezone.utc)


def find_synchronized_gaps(
    month_report: dict[str, Any],
    tolerance_seconds: float = SYNCHRONIZED_GAP_TOLERANCE_SECONDS,
) -> list[dict[str, Any]]:
    """Find temporally aligned EURUSD/XAUUSD gaps without inferring their cause."""
    intervals_by_symbol: dict[str, list[tuple[datetime, datetime, dict[str, Any]]]] = {}
    instruments = month_report.get("instruments", {})
    for symbol in ("EURUSD", "XAUUSD"):
        intervals_by_symbol[symbol] = []
        item = instruments.get(symbol, {})
        intervals = item.get("verified", {}).get("time_gaps", {}).get("intervals", [])
        for interval in intervals:
            start = aware_utc(interval["previous_timestamp"])
            end = aware_utc(interval["next_timestamp"])
            if start is not None and end is not None and end > start:
                intervals_by_symbol[symbol].append((start, end, interval))

    candidates: list[tuple[float, int, int, datetime, datetime]] = []
    for eurusd_index, (eurusd_start, eurusd_end, _) in enumerate(
        intervals_by_symbol["EURUSD"]
    ):
        for xauusd_index, (xauusd_start, xauusd_end, _) in enumerate(
            intervals_by_symbol["XAUUSD"]
        ):
            start_difference = abs((eurusd_start - xauusd_start).total_seconds())
            end_difference = abs((eurusd_end - xauusd_end).total_seconds())
            shared_start = max(eurusd_start, xauusd_start)
            shared_end = min(eurusd_end, xauusd_end)
            if (
                start_difference <= tolerance_seconds
                and end_difference <= tolerance_seconds
                and shared_start < shared_end
            ):
                candidates.append((
                    start_difference + end_difference,
                    eurusd_index,
                    xauusd_index,
                    shared_start,
                    shared_end,
                ))

    matched_eurusd: set[int] = set()
    matched_xauusd: set[int] = set()
    synchronized: list[dict[str, Any]] = []
    for _, eurusd_index, xauusd_index, shared_start, shared_end in sorted(candidates):
        if eurusd_index in matched_eurusd or xauusd_index in matched_xauusd:
            continue
        matched_eurusd.add(eurusd_index)
        matched_xauusd.add(xauusd_index)
        eurusd_interval = intervals_by_symbol["EURUSD"][eurusd_index][2]
        xauusd_interval = intervals_by_symbol["XAUUSD"][xauusd_index][2]
        synchronized.append({
            "classification": "synchronized_candidate",
            "interpretation": (
                "Time-aligned gaps are candidates for a shared interruption; "
                "this does not establish cause or a scheduled closure."
            ),
            "tolerance_seconds": tolerance_seconds,
            "symbols": ["EURUSD", "XAUUSD"],
            "shared_interval": {
                "start": shared_start.isoformat(),
                "end": shared_end.isoformat(),
                "seconds": (shared_end - shared_start).total_seconds(),
            },
            "instrument_gaps": {
                "EURUSD": eurusd_interval,
                "XAUUSD": xauusd_interval,
            },
        })
    return sorted(
        synchronized,
        key=lambda item: item["shared_interval"]["start"],
    )


def _window_months(start: datetime, end: datetime) -> list[str]:
    month_start = datetime(start.year, start.month, 1, tzinfo=timezone.utc)
    months = []
    while month_start < end:
        months.append(month_start.strftime("%Y_%m"))
        if month_start.month == 12:
            month_start = month_start.replace(year=month_start.year + 1, month=1)
        else:
            month_start = month_start.replace(month=month_start.month + 1)
    return months


def assess_research_window(
    report: dict[str, Any],
    symbol: str,
    start_timestamp: str,
    end_timestamp: str,
) -> dict[str, Any]:
    """Fail closed when an audited UTC window is incomplete or overlaps a gap."""
    if symbol not in {"EURUSD", "XAUUSD"}:
        raise ValueError("symbol must be EURUSD or XAUUSD")
    start = aware_utc(start_timestamp)
    end = aware_utc(end_timestamp)
    if start is None or end is None:
        raise ValueError("Research-window timestamps must include an explicit timezone.")
    if end <= start:
        raise ValueError("Research-window end must be later than start.")

    months = report.get("months", {})
    blockers: list[dict[str, Any]] = []
    overlapping_gaps: list[dict[str, Any]] = []
    for month in _window_months(start, end):
        month_report = months.get(month)
        item = month_report.get("instruments", {}).get(symbol) if month_report else None
        if item is None or item.get("status") not in {
            "completed_no_findings",
            "completed_with_findings",
        }:
            blockers.append({
                "type": "incomplete_audit_coverage",
                "month": month,
                "reason": "No completed audit is available for this instrument/month.",
            })
            continue

        verified = item.get("verified", {})
        if verified.get("mixed_naive_and_timezone_aware_timestamps"):
            blockers.append({
                "type": "mixed_timestamp_timezones",
                "month": month,
                "reason": "The audited month mixes timezone-aware and timezone-naive timestamps.",
            })
        earliest = verified.get("earliest_timestamp")
        latest = verified.get("latest_timestamp")
        coverage_start = aware_utc(earliest) if earliest else None
        coverage_end = aware_utc(latest) if latest else None
        month_start = datetime.strptime(month, "%Y_%m").replace(tzinfo=timezone.utc)
        if month_start.month == 12:
            next_month_start = month_start.replace(
                year=month_start.year + 1,
                month=1,
            )
        else:
            next_month_start = month_start.replace(month=month_start.month + 1)
        requested_month_start = max(start, month_start)
        requested_month_end = min(end, next_month_start)
        if coverage_start is None or coverage_end is None:
            blockers.append({
                "type": "unresolved_observed_coverage",
                "month": month,
                "reason": "The month has no timezone-aware first/last quote timestamps.",
            })
        elif (
            requested_month_start < coverage_start
            or requested_month_end > coverage_end
        ):
            blockers.append({
                "type": "outside_observed_coverage",
                "month": month,
                "observed_start": coverage_start.isoformat(),
                "observed_end": coverage_end.isoformat(),
                "reason": "The requested window extends beyond the month's observed timestamp range.",
            })

        chronology = verified.get("chronological_order")
        if (
            chronology is None
            or "out_of_order_adjacent_pairs" not in chronology
        ):
            blockers.append({
                "type": "missing_chronology_metrics",
                "month": month,
                "reason": "The audit report does not include chronology metrics.",
            })
        elif chronology["out_of_order_adjacent_pairs"] > 0:
            blockers.append({
                "type": "out_of_order_source_rows",
                "month": month,
                "count": chronology["out_of_order_adjacent_pairs"],
                "reason": "Source row ordering is not chronological.",
            })

        gap_report = verified.get("time_gaps")
        if gap_report is None or "intervals" not in gap_report:
            blockers.append({
                "type": "missing_gap_metrics",
                "month": month,
                "reason": "The audit report does not include gap intervals.",
            })
            intervals = []
        else:
            intervals = gap_report["intervals"]
        for interval in intervals:
            gap_start = aware_utc(interval["previous_timestamp"])
            gap_end = aware_utc(interval["next_timestamp"])
            if gap_start is None or gap_end is None:
                blockers.append({
                    "type": "timezone_unresolved_gap",
                    "month": month,
                    "gap": interval,
                    "reason": "A flagged gap has timezone-naive timestamps.",
                })
                continue
            if start < gap_end and gap_start < end:
                overlapping_gaps.append({
                    "month": month,
                    "classification": "unclassified",
                    "gap": interval,
                })

    if overlapping_gaps:
        blockers.append({
            "type": "flagged_gap_overlap",
            "count": len(overlapping_gaps),
            "reason": "The requested observation window overlaps one or more flagged gaps.",
        })
    eligible = not blockers
    status = "eligible_observed_window" if eligible else (
        "ineligible_gap_overlap"
        if overlapping_gaps and len(blockers) == 1
        else "ineligible_incomplete_or_uncertain"
    )
    return {
        "symbol": symbol,
        "window_utc": {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "interval_convention": "half-open [start, end)",
        },
        "eligible": eligible,
        "status": status,
        "overlapping_gaps": overlapping_gaps,
        "blockers": blockers,
        "interpretation": (
            "Eligibility means the requested window is covered by completed "
            "audit months and does not overlap flagged gaps; it does not prove "
            "archive completeness, provenance, or broker execution conditions."
        ),
    }


def build_human_summary(report: dict[str, Any], json_path: Path) -> str:
    rows = [
        "# Tick-data audit summary",
        "",
        f"- Generated UTC: {report.get('generated_utc', 'unknown')}",
        f"- Overall status: {report.get('overall_status', 'unknown')}",
        f"- JSON report: `{json_path}`",
        "- Source CSV records are not modified; no market-closure inference is made.",
        "",
        "## Monthly coverage and findings",
        "",
        "| Month | Instrument | Status | Rows | Earliest (UTC/source) | Latest (UTC/source) "
        "| Duplicate timestamps | Same-quote collisions | Changed-quote collisions "
        "| Exact repeated records | Gaps > warning |",
        "|---|---|---:|---:|---|---|---:|---:|---:|---:|---:|",
    ]
    missing_count = 0
    schema_error_count = 0
    for month, month_report in sorted(report.get("months", {}).items()):
        instruments = month_report.get("instruments", {})
        for symbol, item in sorted(instruments.items()):
            if item.get("status") == "missing_file":
                missing_count += 1
            elif item.get("status") == "header_error":
                schema_error_count += 1
            verified = item.get("verified", {})
            chronology = verified.get("chronological_order", {})
            rows.append(
                "| {month} | {symbol} | {status} | {count} | {first} | {last} "
                "| {duplicates} | {same} | {changed} | {exact} | {gaps} |".format(
                    month=month,
                    symbol=symbol,
                    status=item.get("status", "unknown"),
                    count=verified.get("row_count", "-"),
                    first=verified.get("earliest_timestamp") or "-",
                    last=verified.get("latest_timestamp") or "-",
                    duplicates=chronology.get("duplicate_timestamp_rows", "-"),
                    same=chronology.get("same_timestamp_same_quote_rows", "-"),
                    changed=chronology.get("same_timestamp_different_quote_rows", "-"),
                    exact=chronology.get("exact_repeated_record_rows", "-"),
                    gaps=verified.get("time_gaps", {}).get("gaps_above_warning", "-"),
                )
            )
    tolerance = report.get("configuration", {}).get(
        "synchronized_gap_tolerance_seconds",
        SYNCHRONIZED_GAP_TOLERANCE_SECONDS,
    )
    rows.extend([
        "",
        f"- Missing files: {missing_count}",
        f"- Inconsistent schemas: {schema_error_count}",
        "",
        f"## Synchronized-gap candidates ({tolerance:g}s boundary tolerance)",
        "",
    ])
    synchronized_count = 0
    for month, month_report in sorted(report.get("months", {}).items()):
        for gap in month_report.get("synchronized_gaps", []):
            synchronized_count += 1
            interval = gap["shared_interval"]
            rows.append(
                f"- {month}: `{interval['start']}` to `{interval['end']}` "
                f"({interval['seconds']:.3f}s); candidate only, cause unverified."
            )
    if synchronized_count == 0:
        rows.append("- None detected at the configured matching tolerance.")
    rows.extend([
        "",
        "A synchronized candidate is not proof of a shared outage. Individual "
        "gaps remain unclassified unless independent evidence supports a cause.",
        "Research windows overlapping flagged gaps must be censored with "
        "`tools/check_tick_research_eligibility.py` before analysis.",
        "",
    ])
    return "\n".join(rows)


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
            "Spread percentiles are exact for positive, non-crossed bid/ask rows; zero spreads remain included.",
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
    previous_line_number: int | None = None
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
    session_spreads: dict[str, list[float]] = {}
    session_counts: Counter[str] = Counter()
    unchanged_quotes = 0
    invalid_quote_rows = 0
    crossed_quote_rows = 0
    previous_quote: tuple[float, float] | None = None
    previous_quote_ts_key: str | None = None
    active_dates: set[str] = set()
    gap_intervals: list[dict[str, Any]] = []
    duplicate_timestamps = 0
    unique_timestamps = 0
    timestamp_rows = 0
    adjacent_duplicate_timestamps = 0
    previous_ts_key: str | None = None
    first_timestamp_quote_signature: tuple[str, float | str, float | str] | None = None
    timestamp_record_signatures: set[tuple[str | None, ...]] = set()
    same_timestamp_same_quote_rows = 0
    same_timestamp_different_quote_rows = 0
    exact_repeated_record_rows = 0
    bounds = PRICE_BOUNDS[expected_symbol]

    # Ordered files can count exact duplicates from adjacent timestamps. Use a
    # temporary SQLite index only if out-of-order rows require a global check.
    with tempfile.TemporaryDirectory(prefix="nexus_tick_audit_") as tmp:
        db_path = Path(tmp) / "timestamps.sqlite3"
        conn = sqlite3.connect(db_path)
        conn.execute("PRAGMA journal_mode=OFF")
        conn.execute("PRAGMA synchronous=OFF")
        conn.execute("CREATE TABLE seen (ts TEXT PRIMARY KEY)")
        conn.execute("CREATE TABLE seen_records (signature TEXT PRIMARY KEY)")
        conn.execute("CREATE TABLE timestamp_quotes (ts TEXT PRIMARY KEY, quote TEXT)")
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
                    ts_key = timestamp_key(ts)
                    raw_bid = (row.get("Bid") or "").strip()
                    raw_ask = (row.get("Ask") or "").strip()
                    row_signature = tuple(row.get(header) for header in headers)
                    timestamp_rows += 1
                    if ts_key == previous_ts_key:
                        adjacent_duplicate_timestamps += 1
                        row_quote_signature = quote_signature(raw_bid, raw_ask)
                        if row_signature in timestamp_record_signatures:
                            exact_repeated_record_rows += 1
                        if row_quote_signature == first_timestamp_quote_signature:
                            same_timestamp_same_quote_rows += 1
                        else:
                            same_timestamp_different_quote_rows += 1
                        timestamp_record_signatures.add(row_signature)
                    else:
                        row_quote_signature = quote_signature(raw_bid, raw_ask)
                        timestamp_record_signatures = {row_signature}
                        first_timestamp_quote_signature = row_quote_signature
                    previous_ts_key = ts_key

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
                            days_spanned = (ts_order.date() - previous_ts_order.date()).days
                            crosses_weekend = days_spanned >= 6 or any(
                                (previous_ts_order.date() + timedelta(days=offset)).weekday() >= 5
                                for offset in range(days_spanned + 1)
                            )
                            gap_intervals.append({
                                "previous_line": previous_line_number,
                                "next_line": line_number,
                                "previous_timestamp": previous_ts.isoformat(),
                                "next_timestamp": ts.isoformat(),
                                "seconds": delta,
                                "crosses_weekend": crosses_weekend,
                                "classification": "unclassified",
                            })
                    previous_ts = ts
                    previous_ts_order = ts_order
                    previous_line_number = line_number
                    last_ts = ts
                    active_dates.add(ts_order.date().isoformat())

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
                        invalid_quote_rows += 1
                        continue
                    if bid <= 0 or ask <= 0:
                        nonpositive_prices += 1
                        invalid_quote_rows += 1
                    if not (bounds[0] <= bid <= bounds[1]):
                        implausible_bid += 1
                    if not (bounds[0] <= ask <= bounds[1]):
                        implausible_ask += 1
                    if symbol != expected_symbol or bid <= 0 or ask <= 0:
                        continue

                    spread = ask - bid
                    if spread < 0:
                        negative_spread += 1
                        crossed_quote_rows += 1
                        invalid_quote_rows += 1
                        continue

                    spreads.append(spread)
                    if spread == 0:
                        zero_spread += 1
                    else:
                        positive_spread += 1
                    valid_price_rows += 1
                    quote = (bid, ask)
                    if quote == previous_quote and ts_key != previous_quote_ts_key:
                        unchanged_quotes += 1
                    previous_quote = quote
                    previous_quote_ts_key = ts_key
                    for session in session_names(ts):
                        session_counts[session] += 1
                        session_spreads.setdefault(session, []).append(spread)
                    bd, ad = decimals_in(raw_bid), decimals_in(raw_ask)
                    if bd is not None:
                        bid_decimal_counts[str(bd)] += 1
                    if ad is not None:
                        ask_decimal_counts[str(ad)] += 1

            if out_of_order:
                duplicate_timestamps = 0
                unique_timestamps = 0
                same_timestamp_same_quote_rows = 0
                same_timestamp_different_quote_rows = 0
                exact_repeated_record_rows = 0
                with path.open("r", encoding="utf-8-sig", newline="") as handle:
                    reader = csv.DictReader(handle)
                    for row in reader:
                        try:
                            ts = parse_timestamp((row.get("Timestamp") or "").strip())
                        except (ValueError, TypeError, OverflowError):
                            continue
                        ts_key = timestamp_key(ts)
                        cur = conn.execute("INSERT OR IGNORE INTO seen(ts) VALUES (?)", (ts_key,))
                        if cur.rowcount == 0:
                            duplicate_timestamps += 1
                        else:
                            unique_timestamps += 1
                        signature = json.dumps(
                            [row.get(header) for header in headers],
                            ensure_ascii=False,
                            separators=(",", ":"),
                        )
                        record_cur = conn.execute(
                            "INSERT OR IGNORE INTO seen_records(signature) VALUES (?)",
                            (signature,),
                        )
                        if record_cur.rowcount == 0:
                            exact_repeated_record_rows += 1
                        quote_sig = json.dumps(quote_signature(
                            (row.get("Bid") or "").strip(),
                            (row.get("Ask") or "").strip(),
                        ), ensure_ascii=False, separators=(",", ":"))
                        prior = conn.execute(
                            "SELECT quote FROM timestamp_quotes WHERE ts = ?",
                            (ts_key,),
                        ).fetchone()
                        if prior is None:
                            conn.execute(
                                "INSERT INTO timestamp_quotes(ts, quote) VALUES (?, ?)",
                                (ts_key, quote_sig),
                            )
                        else:
                            if prior[0] == quote_sig:
                                same_timestamp_same_quote_rows += 1
                            else:
                                same_timestamp_different_quote_rows += 1
            else:
                duplicate_timestamps = adjacent_duplicate_timestamps
                unique_timestamps = timestamp_rows - duplicate_timestamps

            conn.commit()
        finally:
            conn.close()

    spreads.sort()
    for session_values in session_spreads.values():
        session_values.sort()
    p999 = percentile(spreads, 0.999)
    session_summaries = {}
    for session, values in sorted(session_spreads.items()):
        session_summaries[session] = {
            "tick_count": session_counts[session],
            "spread_count": len(values),
            "spread_percentiles": {
                "p50": percentile(values, 0.50),
                "p90": percentile(values, 0.90),
                "p95": percentile(values, 0.95),
                "p99": percentile(values, 0.99),
                "p99_9": percentile(values, 0.999),
                "maximum": max(values),
            },
        }
    result["verified"].update({
        "row_count": row_count,
        "valid_bid_ask_rows": valid_price_rows,
        "invalid_rows": invalid_rows,
        "invalid_quote_rows": invalid_quote_rows,
        "crossed_quote_rows": crossed_quote_rows,
        "invalid_timestamp_rows": timestamp_error_rows,
        "invalid_price_rows": invalid_price_rows,
        "nonfinite_price_fields": nonfinite_price_rows,
        "symbol_mismatch_rows": symbol_mismatch,
        "earliest_timestamp": min_ts.isoformat() if min_ts else None,
        "latest_timestamp": max_ts.isoformat() if max_ts else None,
        "first_row_timestamp": first_ts.isoformat() if first_ts else None,
        "last_row_timestamp": last_ts.isoformat() if last_ts else None,
        "active_utc_dates": sorted(active_dates),
        "active_utc_date_count": len(active_dates),
        "unchanged_consecutive_valid_quotes": unchanged_quotes,
        "unchanged_consecutive_valid_quotes_definition": (
            "Consecutive valid Bid/Ask pairs that are equal at distinct timestamp keys; "
            "same-timestamp collisions are reported separately."
        ),
        "exness_field": {"blank_rows": blank_exness, "value_counts": dict(exness_values)},
        "timestamp_timezone_counts": dict(timezone_counts),
        "mixed_naive_and_timezone_aware_timestamps": ("naive_unspecified" in timezone_counts and any(k != "naive_unspecified" for k in timezone_counts)),
        "timestamp_type_counts": dict(timestamp_examples),
        "chronological_order": {
            "out_of_order_adjacent_pairs": out_of_order,
            "globally_unique_timestamps": unique_timestamps,
            "duplicate_timestamp_rows": duplicate_timestamps,
            "same_timestamp_same_quote_rows": same_timestamp_same_quote_rows,
            "same_timestamp_different_quote_rows": same_timestamp_different_quote_rows,
            "exact_repeated_record_rows": exact_repeated_record_rows,
            "timestamp_collision_comparison": (
                "Each repeated timestamp row is compared with the first row "
                "at that timestamp in source order using normalized finite Bid/Ask "
                "values, or raw values when either is invalid."
            ),
            "exact_record_comparison": (
                "For rows with valid timestamps, all expected CSV field values must match "
                "exactly; the first occurrence is not included in the repeated-record count."
            ),
        },
        "spread": {
            "unit": "price units (Ask - Bid), not pips",
            "count": len(spreads),
            "minimum": min(spreads) if spreads else None,
            "median": percentile(spreads, 0.50),
            "mean": statistics.fmean(spreads) if spreads else None,
            "p90": percentile(spreads, 0.90),
            "p95": percentile(spreads, 0.95),
            "p99": percentile(spreads, 0.99),
            "p99_9": p999,
            "wide_spread_definition": "spread strictly greater than the exact file-level p99.9",
            "wide_spread_rows": sum(value > p999 for value in spreads) if p999 is not None else 0,
            "maximum": max(spreads) if spreads else None,
            "zero_spread_rows": zero_spread,
            "negative_spread_rows": negative_spread,
            "positive_spread_rows": positive_spread,
        },
        "session_spreads": {
            "classification": (
                "Local-time windows: Tokyo 09:00-18:00, London 08:00-17:00, "
                "New York 08:00-17:00. Sessions may overlap; DST is applied "
                "using the IANA timezone database."
            ),
            "windows_overlap": True,
            "sessions": session_summaries,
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
            "intervals": gap_intervals,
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
        result["issues"].append(
            f"{duplicate_timestamps} rows repeat a timestamp already seen "
            f"({same_timestamp_same_quote_rows} same-quote and "
            f"{same_timestamp_different_quote_rows} changed-quote collisions; "
            f"{exact_repeated_record_rows} exact repeated records)."
        )
    if out_of_order:
        result["issues"].append(f"{out_of_order} adjacent timestamp pairs are not chronological.")
    if zero_spread:
        result["issues"].append(f"{zero_spread} rows have zero spread.")
    if negative_spread:
        result["issues"].append(f"{negative_spread} rows have negative spread (Ask < Bid).")
    if invalid_quote_rows:
        result["issues"].append(f"{invalid_quote_rows} rows have nonpositive or crossed quotes.")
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
    parser.add_argument("--output", type=Path)
    parser.add_argument("--summary-output", type=Path)
    parser.add_argument("--symbols", nargs="+", choices=["XAUUSD", "EURUSD"],
                        default=["XAUUSD", "EURUSD"])
    parser.add_argument("--month",
                        help="Filename month suffix, e.g. 2024_09")
    parser.add_argument("--year", type=int,
                        help="Audit all 12 months in a symbol-directory archive, e.g. 2025")
    parser.add_argument("--gap-warning-seconds", type=float, default=GAP_WARNING_SECONDS)
    parser.add_argument("--gap-severe-seconds", type=float, default=GAP_SEVERE_SECONDS)
    args = parser.parse_args()

    if args.gap_warning_seconds <= 0 or args.gap_severe_seconds < args.gap_warning_seconds:
        parser.error("Gap thresholds must be positive and severe >= warning.")

    if args.year is not None and args.month is not None:
        parser.error("Use either --year or --month, not both.")
    if args.year is None and args.month is None:
        args.month = "2024_09"
    if args.year is not None and not 1 <= args.year <= 9999:
        parser.error("--year must be between 1 and 9999.")
    if args.month is not None:
        try:
            datetime.strptime(args.month, "%Y_%m")
        except ValueError:
            parser.error("--month must be in YYYY_MM format with a valid month.")

    report: dict[str, Any] = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "audit_script": "tools/audit_tick_data.py",
        "configuration": {
            "input_directory": str(args.input_dir),
            "year": args.year,
            "month_suffix": args.month,
            "gap_warning_seconds": args.gap_warning_seconds,
            "gap_severe_seconds": args.gap_severe_seconds,
            "synchronized_gap_tolerance_seconds": SYNCHRONIZED_GAP_TOLERANCE_SECONDS,
            "expected_headers": EXPECTED_HEADERS,
            "percentile_method": "linear interpolation on sorted valid spreads",
            "duplicate_method": (
                "Timestamp collisions are separated by normalized Bid/Ask quote; "
                "exact repeated valid-timestamp rows compare all source CSV fields."
            ),
            "synchronized_gap_method": (
                "EURUSD and XAUUSD gaps are candidates when both start and end "
                "within the configured tolerance and their intervals overlap."
            ),
            "wide_spread_definition": "exact file-level p99.9; rows strictly above the threshold",
        },
        "overall_status": "completed",
        "limitations": [
            "The third-party Exness-labelled archive is not verified against an authenticated Exness account export.",
            "Audit results describe the downloaded feed and do not establish broker execution conditions.",
            "Broad price bounds are heuristic checks, not authoritative symbol specifications.",
            "Time-gap flags do not prove missing ticks; scheduled closures and feed outages can both create gaps.",
            "Synchronized gaps indicate temporal alignment only; no gap is classified as a market closure without independent evidence.",
            "Research-window eligibility blocks overlapping flagged gaps and incomplete audit coverage; it does not prove completeness or provenance.",
            "Session windows are conventional local-time windows, may overlap, and do not represent official OTC trading hours.",
            "Timestamp timezone is reported as encoded; no timezone is inferred for naive timestamps. Synchronized-gap matching requires timezone-aware timestamps.",
            "The CSV does not supply tick flags, volume, account identity, or server identity.",
        ],
    }

    months = [args.month] if args.year is None else [
        f"{args.year}_{month:02d}" for month in range(1, 13)
    ]
    report["months"] = {}
    for month in months:
        month_report: dict[str, Any] = {"instruments": {}}
        for symbol in args.symbols:
            filename = f"{symbol}_{month}.csv"
            nested_path = args.input_dir / symbol / filename
            flat_path = args.input_dir / filename
            path = nested_path if nested_path.is_file() or args.year is not None else flat_path
            item = audit_file(path, symbol, args.gap_warning_seconds, args.gap_severe_seconds)
            month_report["instruments"][symbol] = item
            if item["status"] in {"missing_file", "header_error", "not_audited"}:
                report["overall_status"] = "incomplete"
            elif item["status"] == "completed_with_findings" and report["overall_status"] == "completed":
                report["overall_status"] = "completed_with_findings"
        month_report["synchronized_gaps"] = find_synchronized_gaps(
            month_report,
            SYNCHRONIZED_GAP_TOLERANCE_SECONDS,
        )
        report["months"][month] = month_report

    if args.output is None:
        if args.year is None:
            report_month = datetime.strptime(args.month, "%Y_%m")
            month_slug = report_month.strftime("%B").lower() + "_" + report_month.strftime("%Y")
            args.output = ROOT / "data" / "reports" / f"{month_slug}_tick_audit.json"
        else:
            args.output = ROOT / "data" / "reports" / f"{args.year}_exness_labelled_tick_audit.json"

    summary_path = args.summary_output or args.output.with_name(
        f"{args.output.stem}_summary.md"
    )
    if summary_path.resolve() == args.output.resolve():
        parser.error("--summary-output must differ from --output.")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, ensure_ascii=False, allow_nan=False)
        handle.write("\n")

    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(
        build_human_summary(report, args.output),
        encoding="utf-8",
    )
    print(f"JSON report: {args.output}")
    print(f"Human-readable summary: {summary_path}")
    return 0 if report["overall_status"] != "incomplete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
