#!/usr/bin/env python3
"""Reconstruct threshold-crossing order and timeout exits from raw Bid/Ask ticks.

One sequential pass per symbol is used. This diagnoses existing per-candidate
labels; it is not a broker backtest or a strategy change.
"""
from __future__ import annotations

import argparse
import csv
import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

RAW_HEADERS = ["Exness", "Symbol", "Timestamp", "Bid", "Ask"]
SKIP_OUTCOMES = {"NO_ENTRY_TICK", "DATA_END_CENSORED", "SAME_QUOTE_AMBIGUOUS"}


def parse_ts(value: str) -> datetime:
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    result = datetime.fromisoformat(raw)
    if result.tzinfo is None:
        raise ValueError(f"timestamp lacks timezone: {value}")
    return result.astimezone(timezone.utc)


def fmt(value: datetime | None) -> str:
    return value.isoformat().replace("+00:00", "Z") if value else ""


def load_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        rows = [r for r in csv.DictReader(handle) if r["outcome"] not in SKIP_OUTCOMES]
    for row in rows:
        row["_entry_dt"] = parse_ts(row["entry_time_utc"])
        row["_horizon_dt"] = parse_ts(row["horizon_end_utc"])\n        row["_end_dt"] = parse_ts(row["exit_time_utc"])\n        if row["_end_dt"] < row["_entry_dt"]:\n            raise ValueError("recorded exit precedes entry")
        row["_entry"] = float(row["entry_price"])
        row["_risk"] = float(row["risk_price"])
        if not math.isfinite(row["_entry"]) or not math.isfinite(row["_risk"]) or row["_risk"] <= 0:
            raise ValueError("entry and positive risk must be finite")
        row["_direction"] = row["direction"].strip().upper()
        if row["_direction"] not in ("BUY", "SELL"):
            raise ValueError(f"invalid direction: {row['direction']}")
    return rows


def analyze_symbol(rows: list[dict[str, str]], raw_path: Path) -> list[dict[str, object]]:
    rows.sort(key=lambda r: r["_entry_dt"])
    pending = 0
    active: list[dict[str, object]] = []
    completed: list[dict[str, object]] = []
    previous_tick = None

    with raw_path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != RAW_HEADERS:
            raise ValueError(f"{raw_path}: expected {RAW_HEADERS}, got {reader.fieldnames}")
        for line_no, tick in enumerate(reader, start=2):
            symbol = tick["Symbol"].strip().upper()
            if symbol != rows[0]["symbol"].strip().upper():
                raise ValueError(f"{raw_path}:{line_no}: unexpected symbol {symbol}")
            ts = parse_ts(tick["Timestamp"])
            bid, ask = float(tick["Bid"]), float(tick["Ask"])
            if not (math.isfinite(bid) and math.isfinite(ask) and bid > 0 and ask >= bid):
                raise ValueError(f"{raw_path}:{line_no}: invalid Bid/Ask")
            if previous_tick is not None and ts < previous_tick:
                raise ValueError(f"{raw_path}:{line_no}: ticks are not chronological")
            previous_tick = ts

            still_active = []
            for state in active:
                if ts > state["row"]["_end_dt"]:
                    completed.append(finish(state))
                else:
                    still_active.append(state)
            active = still_active

            while pending < len(rows) and rows[pending]["_entry_dt"] <= ts:
                row = rows[pending]
                active.append({
                    "row": row, "mfe": 0.0, "mae": 0.0, "ticks": 0,
                    "last_ts": None, "last_quote": None,
                    "mfe05": None, "mfe1": None, "mae05": None,
                })
                pending += 1

            for state in active:
                row = state["row"]
                quote = bid if row["_direction"] == "BUY" else ask
                move_r = ((quote - row["_entry"]) if row["_direction"] == "BUY"
                          else (row["_entry"] - quote)) / row["_risk"]
                state["ticks"] += 1
                state["last_ts"], state["last_quote"] = ts, quote
                state["mfe"] = max(state["mfe"], move_r)
                state["mae"] = min(state["mae"], move_r)
                if state["mfe05"] is None and move_r >= 0.5:
                    state["mfe05"] = ts
                if state["mfe1"] is None and move_r >= 1.0:
                    state["mfe1"] = ts
                if state["mae05"] is None and move_r <= -0.5:
                    state["mae05"] = ts

            if pending == len(rows) and not active:
                break

    completed.extend(finish(state) for state in active)
    # A pending row indicates the tick archive ended before its entry quote.
    for row in rows[pending:]:
        raise ValueError(f"No tick at/after recorded entry time for {row['signal_time_utc']}")
    return completed


def finish(state: dict[str, object]) -> dict[str, object]:
    row = state["row"]
    if fmt(state["last_ts"]) != row["exit_time_utc"]:
        raise ValueError(
            f"tick coverage mismatch for {row['signal_time_utc']}: "
            f"expected exit {row['exit_time_utc']}, reconstructed {fmt(state['last_ts'])}"
        )
    fav, adv = state["mfe05"], state["mae05"]
    if fav is None and adv is None:
        order = "NEITHER_0.5R_THRESHOLD"
    elif fav is None:
        order = "ADVERSE_FIRST"
    elif adv is None:
        order = "FAVOURABLE_FIRST"
    elif fav < adv:
        order = "FAVOURABLE_FIRST"
    elif adv < fav:
        order = "ADVERSE_FIRST"
    else:
        order = "SAME_TIMESTAMP"

    timeout_r = ""
    if row["outcome"] == "TIMEOUT" and state["last_quote"] is not None:
        timeout_r = (((state["last_quote"] - row["_entry"])
                      if row["_direction"] == "BUY"
                      else (row["_entry"] - state["last_quote"])) / row["_risk"])
    return {
        "signal_time_utc": row["signal_time_utc"],
        "symbol": row["symbol"],
        "direction": row["direction"],
        "outcome": row["outcome"],
        "entry_time_utc": row["entry_time_utc"],
        "horizon_end_utc": row["horizon_end_utc"],
        "tick_count": state["ticks"],
        "mfe_0_5r_time": fmt(fav),
        "mfe_1r_time": fmt(state["mfe1"]),
        "mae_minus_0_5r_time": fmt(adv),
        "threshold_order": order,
        "reconstructed_mfe_r": round(state["mfe"], 8),
        "reconstructed_mae_r": round(state["mae"], 8),
        "recorded_mfe_r": row["mfe_r"],
        "recorded_mae_r": row["mae_r"],
        "mfe_delta_r": round(state["mfe"] - float(row["mfe_r"]), 8),
        "mae_delta_r": round(state["mae"] - float(row["mae_r"]), 8),
        "excursion_reconstruction_match": (
            abs(state["mfe"] - float(row["mfe_r"])) <= 1e-6
            and abs(state["mae"] - float(row["mae_r"])) <= 1e-6
        ),
        "timeout_exit_time_utc": fmt(state["last_ts"]) if row["outcome"] == "TIMEOUT" else "",
        "timeout_exit_r": round(timeout_r, 8) if timeout_r != "" else "",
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
    rows = load_rows(source)
    if not rows:
        raise SystemExit("No fully observed candidate rows to analyze.")

    results = []
    for symbol in sorted({r["symbol"].strip().upper() for r in rows}):
        subset = [r for r in rows if r["symbol"].strip().upper() == symbol]
        raw_path = args.raw_dir / f"{symbol}_{args.month}.csv"
        results.extend(analyze_symbol(subset, raw_path))
    results.sort(key=lambda r: (r["signal_time_utc"], r["symbol"]))

    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(results[0]))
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
    print("\nCheck reconstructed MFE/MAE against recorded values; differences indicate a boundary or data issue.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
