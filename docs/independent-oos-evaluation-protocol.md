# NEXUS Independent Out-of-Sample Evaluation Protocol

**Protocol:** 1.0
**Frozen:** 2026-12-08
**Status:** Method and acceptance criteria frozen; test not started.
**Selected holdout:** Pepperstone MT5 ticks, 2025-01-01 through 2025-12-31 UTC, for EURUSD and XAUUSD. This period is usable only if it has not already informed strategy or parameter decisions.

This protocol is the sole acceptance standard for the next independent evaluation. Do not edit the strategy, parameters, dataset, cost assumptions, or acceptance criteria after viewing any holdout strategy results. If a prerequisite fails, mark the evaluation blocked or invalid; do not repair the test by changing the strategy or selecting a more favorable period.

## 1. Release and logger gate

Before any strategy outcome is generated from the holdout:

1. Compile the candidate EA in MetaEditor and retain the compiler output and MetaEditor build.
2. With trading disabled, run MT5 Strategy Tester checks for candidate/outcome pairing, eight-subsequent-bar timing, recovery after EA restart, outcome updates while entry gates block trading, and interruption handling when state or required history is unavailable.
3. Keep the event CSV and pending-state sidecar together. Confirm that restarts neither lose recoverable outcomes nor duplicate completed/interrupted outcomes.
4. If any check fails, fix and revalidate the logger before locking a release. No holdout strategy results may be produced during this work.

The current source candidate is EA version 1.03 at commit `4c43aeeba89568e6b8f1e4f49fa948b5b848cb1d`.

| Source file | SHA-256 |
|---|---|
| `NEXUS_Fibonacci_EA_v1.03.mq5` | `d56aa9ae35eefd0b049cc8a5f5af1c748b73cb33b08ac558b897236476e79976` |
| `NEXUS_CandidateLogger.mqh` | `9500e13c46f921c5bbdf439ad398edcb347cf616535111c61275b94c6c60333e` |

These identify the candidate source only; they do not establish that MetaEditor compilation or MT5 validation passed. After the logger gate passes, record the final source revision and hashes, compiled artifact hash, MT5/MetaEditor build, tester configuration, and the complete `.set` file. That release record is the strategy lock. Any subsequent source or parameter change invalidates this protocol's test release and requires a new untouched holdout.

## 2. Locked strategy configuration

Use the EA's current defaults below unless a change is required to match the exact Pepperstone symbol names or account specifications. Any such change must be made, justified, validated, hashed, and locked before holdout strategy results are opened. The complete input set, including unchanged values, must be saved and hashed.

| Input | Locked candidate value |
|---|---:|
| `InpSymbolsCSV` | `XAUUSD,EURUSD` (map to exact broker symbols before lock) |
| `InpTimeframe` | `PERIOD_M15` |
| `InpMagicNumber` | `7122026` |
| `InpRiskPercent` | `1.0` |
| `InpMaxOpenPositions` | `5` |
| `InpMaxDailyLosingTrades` | `2` |
| `InpMaxDailyLossPercent` | `3.0` |
| `InpLookbackBars` | `250` |
| `InpSwingLeftBars` / `InpSwingRightBars` | `3` / `3` |
| `InpATRPeriod` | `14` |
| `InpATRStopBuffer` | `0.20` |
| `InpFibZoneShallow` / `InpFibZoneDeep` | `0.500` / `0.618` |
| `InpFibExtension` | `1.618` |
| `InpMinimumRR` | `2.0` |
| `InpMinimumSignalScore` | `70` |
| `InpUseEngulfing` / `InpUseRejection` | `true` / `true` |
| `InpWickBodyRatio` | `1.5` |
| `InpMaxSpreadPoints` | `50` |
| `InpTimerSeconds` | `5` |
| `InpDeviationPoints` | `20` |
| `InpUseBreakEven` / `InpUseTrailingStop` | `false` / `false` |
| `InpBreakEvenAtR` / `InpTrailingATRMultiple` | `1.0` / `1.5` |

`InpEnableTrading` remains `false` in normal terminals. It may be enabled only inside the isolated Strategy Tester run needed to simulate trades. No live orders are authorized by this protocol.

## 3. Holdout data and eligibility

- Use Pepperstone MT5 history for the selected account/server and exact broker symbols. The existing Exness-labelled archive and the September 2024 report are not substitutes for this holdout.
- Export and preserve both the tick file and per-day coverage file for each symbol. Record broker company, server, account type, symbol specification, export settings, date range, and file hashes.
- Before running the strategy, verify the holdout has not been used for strategy selection. If it has, it is not an independent test; select and register a different untouched period before generating any strategy outcomes.
- Inspect coverage only before the run. Resolve missing days, errors, empty days, invalid quotes, and material gaps against the broker's session calendar. Do not fill, reorder, or delete source ticks. Any unexplained loss of expected trading-session data blocks the evaluation; do not cherry-pick a shorter favorable interval.
- Run the locked EA in MT5 Strategy Tester using Pepperstone's real ticks over the fixed UTC period. Record tester mode, date range, symbol names, spread mode, deposit/currency/leverage, and all execution settings.
- If the selected period is not available or fails data eligibility, stop and register a replacement period before inspecting strategy results.

## 4. Execution costs and portfolio rules

The test must model the following, with assumptions sourced and frozen before holdout strategy results are opened:

- **Spread:** use the Bid/Ask quotes from the Pepperstone tick history. Do not add spread a second time on top of fills already made on the correct quote side.
- **Commission and swap:** use the applicable Pepperstone account and symbol schedule in effect for the test. Record the source and verify how the tester applies each charge.
- **Signal/entry timing:** preserve the EA's 5-second timer behavior. Record any additional order-execution delay separately; do not treat timer cadence as broker fill latency.
- **Execution delay and slippage:** calibrate from a separate development/demo execution sample, never from the holdout. Freeze the delay and adverse-slippage model (including units, distribution or fixed amount, and symbol/direction treatment) before the test. If the tester cannot represent the frozen model, or no independent calibration exists, the net-performance evaluation is blocked; a zero-cost result cannot pass.
- **Portfolio constraints:** use the locked EA position cap, per-trade risk, daily loss controls, spread filter, and sizing rules across both symbols in one account simulation. Do not sum independent per-candidate labels as if they were a portfolio.

## 5. Metrics and uncertainty

Report the combined portfolio as the primary result and each symbol separately as descriptive secondary results:

1. **Net expectancy:** mean net realized R per completed round trip, after all modeled costs.
2. **Profit factor:** sum of positive net R divided by the absolute sum of negative net R.
3. **Maximum drawdown:** peak-to-trough equity drawdown in both currency and percent, using the tester equity curve after costs.
4. **Trade count:** completed round trips, with rejected, canceled, and unfilled orders reported separately.
5. **Uncertainty:** a 95% one-sided confidence bound for portfolio net expectancy using 10,000 moving-block bootstrap resamples of daily portfolio results, with five consecutive trading sessions per block. Keep zero-trade sessions, all symbols, and same-day trades together when resampling. For each resample, calculate total net R divided by completed round trips; use the 5th percentile as the one-sided 95% lower bound and the 95th percentile as the upper bound. Record the random seed and implementation.

The minimum evidence floor is 100 completed round trips and 30 non-empty five-session blocks. Falling below either floor is **inconclusive**, regardless of point estimates. Do not extend or rerun the holdout to obtain a more favorable sample.

## 6. Pre-registered decision rule

- **Evidence of positive edge:** pass only if the minimum evidence floor is met, net expectancy is positive, its one-sided 95% bootstrap lower bound is above zero, and portfolio profit factor is greater than 1.00.
- **Evidence against edge:** fail if the minimum evidence floor is met, net expectancy is non-positive, the one-sided 95% upper bound is at or below zero, and portfolio profit factor is at or below 1.00.
- **Inconclusive:** all other statistical outcomes, including a positive point estimate whose lower bound is at or below zero, or failure to meet the minimum evidence floor.
- **Blocked/invalid:** release, logger, data, execution-cost, or provenance prerequisites fail. This is not a strategy pass or fail.

Drawdown is mandatory to report but is not an edge pass criterion in this protocol; no account-level maximum-drawdown tolerance has been supplied. A pass establishes neither acceptable investment risk nor authorization for live trading. Those require separate human approval.

## 7. No-peeking and failure handling

- Freeze this protocol and the complete release/configuration record before producing any holdout outcome or performance report.
- Run the holdout once. Do not optimize parameters, change execution assumptions, omit trades, change symbols, or select windows based on its results.
- If the result fails or is inconclusive, preserve the holdout as consumed. Diagnose and revise only with separate development data; any later confirmation requires a newly registered untouched test period.
- Publish the full result, including unfavorable metrics, uncertainty, data limitations, and the exact release/configuration hashes. A human—not the test runner—decides whether to proceed.

## Current readiness

- Original `.set` file or complete tester configuration: **unknown; not available in this workspace**. The attached RoboForex report lists EA inputs but does not establish the complete tester configuration. Its break-even/trailing inputs also differ from this protocol's locked values.
- Current EA source candidate: repository `HEAD` `219468db772352868a2f68bd1200674d87b69434`; EA source last changed at `26b3189f8aa23b0b41d17231f547a55a356bcdc1`. Current SHA-256 values are `13cf0a4369ee4141dc2285d4ebdfa73f1bf0eafe0dbeb2126271d8ec39c39ce3` for `NEXUS_Fibonacci_EA_v1.03.mq5` and `9500e13c46f921c5bbdf439ad398edcb347cf616535111c61275b94c6c60333e` for `NEXUS_CandidateLogger.mqh`. The earlier source pin above is superseded; no compiled EX5 hash, MetaEditor build, or compile evidence is available here.
- Pepperstone 2025 tick files, daily coverage records, and broker/server provenance: **unknown; files are not present in this workspace**.
- Whether anyone viewed or used Pepperstone 2025 data during strategy development: **unknown**.
- Execution-cost evidence: **reported to exist, but not provided or verified here**. Dated spread, commission, swap, and independent slippage-calibration sources remain **unknown**.
- Holdout strategy results: **not generated**.

The holdout remains **blocked** until every prerequisite is evidenced. Unknowns must not be reconstructed from memory or replaced with the Exness archive, and no strategy changes or performance claims are permitted before a valid evaluation.
