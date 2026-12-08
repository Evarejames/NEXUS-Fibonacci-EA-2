#!/usr/bin/env python3
"""Summarise NEXUS_CandidateLogger CSV output without claiming predictive causality.

Usage:
  python analyze_candidates.py NEXUS_candidates_outcomes.csv
"""
import argparse
import csv
import math
import statistics
from collections import defaultdict
from pathlib import Path

REQUIRED = {
    "event_type", "candidate_id", "symbol", "timeframe", "direction",
    "status", "score", "bos", "liquidity_sweep", "fvg", "sr_confluence",
    "outcome_r", "mfe_r", "mae_r", "tp_touched", "sl_touched",
    "same_bar_tp_sl_ambiguity",
}
FEATURES = ("bos", "liquidity_sweep", "fvg", "sr_confluence")


def number(value):
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def flag(value):
    return str(value).strip().lower() in {"1", "true", "yes"}


def load_rows(path):
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = REQUIRED - set(reader.fieldnames or [])
        if missing:
            raise ValueError("CSV missing columns: " + ", ".join(sorted(missing)))
        candidates, outcomes = {}, {}
        for row in reader:
            cid = row["candidate_id"].strip()
            if not cid:
                continue
            if row["event_type"] == "CANDIDATE":
                if cid in candidates:
                    raise ValueError(f"Duplicate candidate_id: {cid}")
                candidates[cid] = row
            elif row["event_type"] == "OUTCOME_8BAR":
                if cid in outcomes:
                    raise ValueError(f"Duplicate outcome for candidate_id: {cid}")
                outcomes[cid] = row
    return candidates, outcomes


def metrics(records):
    values = [number(r["outcome_r"]) for r in records]
    values = [v for v in values if v is not None]
    if not values:
        return "n=0 (no valid outcomes)"
    wins = sum(v > 0 for v in values)
    return (
        f"n={len(values)}, mean close R={statistics.mean(values):.3f}, "
        f"median={statistics.median(values):.3f}, positive-close rate={wins/len(values):.1%}"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_file", type=Path)
    args = parser.parse_args()
    candidates, outcomes = load_rows(args.csv_file)

    joined = []
    unmatched = 0
    for cid, outcome in outcomes.items():
        candidate = candidates.get(cid)
        if candidate is None:
            unmatched += 1
            continue
        if candidate["status"] != "QUALIFIED":
            continue
        if number(outcome["outcome_r"]) is None:
            continue
        joined.append((candidate, outcome))

    print("NEXUS candidate/outcome report")
    print(f"Candidate rows: {len(candidates)}")
    print(f"Outcome rows: {len(outcomes)}")
    print(f"Outcomes without candidate row: {unmatched}")
    print(f"Qualified candidates with valid 8-bar outcomes: {len(joined)}")
    if not joined:
        print("No completed qualified observations yet. Collect data; do not train a model.")
        return

    records = [o for _, o in joined]
    print("\nOverall")
    print("  " + metrics(records))
    ambiguity = sum(flag(o["same_bar_tp_sl_ambiguity"]) for o in records)
    print(f"  TP/SL both touched during horizon: {ambiguity}/{len(records)} ({ambiguity/len(records):.1%})")
    print(f"  TP touched: {sum(flag(o['tp_touched']) for o in records)}/{len(records)}")
    print(f"  SL touched: {sum(flag(o['sl_touched']) for o in records)}/{len(records)}")

    for field, label in (("BUY", "BUY"), ("SELL", "SELL")):
        subset = [o for c, o in joined if c["direction"].upper() == field]
        print(f"\n{label}: " + metrics(subset))

    print("\nBy symbol/timeframe")
    groups = defaultdict(list)
    for c, o in joined:
        groups[(c["symbol"], c["timeframe"])].append(o)
    for (symbol, timeframe), subset in sorted(groups.items()):
        print(f"  {symbol} {timeframe}: " + metrics(subset))

    print("\nFeature association (descriptive only; not causal proof)")
    for feature in FEATURES:
        present = [o for c, o in joined if flag(c[feature])]
        absent = [o for c, o in joined if not flag(c[feature])]
        print(f"  {feature}: present [{metrics(present)}]; absent [{metrics(absent)}]")

    print("\nScore bands")
    for low, high in ((0, 39), (40, 59), (60, 79), (80, 100)):
        subset = [o for c, o in joined if (number(c["score"]) or -1) >= low
                  and (number(c["score"]) or -1) <= high]
        print(f"  {low}-{high}: " + metrics(subset))

    print("\nInterpretation guardrails")
    print("- outcome_r is the close after eight bars, not realised trade P/L.")
    print("- TP/SL touch flags do not establish which level was reached first.")
    print("- Small samples and overlapping candidate windows can distort comparisons.")
    print("- Feature splits are associations; use time-ordered out-of-sample tests before conclusions.")


if __name__ == "__main__":
    main()
