#!/usr/bin/env python3
"""Label NEXUS signal-replay candidates against raw Bid/Ask ticks.

This is an independent, per-candidate first-touch study, not an MT5 broker
backtest. It uses the first raw quote at/after the next observed M15 bar open
as an entry proxy and observes the next eight observed M15 bars. BUY exits
are evaluated on Bid; SELL exits on Ask. No commission, swap, slippage,
broker stop-level, tick-size rounding, portfolio limits or daily risk rules
are modeled. A quote jump across both barriers is marked ambiguous.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw" / "exness"
M15_DIR = ROOT / "data" / "processed" / "m15"
SIGNAL_DIR = ROOT / "data" / "reports"
RAW_HEADERS = ["Exness", "Symbol", "Timestamp", "Bid", "Ask"]
ATR_BUFFER = 0.20
FIB_EXTENSION = 1.618
MINIMUM_RR = 2.0
HORIZON_BARS = 8


def parse_ts(value: str) -> datetime:
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        raise ValueError(f"timestamp lacks timezone: {value}")
    return dt.astimezone(timezone.utc)


@dataclass
class Candidate:
    signal_time: datetime
    entry_time: datetime
    horizon_end: datetime
    symbol: str
    direction: str
    score: int
    swing_low: float
    swing_high: float
    atr: float
    fib_zone_low: float
    fib_zone_high: float
    bos: int
    sweep: int
    fvg: int
    sr_confluence: int
    horizon_complete: bool


@dataclass
class State:
    candidate: Candidate
    entry: float
    stop: float
    target: float
    risk: float
    entry_tick_time: datetime | None
    previous_exit_quote: float
    last_exit_quote: float
    last_tick_time: datetime
    mfe_r: float = 0.0
    mae_r: float = 0.0
    status: str = "OPEN"


def load_m15(path: Path) -> list[tuple[datetime, str]]:
    rows = []
    with path.open(newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            rows.append((parse_ts(row["bar_open_utc"]), row["symbol"]))
    if any(rows[i][0] <= rows[i-1][0] for i in range(1, len(rows))):
        raise ValueError(f"M15 bars are not strictly chronological: {path}")
    return rows


def load_candidates(signal_path: Path, bars_path: Path, entry_delay_seconds: int = 5) -> list[Candidate]:
    bars = load_m15(bars_path)
    index_by_time = {t: i for i, (t, _) in enumerate(bars)}
    candidates = []
    expected_symbol = bars[0][1]
    with signal_path.open(newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            if row["symbol"] != expected_symbol:
                continue
            signal_time = parse_ts(row["signal_time_utc"])
            entry_time = parse_ts(row["entry_quote_time_utc"])
            if signal_time not in index_by_time:
                raise ValueError(f"signal bar {signal_time.isoformat()} absent from {bars_path}")
            signal_index = index_by_time[signal_time]
            if signal_index + 1 >= len(bars):
                continue  # No next observed bar exists to establish an entry proxy.
            horizon_complete = signal_index + HORIZON_BARS < len(bars)
            horizon_index = min(signal_index + HORIZON_BARS, len(bars) - 1)
            expected_entry_bar = bars[signal_index + 1][0]
            if entry_time != expected_entry_bar:
                raise ValueError(
                    f"signal entry bar mismatch for {signal_time}: "
                    f"CSV={entry_time}, M15={expected_entry_bar}"
                )
            horizon_end = bars[horizon_index][0] + timedelta(minutes=15)
            entry_time = expected_entry_bar + timedelta(seconds=entry_delay_seconds)
            candidates.append(Candidate(
                signal_time, entry_time, horizon_end, row["symbol"],
                row["direction"], int(row["score"]),
                float(row["swing_low"]), float(row["swing_high"]),
                float(row["atr"]), float(row["fib_zone_low"]),
                float(row["fib_zone_high"]), int(row["bos"]),
                int(row["sweep"]), int(row["fvg"]),
                int(row["sr_confluence"]), horizon_complete,
            ))
    return sorted(candidates, key=lambda c: c.entry_time)


def make_state(c: Candidate, bid: float, ask: float, ts: datetime) -> State:
    buy = c.direction == "BUY"
    entry = ask if buy else bid
    impulse = c.swing_high - c.swing_low
    if impulse <= 0 or c.atr <= 0:
        raise ValueError(f"invalid impulse/ATR for candidate {c.signal_time}")
    stop = c.swing_low - c.atr * ATR_BUFFER if buy else c.swing_high + c.atr * ATR_BUFFER
    risk = abs(entry - stop)
    if risk <= 0:
        raise ValueError(f"non-positive risk for candidate {c.signal_time}")
    fib_target = (c.swing_low + impulse * FIB_EXTENSION if buy
                  else c.swing_high - impulse * FIB_EXTENSION)
    rr_target = entry + risk * MINIMUM_RR if buy else entry - risk * MINIMUM_RR
    target = max(fib_target, rr_target) if buy else min(fib_target, rr_target)
    if (buy and (stop >= entry or target <= entry)) or (
        not buy and (stop <= entry or target >= entry)
    ):
        raise ValueError(f"invalid trade geometry for candidate {c.signal_time}")
    exit_quote = bid if buy else ask
    return State(c, entry, stop, target, risk, ts, exit_quote, exit_quote, ts)


def update_state(state: State, bid: float, ask: float, ts: datetime) -> None:
    c = state.candidate
    buy = c.direction == "BUY"
    q = bid if buy else ask
    if buy:
        state.mfe_r = max(state.mfe_r, (q - state.entry) / state.risk)
        state.mae_r = min(state.mae_r, (q - state.entry) / state.risk)
        low, high = state.stop, state.target
        stop_hit, target_hit = q <= state.stop, q >= state.target
    else:
        state.mfe_r = max(state.mfe_r, (state.entry - q) / state.risk)
        state.mae_r = min(state.mae_r, (state.entry - q) / state.risk)
        low, high = state.target, state.stop
        stop_hit, target_hit = q >= state.stop, q <= state.target

    prev = state.previous_exit_quote
    crossed_both = (prev < low and q > high) or (prev > high and q < low)
    if crossed_both:
        state.status = "GAP_AMBIGUOUS"
    elif stop_hit and target_hit:
        state.status = "SAME_QUOTE_AMBIGUOUS"
    elif stop_hit:
        state.status = "STOP"
    elif target_hit:
        state.status = "TARGET"
    state.previous_exit_quote = q
    state.last_exit_quote = q
    state.last_tick_time = ts


def result_row(state: State, exit_time: datetime | None, status: str) -> dict[str, Any]:
    c = state.candidate
    buy = c.direction == "BUY"
    exit_quote = state.last_exit_quote
    realized_r = ((exit_quote - state.entry) if buy else
                  (state.entry - exit_quote)) / state.risk
    if status == "TARGET":
        realized_r = ((state.target - state.entry) if buy else
                      (state.entry - state.target)) / state.risk
    elif status == "STOP":
        realized_r = -1.0
    elif status in ("GAP_AMBIGUOUS", "SAME_QUOTE_AMBIGUOUS",
                    "DATA_END_CENSORED", "NO_ENTRY_TICK"):
        realized_r = math.nan
    return {
        "signal_time_utc": c.signal_time.isoformat().replace("+00:00", "Z"),
        "entry_time_utc": (state.entry_tick_time.isoformat().replace("+00:00", "Z")
                           if state.entry_tick_time else ""),
        "exit_time_utc": ("" if status == "NO_ENTRY_TICK" else
                          (exit_time or state.last_tick_time).isoformat().replace("+00:00", "Z")),
        "symbol": c.symbol, "direction": c.direction, "score": c.score,
        "bos": c.bos, "sweep": c.sweep, "fvg": c.fvg,
        "sr_confluence": c.sr_confluence,
        "entry_price": state.entry, "stop_loss": state.stop,
        "take_profit": state.target, "risk_price": state.risk,
        "outcome": status, "realized_r": realized_r,
        "mfe_r": state.mfe_r, "mae_r": state.mae_r,
        "horizon_end_utc": c.horizon_end.isoformat().replace("+00:00", "Z"),
        "notes": "Per-candidate tick first-touch; no fees/slippage/broker rules",
    }


def label_symbol(raw_path: Path, candidates: list[Candidate]) -> list[dict[str, Any]]:
    if not candidates:
        return []
    pending_index = 0
    active: list[State] = []
    output: list[dict[str, Any]] = []
    previous_tick_time: datetime | None = None

    with raw_path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != RAW_HEADERS:
            raise ValueError(f"{raw_path}: expected columns {RAW_HEADERS}, got {reader.fieldnames}")
        for line_no, row in enumerate(reader, start=2):
            if row["Symbol"].strip().upper() != candidates[0].symbol:
                raise ValueError(f"{raw_path}:{line_no}: unexpected symbol")
            ts = parse_ts(row["Timestamp"])
            bid, ask = float(row["Bid"]), float(row["Ask"])
            if not (math.isfinite(bid) and math.isfinite(ask) and bid > 0 and ask >= bid):
                raise ValueError(f"{raw_path}:{line_no}: invalid quote")
            if previous_tick_time is not None and ts < previous_tick_time:
                raise ValueError(f"{raw_path}:{line_no}: ticks not chronological")
            previous_tick_time = ts

            # A candidate enters on the first observed quote at/after its next M15 bar open.
            while pending_index < len(candidates) and candidates[pending_index].entry_time <= ts:
                c = candidates[pending_index]
                if ts > c.horizon_end:
                    dummy = State(c, 0.0, 0.0, 0.0, 1.0, None, 0.0, 0.0, c.entry_time)
                    output.append(result_row(dummy, None, "NO_ENTRY_TICK"))
                else:
                    active.append(make_state(c, bid, ask, ts))
                pending_index += 1

            still_active = []
            for state in active:
                c = state.candidate
                if ts > c.horizon_end:
                    output.append(result_row(state, None,
                                             "TIMEOUT" if c.horizon_complete else "DATA_END_CENSORED"))
                    continue
                update_state(state, bid, ask, ts)
                if state.status != "OPEN":
                    output.append(result_row(state, ts, state.status))
                else:
                    still_active.append(state)
            active = still_active

    # Candidates not reached by the archive or not observed through their full horizon
    # are censored, not silently treated as losses or timeouts.
    for state in active:
        output.append(result_row(state, None, "DATA_END_CENSORED"))
    for c in candidates[pending_index:]:
        dummy = State(c, 0.0, 0.0, 0.0, 1.0, None, 0.0, 0.0, c.entry_time)
        output.append(result_row(dummy, None, "NO_ENTRY_TICK"))
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--month", default="2024_01")
    parser.add_argument("--raw-dir", type=Path, default=RAW_DIR)
    parser.add_argument("--m15-dir", type=Path, default=M15_DIR)
    parser.add_argument("--signal-dir", type=Path, default=SIGNAL_DIR)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--entry-delay-seconds", type=int, default=5,
                        help="Approximate the EA 5-second timer; use 0 for earliest-quote sensitivity")
    args = parser.parse_args()
    if args.entry_delay_seconds < 0:
        parser.error("--entry-delay-seconds cannot be negative")

    all_rows = []
    for symbol in ("XAUUSD", "EURUSD"):
        candidates = load_candidates(
            args.signal_dir / f"nexus_signals_{args.month}.csv",
            args.m15_dir / f"{symbol}_{args.month}_M15.csv",
            entry_delay_seconds=args.entry_delay_seconds,
        )
        candidates = [c for c in candidates if c.symbol == symbol]
        rows = label_symbol(args.raw_dir / f"{symbol}_{args.month}.csv", candidates)
        all_rows.extend(rows)
        counts: dict[str, int] = {}
        for row in rows:
            counts[row["outcome"]] = counts.get(row["outcome"], 0) + 1
        print(f"{symbol}: {len(candidates)} candidates; outcomes={json.dumps(counts, sort_keys=True)}")

    output = args.output or args.signal_dir / f"nexus_tick_outcomes_{args.month}.csv"
    output.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "signal_time_utc", "entry_time_utc", "exit_time_utc", "symbol", "direction", "score",
        "bos", "sweep", "fvg", "sr_confluence", "entry_price", "stop_loss",
        "take_profit", "risk_price", "outcome", "realized_r", "mfe_r",
        "mae_r", "horizon_end_utc", "notes",
    ]
    with output.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(all_rows)
    print(json.dumps({
        "output": str(output), "candidate_count": len(all_rows),
        "entry_delay_seconds": args.entry_delay_seconds,
        "warning": "Research labels only; not broker-realised P/L or an MT5 backtest."
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
