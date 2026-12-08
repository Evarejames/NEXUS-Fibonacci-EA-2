#!/usr/bin/env python3
"""Paired comparison of default-delay and zero-delay tick outcome labels.

This is a sensitivity diagnostic, not a strategy backtest. Rows are paired by
signal timestamp, symbol and direction; mismatched or duplicate candidates fail
closed rather than producing misleading aggregate comparisons.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter
from pathlib import Path
from typing import Any

KEY = ("signal_time_utc", "symbol", "direction")
NUMERIC = ("entry_price", "stop_loss", "take_profit", "risk_price",
           "realized_r", "mfe_r", "mae_r")
CATEGORICAL = ("outcome", "score", "bos", "sweep", "fvg", "sr_confluence")


def load_rows(path: Path) -> dict[tuple[str, str, str], dict[str, str]]:
    rows: dict[tuple[str, str, str], dict[str, str]] = {}
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        required = set(KEY) | set(NUMERIC) | set(CATEGORICAL)
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path}: missing columns: {sorted(missing)}")
        for line, row in enumerate(reader, start=2):
            key = tuple(row[name].strip() for name in KEY)
            if not all(key):
                raise ValueError(f"{path}:{line}: blank candidate key")
            if key in rows:
                raise ValueError(f"{path}:{line}: duplicate candidate key {key}")
            rows[key] = row
    return rows


def finite_number(value: str, field: str, key: tuple[str, ...]) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def summarize(rows: list[dict[str, str]]) -> dict[str, Any]:
    valid_r = [v for row in rows
               if (v := finite_number(row["realized_r"], "realized_r", ())) is not None]
    return {
        "candidates": len(rows),
        "outcomes": dict(sorted(Counter(row["outcome"] for row in rows).items())),
        "scored_realized_r": len(valid_r),
        "total_realized_r": round(sum(valid_r), 6),
        "average_realized_r": round(sum(valid_r) / len(valid_r), 6) if valid_r else None,
    }


def compare(default_path: Path, zero_path: Path, tolerance: float = 1e-10) -> dict[str, Any]:
    default = load_rows(default_path)
    zero = load_rows(zero_path)
    missing_zero = sorted(set(default) - set(zero))
    missing_default = sorted(set(zero) - set(default))
    if missing_zero or missing_default:
        raise ValueError(
            f"candidate sets differ: missing_zero={missing_zero}; "
            f"missing_default={missing_default}"
        )

    paired = []
    field_changes = Counter()
    changed_rows = 0
    outcome_changes = []
    for key in sorted(default):
        a, b = default[key], zero[key]
        changed = []
        for field in CATEGORICAL:
            if a[field] != b[field]:
                changed.append(field)
        for field in NUMERIC:
            av = finite_number(a[field], field, key)
            bv = finite_number(b[field], field, key)
            if av is None or bv is None:
                if a[field] != b[field]:
                    changed.append(field)
            elif not math.isclose(av, bv, rel_tol=0.0, abs_tol=tolerance):
                changed.append(field)
        if changed:
            changed_rows += 1
            field_changes.update(changed)
        if a["outcome"] != b["outcome"]:
            outcome_changes.append({
                "signal_time_utc": key[0], "symbol": key[1],
                "direction": key[2], "default_outcome": a["outcome"],
                "zero_delay_outcome": b["outcome"],
                "default_r": a["realized_r"], "zero_delay_r": b["realized_r"],
            })
        paired.append((key, a, b))

    def groups(index: int, field: str) -> dict[str, Any]:
        result: dict[str, Any] = {}
        labels = sorted({row[index][field] for _, *row in paired})
        for label in labels:
            selected = [row[index] for _, *row in paired if row[index][field] == label]
            result[label] = summarize(selected)
        return result

    return {
        "default_delay_file": str(default_path),
        "zero_delay_file": str(zero_path),
        "paired_candidates": len(paired),
        "rows_with_any_change": changed_rows,
        "changed_fields": dict(sorted(field_changes.items())),
        "outcome_changes": outcome_changes,
        "default_delay": summarize([a for _, a, _ in paired]),
        "zero_delay": summarize([b for _, _, b in paired]),
        "by_symbol_default": groups(0, "symbol"),
        "by_symbol_zero": groups(1, "symbol"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("default_delay_csv", type=Path)
    parser.add_argument("zero_delay_csv", type=Path)
    parser.add_argument("--tolerance", type=float, default=1e-10)
    args = parser.parse_args()
    if args.tolerance < 0:
        parser.error("--tolerance cannot be negative")
    print(json.dumps(compare(args.default_delay_csv, args.zero_delay_csv, args.tolerance),
                     indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
