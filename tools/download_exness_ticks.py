#!/usr/bin/env python3
"""Download and validate monthly Exness tick archives for NEXUS research.

Default is the Standard quote feed, which contains non-zero bid/ask spreads.
Raw_Spread is available only as an explicit comparison dataset; it must not be
used as a realistic spread-cost model because many records can have zero spread.
Downloaded market data is kept locally and is never committed to Git.
"""
from __future__ import annotations

import argparse
import csv
import io
import sys
import urllib.error
import urllib.request
import zipfile
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "raw" / "exness"
EXPECTED = ["Exness", "Symbol", "Timestamp", "Bid", "Ask"]


def months_between(start: str, end: str):
    sy, sm = map(int, start.split("-"))
    ey, em = map(int, end.split("-"))
    if not (1 <= sm <= 12 and 1 <= em <= 12):
        raise ValueError("Months must be between 01 and 12")
    y, m = sy, sm
    while (y, m) <= (ey, em):
        yield y, m
        m += 1
        if m == 13:
            y, m = y + 1, 1


def validate_csv(data: bytes, symbol: str):
    text = io.TextIOWrapper(io.BytesIO(data), encoding="utf-8-sig", newline="")
    reader = csv.DictReader(text)
    if reader.fieldnames != EXPECTED:
        raise ValueError(f"Unexpected CSV columns: {reader.fieldnames!r}")
    count = 0
    zero_spread = 0
    negative_spread = 0
    invalid = 0
    first_ts = last_ts = None
    for row in reader:
        try:
            if row["Symbol"].upper() != symbol:
                invalid += 1
                continue
            ts = datetime.fromisoformat(row["Timestamp"].replace("Z", "+00:00"))
            bid, ask = float(row["Bid"]), float(row["Ask"])
            if bid <= 0 or ask <= 0:
                invalid += 1
                continue
            spread = ask - bid
            if spread == 0:
                zero_spread += 1
            elif spread < 0:
                negative_spread += 1
            first_ts = first_ts or ts.isoformat()
            last_ts = ts.isoformat()
            count += 1
        except (ValueError, TypeError, KeyError):
            invalid += 1
    if count == 0:
        raise ValueError("No valid tick rows found")
    return {
        "ticks": count,
        "zero_spread_pct": round(100 * zero_spread / count, 3),
        "negative_spread_rows": negative_spread,
        "invalid_rows": invalid,
        "first_timestamp": first_ts,
        "last_timestamp": last_ts,
    }


def download(symbol: str, year: int, month: int, variant: str):
    instrument = symbol if variant == "standard" else f"{symbol}_Raw_Spread"
    filename = f"Exness_{instrument}_{year}_{month:02d}.zip"
    url = (
        f"https://ticks.ex2archive.com/ticks/{instrument}/{year}/{month:02d}/"
        f"{filename}"
    )
    OUT.mkdir(parents=True, exist_ok=True)
    zip_path = OUT / filename
    print(f"GET {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "NEXUS-data-research/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=90) as response, zip_path.open("wb") as f:
            while chunk := response.read(1024 * 1024):
                f.write(chunk)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        zip_path.unlink(missing_ok=True)
        raise RuntimeError(f"Download failed for {symbol} {year}-{month:02d}: {exc}") from exc

    try:
        with zipfile.ZipFile(zip_path) as archive:
            csv_names = [n for n in archive.namelist() if n.lower().endswith(".csv")]
            if len(csv_names) != 1:
                raise ValueError(f"Expected exactly one CSV in ZIP, found {csv_names}")
            csv_name = csv_names[0]
            stats = validate_csv(archive.read(csv_name), symbol)
            csv_path = OUT / f"{instrument}_{year}_{month:02d}.csv"
            with archive.open(csv_name) as src, csv_path.open("wb") as dst:
                while chunk := src.read(1024 * 1024):
                    dst.write(chunk)
    except Exception:
        zip_path.unlink(missing_ok=True)
        raise
    print(f"OK {csv_path} | {stats}")
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", nargs="+", choices=["XAUUSD", "EURUSD"],
                        default=["XAUUSD", "EURUSD"])
    parser.add_argument("--start", default="2024-01", help="Inclusive YYYY-MM")
    parser.add_argument("--end", default="2024-01", help="Inclusive YYYY-MM")
    parser.add_argument("--variant", choices=["standard", "raw_spread", "both"],
                        default="standard")
    args = parser.parse_args()
    variants = ["standard", "raw_spread"] if args.variant == "both" else [args.variant]
    failures = 0
    for year, month in months_between(args.start, args.end):
        for symbol in args.symbols:
            for variant in variants:
                try:
                    download(symbol, year, month, variant)
                except Exception as exc:
                    failures += 1
                    print(f"ERROR: {exc}", file=sys.stderr)
    if failures:
        raise SystemExit(f"{failures} download/validation failure(s)")
    print(f"Completed. Local files are under: {OUT}")


if __name__ == "__main__":
    main()
