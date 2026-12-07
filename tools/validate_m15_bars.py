#!/usr/bin/env python3
"""Validate NEXUS bid/ask M15 bar CSVs; reports gaps without fabricating bars.

Example:
  python tools/validate_m15_bars.py --month 2024_01
  python tools/validate_m15_bars.py data/processed/m15/XAUUSD_2024_01_M15.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DIR = ROOT / "data" / "processed" / "m15"
REQUIRED = {
    "bar_open_utc", "symbol",
    "bid_open", "bid_high", "bid_low", "bid_close",
    "ask_open", "ask_high", "ask_low", "ask_close",
    "spread_open", "spread_close", "spread_min", "spread_max",
    "tick_count", "first_tick_utc", "last_tick_utc",
}
BAR_SECONDS = 900
EPS = 1e-9


def parse_utc(value: str) -> datetime:
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    result = datetime.fromisoformat(raw)
    if result.tzinfo is None:
        raise ValueError("timestamp has no timezone")
    return result.astimezone(timezone.utc)


def number(row: dict[str, str], key: str) -> float:
    value = float(row[key])
    if not math.isfinite(value):
        raise ValueError(f"{key} is not finite")
    return value


def validate_file(path: Path) -> dict:
    errors: list[str] = []
    rows = 0
    gaps = 0
    previous_bar: datetime | None = None
    expected_symbol: str | None = None
    spread_min = math.inf
    spread_max = -math.inf
    spread_sum = 0.0
    tick_sum = 0
    first_bar = last_bar = None

    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = REQUIRED - set(reader.fieldnames or [])
        if missing:
            raise ValueError("missing columns: " + ", ".join(sorted(missing)))

        for line_no, row in enumerate(reader, start=2):
            rows += 1
            try:
                bar = parse_utc(row["bar_open_utc"])
                first_tick = parse_utc(row["first_tick_utc"])
                last_tick = parse_utc(row["last_tick_utc"])
                symbol = row["symbol"].strip()
                if not symbol:
                    raise ValueError("empty symbol")
                if expected_symbol is None:
                    expected_symbol = symbol
                elif symbol != expected_symbol:
                    raise ValueError(f"symbol changed from {expected_symbol} to {symbol}")

                if bar.timestamp() % BAR_SECONDS != 0:
                    raise ValueError("bar timestamp is not UTC M15-aligned")
                if first_tick < bar or first_tick >= bar.timestamp() + BAR_SECONDS and first_tick.timestamp() >= bar.timestamp() + BAR_SECONDS:
                    raise ValueError("first tick lies outside its M15 interval")
                if last_tick < bar or last_tick >= bar.timestamp() + BAR_SECONDS and last_tick.timestamp() >= bar.timestamp() + BAR_SECONDS:
                    raise ValueError("last tick lies outside its M15 interval")
                if first_tick > last_tick:
                    raise ValueError("first tick is later than last tick")

                prices = {k: number(row, k) for k in (
                    "bid_open", "bid_high", "bid_low", "bid_close",
                    "ask_open", "ask_high", "ask_low", "ask_close",
                )}
                for side in ("bid", "ask"):
                    o, h, l, c = (prices[f"{side}_{x}"] for x in ("open", "high", "low", "close"))
                    if min(o, h, l, c) <= 0:
                        raise ValueError(f"{side} OHLC contains non-positive price")
                    if h + EPS < max(o, c, l) or l - EPS > min(o, c, h):
                        raise ValueError(f"{side} OHLC relationship is invalid")

                # Open and close are synchronous first/last quotes; highs/lows are
                # independent extrema and must not be compared across bid/ask sides.
                if prices["ask_open"] + EPS < prices["bid_open"]:
                    raise ValueError("ask_open is below bid_open")
                if prices["ask_close"] + EPS < prices["bid_close"]:
                    raise ValueError("ask_close is below bid_close")

                so, sc = number(row, "spread_open"), number(row, "spread_close")
                smin, smax = number(row, "spread_min"), number(row, "spread_max")
                if min(so, sc, smin, smax) < -EPS:
                    raise ValueError("negative spread")
                if abs(so - (prices["ask_open"] - prices["bid_open"])) > 1e-7:
                    raise ValueError("spread_open does not match ask_open - bid_open")
                if abs(sc - (prices["ask_close"] - prices["bid_close"])) > 1e-7:
                    raise ValueError("spread_close does not match ask_close - bid_close")
                if smax + EPS < smin:
                    raise ValueError("spread_max is below spread_min")
                if so < smin - EPS or so > smax + EPS or sc < smin - EPS or sc > smax + EPS:
                    raise ValueError("open/close spread outside reported spread range")

                tick_count_float = number(row, "tick_count")
                if tick_count_float < 1 or not tick_count_float.is_integer():
                    raise ValueError("tick_count must be a positive integer")
                tick_count = int(tick_count_float)

                if previous_bar is not None:
                    delta = (bar - previous_bar).total_seconds()
                    if delta <= 0:
                        raise ValueError("bar timestamps are duplicate or out of order")
                    if delta % BAR_SECONDS != 0:
                        raise ValueError("bar timestamps are not separated by whole M15 intervals")
                    gaps += int(delta // BAR_SECONDS) - 1

                previous_bar = bar
                first_bar = first_bar or bar
                last_bar = bar
                spread_min = min(spread_min, smin)
                spread_max = max(spread_max, smax)
                spread_sum += (so + sc) / 2
                tick_sum += tick_count
            except (ValueError, KeyError, OverflowError) as exc:
                errors.append(f"line {line_no}: {exc}")

    if rows == 0:
        errors.append("file contains no data rows")

    return {
        "file": str(path),
        "symbol": expected_symbol,
        "rows": rows,
        "first_bar_utc": first_bar.isoformat().replace("+00:00", "Z") if first_bar else None,
        "last_bar_utc": last_bar.isoformat().replace("+00:00", "Z") if last_bar else None,
        "missing_m15_intervals_between_rows": gaps,
        "total_ticks_in_bars": tick_sum,
        "spread_min_price_units": None if not math.isfinite(spread_min) else spread_min,
        "spread_max_price_units": None if not math.isfinite(spread_max) else spread_max,
        "mean_of_bar_open_close_spreads": spread_sum / rows if rows else None,
        "errors": errors,
        "passed": rows > 0 and not errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", type=Path)
    parser.add_argument("--month", default="2024_01")
    parser.add_argument("--input-dir", type=Path, default=DEFAULT_DIR)
    args = parser.parse_args()

    files = args.files or [
        args.input_dir / f"{symbol}_{args.month}_M15.csv"
        for symbol in ("XAUUSD", "EURUSD")
    ]
    reports = []
    for path in files:
        if not path.exists():
            reports.append({"file": str(path), "passed": False, "errors": ["file not found"]})
            continue
        try:
            reports.append(validate_file(path))
        except (OSError, ValueError) as exc:
            reports.append({"file": str(path), "passed": False, "errors": [str(exc)]})

    print(json.dumps({"validation": "NEXUS M15 structural audit", "files": reports}, indent=2))
    return 0 if reports and all(item["passed"] for item in reports) else 1


if __name__ == "__main__":
    raise SystemExit(main())
