#!/usr/bin/env python3
"""Build UTC-aligned M15 bid/ask OHLC bars from ordered Exness tick CSVs.

Raw tick files are read-only. Repeated timestamps are retained in input order.
No bars are fabricated for intervals with no ticks. Outputs are research data,
not MT5 broker history or proof of executable fills.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = ROOT / "data" / "raw" / "exness"
DEFAULT_OUTPUT = ROOT / "data" / "processed" / "m15"
EXPECTED_HEADERS = ["Exness", "Symbol", "Timestamp", "Bid", "Ask"]
BAR_SECONDS = 15 * 60


def parse_ts(value: str) -> datetime:
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        raise ValueError("Naive timestamp: UTC alignment cannot be proven")
    return dt.astimezone(timezone.utc)


def bar_start(ts: datetime) -> datetime:
    epoch = int(ts.timestamp())
    floored = epoch - (epoch % BAR_SECONDS)
    return datetime.fromtimestamp(floored, tz=timezone.utc)


def update_ohlc(bar: dict[str, Any], side: str, price: float) -> None:
    bar[f"{side}_high"] = max(bar[f"{side}_high"], price)
    bar[f"{side}_low"] = min(bar[f"{side}_low"], price)
    bar[f"{side}_close"] = price


def finish_bar(bar: dict[str, Any]) -> dict[str, Any]:
    return {
        "bar_open_utc": bar["bar_open_utc"],
        "symbol": bar["symbol"],
        "bid_open": bar["bid_open"],
        "bid_high": bar["bid_high"],
        "bid_low": bar["bid_low"],
        "bid_close": bar["bid_close"],
        "ask_open": bar["ask_open"],
        "ask_high": bar["ask_high"],
        "ask_low": bar["ask_low"],
        "ask_close": bar["ask_close"],
        "spread_open": bar["ask_open"] - bar["bid_open"],
        "spread_close": bar["ask_close"] - bar["bid_close"],
        "spread_min": bar["spread_min"],
        "spread_max": bar["spread_max"],
        "tick_count": bar["tick_count"],
        "first_tick_utc": bar["first_tick_utc"],
        "last_tick_utc": bar["last_tick_utc"],
    }


def convert_file(source: Path, destination: Path, symbol: str) -> dict[str, Any]:
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp_destination = destination.with_suffix(destination.suffix + ".tmp")
    headers = [
        "bar_open_utc", "symbol",
        "bid_open", "bid_high", "bid_low", "bid_close",
        "ask_open", "ask_high", "ask_low", "ask_close",
        "spread_open", "spread_close", "spread_min", "spread_max",
        "tick_count", "first_tick_utc", "last_tick_utc",
    ]
    rows = 0
    bars = 0
    repeated_adjacent_timestamps = 0
    backwards_transitions = 0
    previous_ts: datetime | None = None
    current: dict[str, Any] | None = None
    first_bar = last_bar = None
    zero_spread_ticks = negative_spread_ticks = 0
    spread_sum = 0.0
    spread_min = math.inf
    spread_max = -math.inf
    gap_count_15m = 0
    previous_bar_start: datetime | None = None
    current_bar_start: datetime | None = None

    with source.open("r", encoding="utf-8-sig", newline="") as src, \
         tmp_destination.open("w", encoding="utf-8", newline="") as dst:
        reader = csv.DictReader(src)
        if reader.fieldnames != EXPECTED_HEADERS:
            raise ValueError(f"{source}: expected headers {EXPECTED_HEADERS}, got {reader.fieldnames}")
        writer = csv.DictWriter(dst, fieldnames=headers)
        writer.writeheader()

        for line_no, row in enumerate(reader, start=2):
            rows += 1
            if (row.get("Symbol") or "").strip().upper() != symbol:
                raise ValueError(f"{source}:{line_no}: unexpected symbol")
            ts = parse_ts(row.get("Timestamp") or "")
            bid = float(row.get("Bid") or "")
            ask = float(row.get("Ask") or "")
            if not (math.isfinite(bid) and math.isfinite(ask) and bid > 0 and ask > 0):
                raise ValueError(f"{source}:{line_no}: invalid bid/ask")
            if ask < bid:
                raise ValueError(f"{source}:{line_no}: negative spread")
            if previous_ts is not None:
                if ts < previous_ts:
                    backwards_transitions += 1
                    raise ValueError(f"{source}:{line_no}: input is not chronological")
                if ts == previous_ts:
                    repeated_adjacent_timestamps += 1
            previous_ts = ts

            spread = ask - bid
            spread_sum += spread
            spread_min = min(spread_min, spread)
            spread_max = max(spread_max, spread)
            if spread == 0:
                zero_spread_ticks += 1
            if spread < 0:
                negative_spread_ticks += 1

            start = bar_start(ts)
            if current is None or start != current_bar_start:
                if current is not None:
                    completed = finish_bar(current)
                    writer.writerow(completed)
                    bars += 1
                    previous_bar_start = current_bar_start
                if previous_bar_start is not None:
                    elapsed = (start - previous_bar_start).total_seconds()
                    if elapsed > BAR_SECONDS:
                        gap_count_15m += int(elapsed // BAR_SECONDS) - 1
                current_bar_start = start
                current = {
                    "bar_open_utc": start.isoformat().replace("+00:00", "Z"),
                    "symbol": symbol,
                    "bid_open": bid, "bid_high": bid, "bid_low": bid, "bid_close": bid,
                    "ask_open": ask, "ask_high": ask, "ask_low": ask, "ask_close": ask,
                    "spread_min": spread, "spread_max": spread,
                    "tick_count": 0,
                    "first_tick_utc": ts.isoformat().replace("+00:00", "Z"),
                    "last_tick_utc": ts.isoformat().replace("+00:00", "Z"),
                }
                if first_bar is None:
                    first_bar = current["bar_open_utc"]
            else:
                update_ohlc(current, "bid", bid)
                update_ohlc(current, "ask", ask)
                current["spread_min"] = min(current["spread_min"], spread)
                current["spread_max"] = max(current["spread_max"], spread)
                current["last_tick_utc"] = ts.isoformat().replace("+00:00", "Z")
            current["tick_count"] += 1

        if current is not None:
            writer.writerow(finish_bar(current))
            bars += 1
            last_bar = current["bar_open_utc"]

    if rows == 0:
        tmp_destination.unlink(missing_ok=True)
        raise ValueError(f"{source}: no tick records")
    tmp_destination.replace(destination)
    return {
        "source": str(source.relative_to(ROOT)) if source.is_relative_to(ROOT) else str(source),
        "output": str(destination.relative_to(ROOT)) if destination.is_relative_to(ROOT) else str(destination),
        "symbol": symbol,
        "input_tick_rows": rows,
        "output_m15_bars": bars,
        "first_bar_open_utc": first_bar,
        "last_bar_open_utc": last_bar or (current["bar_open_utc"] if current else None),
        "repeated_adjacent_timestamps_retained": repeated_adjacent_timestamps,
        "backwards_timestamp_transitions": backwards_transitions,
        "missing_15m_intervals_between_observed_bars": gap_count_15m,
        "tick_spread_summary_price_units": {
            "mean": spread_sum / rows,
            "minimum": spread_min,
            "maximum": spread_max,
            "zero_spread_ticks": zero_spread_ticks,
            "negative_spread_ticks": negative_spread_ticks,
        },
        "method": "UTC 15-minute floor; first/last observed quote open/close; independent bid and ask OHLC; no synthetic empty bars",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--month", default="2024_09")
    parser.add_argument("--symbols", nargs="+", choices=["XAUUSD", "EURUSD"],
                        default=["XAUUSD", "EURUSD"])
    args = parser.parse_args()

    report: dict[str, Any] = {
        "report_name": f"NEXUS {args.month.replace('_', '-')} M15 tick aggregation",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "timezone": "UTC",
        "bar_interval_minutes": 15,
        "instruments": {},
        "limitations": [
            "Only intervals containing ticks are emitted; missing intervals are not filled.",
            "Repeated timestamps are retained in original input order.",
            "Bid and ask OHLC are quote aggregates, not trade OHLC or broker fills.",
            "This conversion does not apply commission, slippage, swaps, or broker-specific execution rules.",
        ],
    }
    for symbol in args.symbols:
        source = args.input_dir / f"{symbol}_{args.month}.csv"
        destination = args.output_dir / f"{symbol}_{args.month}_M15.csv"
        report["instruments"][symbol] = convert_file(source, destination, symbol)

    report_path = args.output_dir / f"m15_build_{args.month}.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with report_path.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, ensure_ascii=False, allow_nan=False)
        handle.write("\n")
    print(json.dumps({
        "report": str(report_path),
        "instruments": {
            symbol: {
                "input_ticks": item["input_tick_rows"],
                "m15_bars": item["output_m15_bars"],
                "first": item["first_bar_open_utc"],
                "last": item["last_bar_open_utc"],
                "missing_15m_intervals": item["missing_15m_intervals_between_observed_bars"],
            } for symbol, item in report["instruments"].items()
        }
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
