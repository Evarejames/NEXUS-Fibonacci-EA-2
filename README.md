# NEXUS Fibonacci EA

MT5 Expert Advisor with a signal-only default. The configured analysis timeframe defaults to **M15**. Live trading is disabled by default.

## Candidate and outcome logger (new)

The EA now writes an append-only event CSV named `NEXUS_candidates_outcomes.csv` to the MT5 **Common\Files** directory.

- A `CANDIDATE` row is written after a closed-candle Fibonacci-zone confirmation has been scored. Both qualified signals and signals rejected by the minimum score are recorded.
- Candidate rows include symbol, timeframe, direction, score, BOS, liquidity sweep, FVG, support/resistance confluence, Fibonacci zone, preview entry, stop, target and ATR.
- Each qualified candidate is followed by an `OUTCOME_8BAR` row after eight subsequent closed bars. It records the horizon close in R, maximum favourable excursion (MFE) in R, maximum adverse excursion (MAE) in R, and whether the original TP and SL prices were touched during the observation window. If saved state is absent for an unfinished qualified candidate, the logger writes `OUTCOME_INTERRUPTED` instead of fabricating an eight-bar result. An unreadable state file is reported and requires investigation.
- If both TP and SL are touched anywhere in the eight-bar window, `same_bar_tp_sl_ambiguity` is set. This logger does not infer which level was hit first. The outcome close is an eight-bar mark-to-market observation, not a simulated broker fill.

### Where to find the CSV

In MT5: **File → Open Data Folder** opens the terminal data folder. The logger uses the shared Common Files location; open the terminal's Common folder and then `Files/NEXUS_candidates_outcomes.csv`. The Common folder is typically one level above the terminal's data folder.

### Data interpretation and limitations

- The logger observes signals only after the EA has enough history and a confirmed structure, Fibonacci-zone touch, and candle confirmation. It does not yet record every early rejection such as missing structure, no retracement, spread filter or daily risk block.
- Candidate entry is the current Ask for BUY or Bid for SELL at logging time. It is a reference quote, not a guaranteed fill.
- Eight-bar outcomes are based on subsequent closed bars. On common OTC MT5 symbols, chart bars are generally Bid-based; therefore BUY excursions are closer to the executable exit side, while SELL excursion and TP/SL-touch calculations can be optimistic because Ask-side highs/lows are not reconstructed by this logger. Do not use SELL logger outcomes as executable P/L. The independent tick-based simulator must use Bid and Ask separately. Neither side's logger statistics establish execution order, slippage, commissions, swaps or realised P/L.
- Pending observations are persisted in the companion `NEXUS_candidates_outcomes.csv.pending.csv` file and restored on EA initialization. Outcome updates run for every monitored symbol even when new entries are blocked by daily risk limits or existing positions. Keep the event CSV and pending-state file together; missing state or a recovery window that no longer contains the last processed bar marks unfinished qualified rows interrupted rather than assigning a late eight-bar result. An unreadable state file is reported and requires investigation.
- Both files are append-only. Back up or rename both before a new experiment to avoid mixing runs.
- Do not train a model on this dataset until sufficient samples exist and time-ordered, symbol-separated out-of-sample validation has been performed.

## CSV analysis

After collecting completed outcomes, run the included standard-library report:

```bash
python tools/analyze_candidates.py NEXUS_candidates_outcomes.csv
```

The report joins candidate and outcome rows by candidate ID, separates BUY/SELL, groups by symbol/timeframe, and compares descriptive outcome statistics across BOS, sweep, FVG, S/R and score bands. It does not establish causality or calculate broker-realised P/L. Do not draw conclusions from small samples or overlapping observation windows.
## Installation and test procedure

1. Copy `NEXUS_Fibonacci_EA_v1.03.mq5` and `NEXUS_CandidateLogger.mqh` into the same MT5 `MQL5/Experts` folder.
2. Open the EA in MetaEditor and compile. This repository update has not been compiled in MetaEditor or run in Strategy Tester; successful GitHub writes are not a compiler/test result.
3. Attach to a demo chart or run Strategy Tester with **InpEnableTrading=false**. The logger is independent of order execution.
4. Generate at least 8 subsequent closed bars after a qualified candidate.
5. Inspect the CSV for one candidate row and its matching `OUTCOME_8BAR` row. Verify the ID, direction, score, and R calculations against the chart.
6. Keep live execution disabled until MT5 compilation, Strategy Tester, and out-of-sample checks pass.

## Existing EA safety defaults

- `InpEnableTrading=false`
- Fixed-fractional position sizing and daily loss controls
- Spread and broker stop-distance checks
- No grid or martingale logic

## Historical tick-data quality audit

The September 2024 Exness tick CSVs are local research data and are intentionally
excluded from Git. After downloading both files into `data/raw/exness/`, run:

```bash
python tools/audit_tick_data.py
```

The standard-library audit writes
`data/reports/september_2024_tick_audit.json`. It checks schema, row types,
timestamp coverage and ordering, globally repeated timestamps, bid/ask validity,
exact spread summary statistics, price-format consistency, broad price sanity
bounds, and adjacent time gaps. Gap flags require manual review because market
closures are not necessarily missing data. The script does not alter the raw
CSVs. Exact spread percentiles are calculated over valid rows; a temporary
SQLite database is used for global duplicate detection.

## Tick-to-M15 quote-bar reconstruction

After running the tick-data audit, build UTC-aligned M15 bid/ask OHLC bars:

```bash
python tools/build_m15_bars.py
```

The tool reads the September 2024 raw CSVs without modifying them and writes
`XAUUSD_2024_09_M15.csv`, `EURUSD_2024_09_M15.csv`, and
`m15_build_2024_09.json` under the local `data/processed/m15/` directory.
It retains repeated timestamps in source order, emits only bars with observed
ticks, keeps separate bid and ask OHLC, and reports unobserved M15 intervals.
Derived bars are excluded from Git because they can be rebuilt from the raw data.

These are quote bars, not trade bars or broker fills. Execution simulation must
use the appropriate side of the quote (BUY entry Ask / exit Bid; SELL entry Bid /
exit Ask) and separately model commission, slippage and swaps.


## M15 bar structural validation

After building the January or September M15 files, run the structural validator:

```bash
python tools/validate_m15_bars.py --month 2024_01
python tools/validate_m15_bars.py --month 2024_09
```

It checks UTC M15 alignment, chronological unique bars, per-side OHLC consistency, positive tick counts, first/last tick containment, synchronous open/close Bid/Ask ordering, spread-field consistency, and reports missing M15 intervals without filling them. A pass establishes file structure only; it does not verify the original archive against an independent vendor or establish broker execution quality.

Run its regression tests with:

```bash
python -m unittest discover -s tests -v
```


## Independent NEXUS v1.03 signal replay (research stage)

Run the independent closed-bar signal replay after validating the M15 files:

```bash
python tools/ea_signal_replay.py --month 2024_01
python tools/ea_signal_replay.py --month 2024_09
```

It reproduces the source's confirmed 3/3 swing pivots, SMA true-range ATR(14),
0.500-0.618 retracement-zone touch, engulfing/rejection confirmation,
directional structure, BOS, sweep, three-candle FVG, S/R proximity, score
weights, ATR stop buffer, 1.618 extension and minimum 2R target rule.

**Important parity boundary:** the output is a signal-replay dataset, not a
trade backtest. It uses the next observed M15 bar's first quote as an entry
proxy. The live EA obtains a current tick after its 5-second timer detects a
new bar, so exact entry timing cannot be recovered from these M15 aggregates.
The replay also does not model MT5 broker stop-level/spread filters, order
fills, volume rounding, portfolio position limits, daily loss controls,
break-even/trailing logic, commission, swaps or slippage. It must not be used
to claim strategy profitability or to train a final trade-selection model.

Regression tests:

```bash
python -m unittest discover -s tests -v
```


## Tick-level candidate outcome labels (research stage)

After both monthly signal-replay CSVs exist and the raw tick archives and M15 files
are present locally, run:

```bash
python tools/label_tick_outcomes.py --month 2024_01
python tools/label_tick_outcomes.py --month 2024_09
```

The labeler uses the first raw tick at or after the next observed M15 bar open
plus a default 5-second delay to approximate the EA's 5-second timer. It
recomputes the entry, stop and target from that tick using the EA's default
0.20 ATR stop buffer, 1.618 extension and minimum 2R rule. BUY entry is Ask
and BUY exit checks Bid; SELL entry is Bid and SELL exit checks Ask. It observes
the next eight observed M15 bars, not eight uninterrupted clock hours. Outcomes
are TARGET, STOP, TIMEOUT, SAME_QUOTE_AMBIGUOUS or censored statuses when
the archive/horizon is incomplete. If a quote gaps through a stop, the observed
exit-side quote is used so the adverse overshoot is reflected in R; target hits
are conservatively credited at the target level.

Run a zero-delay sensitivity comparison to see whether the timer approximation
materially changes labels:

```bash
python tools/label_tick_outcomes.py --month 2024_01 --entry-delay-seconds 0 --output data/reports/nexus_tick_outcomes_2024_01_delay0.csv
python tools/label_tick_outcomes.py --month 2024_09 --entry-delay-seconds 0 --output data/reports/nexus_tick_outcomes_2024_09_delay0.csv
```

The labels are independent hypothetical candidates, not a portfolio simulation:
overlapping candidates can all be labelled even though the EA has global and
per-symbol position limits. The tool does not reproduce the timer's exact
scheduler phase, stale-quote behavior, MT5 order execution, tick-size rounding,
spread/stops-level rejection, volume sizing, daily loss limits, commissions,
swaps, slippage, break-even or trailing stops. The Exness archive is not
Pepperstone execution history. A timeout uses the last observed executable-side
quote at or before the horizon. Do not treat these
labels as broker-realised P/L or use them as final ML targets until execution
costs, broker parity and chronological out-of-sample validation are addressed.

Regression tests:

```bash
python -m unittest discover -s tests -v
```


## Paired entry-delay sensitivity report

Compare the default 5-second labels with the zero-delay sensitivity files:

```bash
python tools/compare_tick_outcomes.py data/reports/nexus_tick_outcomes_2024_01.csv data/reports/nexus_tick_outcomes_2024_01_delay0.csv
python tools/compare_tick_outcomes.py data/reports/nexus_tick_outcomes_2024_09.csv data/reports/nexus_tick_outcomes_2024_09_delay0.csv
```

The report pairs candidates by signal timestamp, symbol and direction; fails on
duplicate or mismatched candidate sets; reports changed fields, outcome changes,
and aggregate/per-symbol R summaries. Non-finite R values are excluded from R
sums and averages. This is an entry-timing sensitivity check only. It does not
turn independently labelled candidates into a portfolio backtest and does not
model MT5 fills or trading costs.
