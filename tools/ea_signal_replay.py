#!/usr/bin/env python3
"""Replay NEXUS v1.03 closed-bar signal logic on M15 Bid/Ask CSVs.

This is a signal-parity research tool, NOT an execution backtest. It uses the
next observed bar's first Bid/Ask as an entry proxy because the EA obtains a
live tick after its timer detects a new bar. It does not model broker filters,
fills, volume, commissions, swaps, slippage, position limits or daily risk.
"""
from __future__ import annotations

import argparse
import csv
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DIR = Path("data/processed/m15")


@dataclass
class Bar:
    time: datetime
    symbol: str
    bid_open: float
    bid_high: float
    bid_low: float
    bid_close: float
    ask_open: float
    ask_high: float
    ask_low: float
    ask_close: float
    spread_open: float
    tick_count: int


@dataclass
class Pivot:
    index: int
    price: float


@dataclass
class Signal:
    signal_time_utc: str
    entry_quote_time_utc: str
    symbol: str
    direction: str
    score: int
    fib_zone_low: float
    fib_zone_high: float
    swing_low: float
    swing_high: float
    atr: float
    bos: int
    sweep: int
    fvg: int
    sr_confluence: int
    entry_proxy: float
    stop_loss: float
    take_profit: float


def parse_time(value: str) -> datetime:
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        raise ValueError(f"timestamp lacks timezone: {value}")
    return dt.astimezone(timezone.utc)


def load_bars(path: Path) -> list[Bar]:
    bars = []
    with path.open(newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            bars.append(Bar(
                parse_time(row["bar_open_utc"]), row["symbol"],
                *(float(row[k]) for k in (
                    "bid_open", "bid_high", "bid_low", "bid_close",
                    "ask_open", "ask_high", "ask_low", "ask_close",
                    "spread_open",
                )),
                int(row["tick_count"]),
            ))
    if not bars:
        raise ValueError(f"no bars in {path}")
    if any(bars[i].time <= bars[i-1].time for i in range(1, len(bars))):
        raise ValueError(f"bars are not strictly chronological: {path}")
    return bars


def atr_sma(bars: list[Bar], i: int, period: int = 14) -> float:
    if i < period:
        return 0.0
    total = 0.0
    for k in range(i - period + 1, i + 1):
        prev_close = bars[k - 1].bid_close
        tr = max(
            bars[k].bid_high - bars[k].bid_low,
            abs(bars[k].bid_high - prev_close),
            abs(bars[k].bid_low - prev_close),
        )
        total += tr
    return total / period


def is_pivot(bars: list[Bar], p: int, high: bool,
             left: int = 3, right: int = 3) -> bool:
    if p - left < 0 or p + right >= len(bars):
        return False
    value = bars[p].bid_high if high else bars[p].bid_low
    for j in range(p - left, p):
        other = bars[j].bid_high if high else bars[j].bid_low
        if (high and value <= other) or (not high and value >= other):
            return False
    for j in range(p + 1, p + right + 1):
        other = bars[j].bid_high if high else bars[j].bid_low
        if (high and value <= other) or (not high and value >= other):
            return False
    return True


def confirmed_pivots(bars: list[Bar], end: int, high: bool,
                     left: int = 3, right: int = 3) -> list[Pivot]:
    # At bar end, only pivots with all right-side confirmation bars available
    # may be used. No future bars are read.
    pivots = []
    for p in range(left, end - right + 1):
        if is_pivot(bars[:end + 1], p, high, left, right):
            pivots.append(Pivot(p, bars[p].bid_high if high else bars[p].bid_low))
    return pivots


def engulfing(bars: list[Bar], i: int, bullish: bool) -> bool:
    prev, cur = bars[i-1], bars[i]
    if bullish:
        return (
            prev.bid_close < prev.bid_open and cur.bid_close > cur.bid_open
            and max(cur.bid_open, cur.bid_close) >= max(prev.bid_open, prev.bid_close)
            and min(cur.bid_open, cur.bid_close) <= min(prev.bid_open, prev.bid_close)
        )
    return (
        prev.bid_close > prev.bid_open and cur.bid_close < cur.bid_open
        and max(cur.bid_open, cur.bid_close) >= max(prev.bid_open, prev.bid_close)
        and min(cur.bid_open, cur.bid_close) <= min(prev.bid_open, prev.bid_close)
    )


def rejection(bar: Bar, bullish: bool, wick_body_ratio: float = 1.5) -> bool:
    body = abs(bar.bid_close - bar.bid_open)
    wick = (min(bar.bid_open, bar.bid_close) - bar.bid_low if bullish
            else bar.bid_high - max(bar.bid_open, bar.bid_close))
    span = bar.bid_high - bar.bid_low
    if body <= 0 or span <= 0:
        return False
    if bullish:
        return (bar.bid_close > bar.bid_open and wick >= body * wick_body_ratio
                and bar.bid_close >= bar.bid_low + span * 0.60)
    return (bar.bid_close < bar.bid_open and wick >= body * wick_body_ratio
            and bar.bid_close <= bar.bid_low + span * 0.40)


def replay_symbol(bars: list[Bar], min_score: int = 70, lookback: int = 250,
                  left: int = 3, right: int = 3, atr_period: int = 14,
                  atr_buffer: float = 0.20, fib_shallow: float = 0.500,
                  fib_deep: float = 0.618, fib_extension: float = 1.618,
                  minimum_rr: float = 2.0) -> list[Signal]:
    signals = []
    # Signal is evaluated on each fully closed bar; next observed bar is the
    # first available quote proxy for the EA's post-new-bar live tick.
    for i in range(max(left + right + atr_period + 5, 10), len(bars) - 1):
        start = max(0, i - lookback + 1)
        window = bars[start:i + 1]
        # Work in local coordinates to match the EA's bounded CopyRates window.
        hi = confirmed_pivots(window, len(window) - 1, True, left, right)
        lo = confirmed_pivots(window, len(window) - 1, False, left, right)
        if len(hi) < 2 or len(lo) < 2:
            continue
        high1, high2 = hi[-1], hi[-2]
        low1, low2 = lo[-1], lo[-2]
        bullish = high1.price > high2.price and low1.price > low2.price
        bearish = high1.price < high2.price and low1.price < low2.price
        if not (bullish or bearish):
            continue

        if bullish:
            anchors = [p for p in lo if p.index > high1.index]
            if not anchors:
                continue
            swing_low, swing_high = anchors[-1].price, high1.price
        else:
            anchors = [p for p in hi if p.index > low1.index]
            if not anchors:
                continue
            swing_high, swing_low = anchors[-1].price, low1.price

        impulse = swing_high - swing_low
        if impulse <= 0:
            continue
        if bullish:
            z1 = swing_high - impulse * fib_shallow
            z2 = swing_high - impulse * fib_deep
        else:
            z1 = swing_low + impulse * fib_shallow
            z2 = swing_low + impulse * fib_deep
        zone_low, zone_high = min(z1, z2), max(z1, z2)
        bar = bars[i]
        touched = bar.bid_low <= zone_high and bar.bid_high >= zone_low
        if not touched:
            continue

        confirmation = engulfing(bars, i, bullish) or rejection(bar, bullish)
        if bullish and bar.bid_close < zone_low:
            confirmation = False
        if bearish and bar.bid_close > zone_high:
            confirmation = False
        if not confirmation:
            continue

        atr = atr_sma(bars, i, atr_period)
        if atr <= 0:
            continue
        bos = bar.bid_close > high1.price if bullish else bar.bid_close < low1.price
        sweep = (bar.bid_low < low1.price and bar.bid_close > low1.price) if bullish else (
            bar.bid_high > high1.price and bar.bid_close < high1.price
        )
        fvg = (bar.bid_low > bars[i-2].bid_high if bullish else
               bar.bid_high < bars[i-2].bid_low)
        sr = abs(bar.bid_close - (low1.price if bullish else high1.price)) <= atr * 0.25
        score = 25 + 20 + 20 + 10*bos + 10*sweep + 10*fvg + 5*sr
        if score < min_score:
            continue

        next_bar = bars[i+1]
        entry = next_bar.ask_open if bullish else next_bar.bid_open
        sl = swing_low - atr * atr_buffer if bullish else swing_high + atr * atr_buffer
        risk = abs(entry - sl)
        fib_tp = (swing_low + impulse * fib_extension if bullish else
                  swing_high - impulse * fib_extension)
        rr_tp = entry + risk * minimum_rr if bullish else entry - risk * minimum_rr
        tp = max(fib_tp, rr_tp) if bullish else min(fib_tp, rr_tp)
        if (bullish and (sl >= entry or tp <= entry)) or (
            bearish and (sl <= entry or tp >= entry)
        ):
            continue
        signals.append(Signal(
            bar.time.isoformat().replace("+00:00", "Z"),
            next_bar.time.isoformat().replace("+00:00", "Z"),
            bar.symbol, "BUY" if bullish else "SELL", score,
            zone_low, zone_high, swing_low, swing_high, atr,
            int(bos), int(sweep), int(fvg), int(sr), entry, sl, tp,
        ))
    return signals


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--month", default="2024_01")
    parser.add_argument("--input-dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--min-score", type=int, default=70)
    args = parser.parse_args()
    paths = [args.input_dir / f"{s}_{args.month}_M15.csv" for s in ("XAUUSD", "EURUSD")]
    all_signals = []
    for path in paths:
        bars = load_bars(path)
        signals = replay_symbol(bars, min_score=args.min_score)
        all_signals.extend(signals)
        print(f"{bars[0].symbol}: {len(bars)} bars; {len(signals)} qualified signals")
    output = args.output or Path(f"data/reports/nexus_signals_{args.month}.csv")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(asdict(all_signals[0]).keys()) if all_signals else [
            "signal_time_utc", "entry_quote_time_utc", "symbol", "direction", "score",
            "fib_zone_low", "fib_zone_high", "swing_low", "swing_high", "atr",
            "bos", "sweep", "fvg", "sr_confluence", "entry_proxy", "stop_loss", "take_profit"
        ])
        writer.writeheader()
        for signal in all_signals:
            writer.writerow(asdict(signal))
    print(json.dumps({
        "output": str(output),
        "signals": len(all_signals),
        "warning": "Signal replay only; not an execution backtest or profitability result."
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
