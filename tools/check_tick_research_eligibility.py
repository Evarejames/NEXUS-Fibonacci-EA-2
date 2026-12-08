#!/usr/bin/env python3
"""Check whether an audited UTC observation window overlaps flagged data gaps."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

if __package__:
    from .audit_tick_data import assess_research_window
else:
    from audit_tick_data import assess_research_window


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit_report", type=Path)
    parser.add_argument("--symbol", required=True, choices=["EURUSD", "XAUUSD"])
    parser.add_argument("--start", required=True, help="Timezone-aware ISO-8601 timestamp")
    parser.add_argument("--end", required=True, help="Timezone-aware ISO-8601 timestamp")
    args = parser.parse_args()

    with args.audit_report.open("r", encoding="utf-8") as handle:
        report: dict[str, Any] = json.load(handle)
    result = assess_research_window(
        report,
        args.symbol,
        args.start,
        args.end,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result["eligible"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
