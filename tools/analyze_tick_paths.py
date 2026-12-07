#!/usr/bin/env python3
"""Reconstruct threshold-crossing order and timeout exits from raw Bid/Ask ticks.

This is a diagnostic of the existing per-candidate labels, not a new strategy
backtest. It uses the recorded entry timestamp, entry price, risk, direction,
and horizon. BUY exits are valued on Bid; SELL exits on Ask.
"""
from __future__ import annotations

import argparse
import csv
import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

RAW_HEADERS = ["Exness", "Symbol", "Timestamp", "Bid", "Ask"]
THRESHOLDS = (0.5, 1.0)


def parse_ts(value: str) -> datetime:
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    result = datetime.fromisoformat(raw)
    if result.tzinfo is None:
        raise ValueError(f"timestamp lacks timezone: {value}")
    return result.astimezone(timezone.utc)


def read_ticks(path: Path, symbol: str, start: datetime, end: datetime):
    """Yield (timestamp, executable-side quote) within inclusive interval."""
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != RAW_HEADERS:
            raise ValueError(f"{path}: expected {RAW_HEADERS}, got {reader.fieldnames}")
        previous = None
        for line_no, row in enumerate(reader, start=2):
            if row["Symbol"].strip().upper() != symbol:
                raise ValueError(f"{path}:{line_no}: unexpected symbol")
            ts = parse_ts(row["Timestamp"])
            bid, ask = float(row["Bid"]), float(row["Ask"])
            if not (math.isfinite(bid) and math.isfinite(ask) and bid > 0 and ask >= bid):
                raise ValueError(f"{path}:{line_no}: invalid Bid/Ask")
            if previous is not None and ts < previous:
                raise ValueError(f"{path}:{line_no}: ticks are not chronological")
            previous = ts
            if ts < start:
                continue
            if ts > end:
                break
            yield ts, bid, ask


def analyze_candidate(row: dict[str, str], raw_path: Path) -> dict[str, object]:
    symbol = row["symbol"].strip().upper()
    direction = row["direction"].strip().upper()
    if direction not in ("BUY", "SELL"):
        raise ValueError(f"invalid direction: {direction}")
    entry_time = parse_ts(row["entry_time_utc"])
    horizon = parse_ts(row["horizon_end_utc"])
    entry = float(row["entry_price"])
    risk = float(row["risk_price"])
    if not math.isfinite(entry) or not math.isfinite(risk) or risk <= 0:
        raise ValueError("entry and positive risk must be finite")

    crossings: dict[str, datetime | None] = {
        "mfe_0_5r_time": None, "mfe_1r_time": None, "mae_minus_0_5r_time": None,
    }
    last_ts = None
    last_quote = None
    max_mfe = 0.0
    min_mae = 0.0
    tick_count = 0
    for ts, bid, ask in read_ticks(raw_path, symbol, entry_time, horizon):
        quote = bid if direction == "BUY" else ask
        excursion = ((quote - entry) if direction == "BUY" else (entry - quote)) / risk
        tick_count += 1
        last_ts, last_quote = ts, quote
        max_mfe = max(max_mfe, excursion)
        min_mae = min(min_mae, excursion)
        if crossings["mfe_0_5r_time"] is None and excursion >= 0.5:
            crossings["mfe_0_5r_time"] = ts
        if crossings["mfe_1r_time"] is None and excursion >= 1.0:
            crossings["mfe_1r_time"] = ts
        if crossings["mae_minus_0_5r_time"] is None and excursion <= -0.5:
            crossings["mae_minus_0_5r_time"] = ts

    def fmt(value):
        return value.isoformat().replace("+00:00", "Z") if value else ""

    favourable = crossings["mfe_0_5r_time"]
    adverse = crossings["mae_minus_0_5r_time"]
    if favourable is None and adverse is None:
        order = "NEITHER_0.5R_THRESHOLD"
    elif favourable is None:
        order = "ADVERSE_FIRST"
    elif adverse is None:
        order = "FAVOURABLE_FIRST"
    elif favourable < adverse:
        order = "FAVOURABLE_FIRST"
    elif adverse < favourable:
        order = "ADVERSE_FIRST"
    else:
        order = "SAME_TIMESTAMP"

    timeout_exit_r = ""
    if row["outcome"] == "TIMEOUT" and last_quote is not None:
        timeout_exit_r = ((last_quote - entry) if direction == "BUY"
                          else (entry - last_quote)) / risk

    return {
        "signal_time_utc": row["signal_time_utc"],
        "symbol": symbol,
        "direction": direction,
        "outcome": row["outcome"],
        "entry_time_utc": row["entry_time_utc"],
        "horizon_end_utc": row["horizon_end_utc"],
        "tick_count": tick_count,
        "mfe_0_5r_time": fmt(crossings["mfe_0_5r_time"]),
        "mfe_1r_time": fmt(crossings["mfe_1r_time"]),
        "mae_minus_0_5r_time": fmt(crossings["mae_minus_0_5r_time"]),
        "threshold_order": order,
        "reconstructed_mfe_r": round(max_mfe, 8),
        "reconstructed_mae_r": round(min_mae, 8),
        "recorded_mfe_r": row["mfe_r"],
        "recorded_mae_r": row["mae_r"],
        "timeout_exit_time_utc": fmt(last_ts) if row["outcome"] == "TIMEOUT" else "",
        "timeout_exit_r": round(timeout_exit_r, 8) if timeout_exit_r != "" else "",
        "recorded_realized_r": row["realized_r"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--month", required=True, help="YYYY_MM")
    parser.add_argument("--raw-dir", type=Path, default=Path("data/raw/exness"))
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    source = args.input or Path(f"data/reports/nexus_tick_outcomes_{args.month}.csv")
    destination = args.output or Path(f"data/reports/nexus_tick_path_diagnostics_{args.month}.csv")
    results = []
    with source.open(newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            if row["outcome"] in ("NO_ENTRY_TICK", "DATA_END_CENSORED", "SAME_QUOTE_AMBIGUOUS"):
                continue
            raw_path = args.raw_dir / f"{row['symbol']}_{args.month}.csv"
            results.append(analyze_candidate(row, raw_path))

    if not results:
        raise SystemExit("No fully observed candidate rows to analyze.")

    destination.parent.mkdir(parents=True, exist_ok=True)
    fields = list(results[0])
    with destination.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(results)

    print(f"Output: {destination}")
    print(f"Candidates analyzed: {len(results)}")
    print("OUTCOME | THRESHOLD ORDER | N")
    counts = Counter((r["outcome"], r["threshold_order"]) for r in results)
    for (outcome, order), count in sorted(counts.items()):
        print(f"{outcome} | {order} | {count}")
    print("\nTIMEOUT EXIT R BY SYMBOL/DIRECTION")
    groups = {}
    for result in results:
        if result["outcome"] == "TIMEOUT" and result["timeout_exit_r"] != "":
            groups.setdefault((result["symbol"], result["direction"]), []).append(
                float(result["timeout_exit_r"])
            )
    for key, values in sorted(groups.items()):
        print(f"{key[0]} | {key[1]} | n={len(values)} | "
              f"mean={sum(values)/len(values):+.4f}R | "
              f"positive={sum(v > 0 for v in values)}/{len(values)}")
    print("\nCompare reconstructed MFE/MAE with recorded values before interpreting.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
