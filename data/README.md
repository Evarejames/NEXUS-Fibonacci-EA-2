# Historical market data

Downloaded Exness tick archives are stored locally under `data/raw/exness/`.
They are intentionally excluded from Git because monthly tick files can be large
and are third-party market data.

## Download a small validation sample

From the repository root, with Python 3.10+ and internet access:

```bash
python tools/download_exness_ticks.py --symbols XAUUSD EURUSD --start 2024-09 --end 2024-09 --variant standard
```

The downloader validates the CSV header, symbol, timestamps, positive bid/ask
prices, row counts, and spread anomalies. It reports the proportion of zero
spreads. It does not silently replace missing months or fabricate ticks.

To compare the Raw_Spread variant separately:

```bash
python tools/download_exness_ticks.py --symbols XAUUSD EURUSD --start 2024-09 --end 2024-09 --variant raw_spread
```

Do not treat Raw_Spread as a realistic transaction-cost feed. Some archives
contain a very high proportion of zero-spread quotes. Use the Standard variant
for bid/ask spread research, and keep the variant recorded in every experiment.

## Separate 2025 broker-track archive

The third-party Exness archive currently indexes monthly Standard files for
EURUSD and XAUUSD throughout 2025. To place them in the broker-separated
research tree without changing the existing `data/raw/exness/` files, run:

```bash
python tools/download_exness_ticks.py --symbols EURUSD --start 2025-01 --end 2025-12 --variant standard --output-dir data/raw_ticks/exness/EURUSD
python tools/download_exness_ticks.py --symbols XAUUSD --start 2025-01 --end 2025-12 --variant standard --output-dir data/raw_ticks/exness/XAUUSD
```

The source is `ticks.ex2archive.com`, a third-party archive rather than an
account export verified directly against an Exness server. Its CSVs retain the
Exness provider column, UTC timestamp, Bid and Ask; they do not include an
account/server identifier or tick flags/volume. Record this limitation in any
audit manifest and do not describe these files as Pepperstone-equivalent data.

Pepperstone ticks must be acquired independently from the user's Pepperstone
MT5 server. Use the broker's exact account/server and symbol specification;
do not substitute these Exness archives or another vendor feed.

## Audit the Exness-labelled 2025 archive

Before any strategy replay, audit the two symbol folders independently:

```bash
python tools/audit_tick_data.py \
  --input-dir data/raw_ticks/exness \
  --year 2025 \
  --symbols EURUSD XAUUSD \
  --output data/reports/2025_exness_labelled_tick_audit_gap_aware.json
```

The JSON report is written to
`data/reports/2025_exness_labelled_tick_audit_gap_aware.json`; a sibling
`2025_exness_labelled_tick_audit_gap_aware_summary.md` contains the human-readable
summary. Both outputs include every instrument/month, including missing files
and schema mismatches. The audit reports row counts and date coverage,
out-of-order timestamps, and timestamp collisions split into same-quote and
changed-quote rows. Exact repeated records with valid timestamps are counted
separately by exact source-field equality; no raw CSV rows are removed or
reordered.

Every adjacent gap above 300 seconds is retained as `unclassified`. The report
also identifies possible synchronized EURUSD/XAUUSD gaps when both interval
boundaries are within 60 seconds and the intervals overlap. These are candidates
for investigation only: alignment does not establish a shared outage, and the
audit does not infer a scheduled closure from a familiar time of day.

The unchanged-consecutive-quote count compares consecutive valid Bid/Ask pairs
at distinct timestamp keys; same-timestamp collisions are reported separately.
The audit also records invalid/crossed/zero-spread quotes and exact spread
percentiles. "Wide" spread rows are defined as strictly above that file's exact
p99.9 spread; this is a descriptive tail flag, not a broker-quoted maximum or
an execution-cost assumption.

Session summaries use local-time windows (Tokyo 09:00-18:00, London
08:00-17:00, New York 08:00-17:00) with daylight-saving rules applied. These
conventional windows can overlap and are not official OTC market sessions.
Gap flags do not imply missing ticks: weekends, holidays, and feed outages
must be assessed separately. The audit reads source CSVs without rewriting
them and does not run a strategy replay.

Before using a candidate UTC observation window in research, check it against
the generated report:

```bash
python tools/check_tick_research_eligibility.py \
  data/reports/2025_exness_labelled_tick_audit_gap_aware.json \
  --symbol EURUSD \
  --start 2025-01-03T11:30:00Z \
  --end 2025-01-03T13:00:00Z
```

Exit status `0` means the audited months cover the window and it does not
overlap any flagged gap; exit status `2` means the window is blocked by a gap,
missing/incomplete audit coverage, time outside the observed timestamp range,
timezone ambiguity, or out-of-order source rows. Treat every flagged gap as
censored unless independent evidence supports another classification. An
eligible result is not proof of feed completeness, broker provenance, or
execution quality.

## Important limitations

- Exness quotes are not Pepperstone quotes and do not reproduce Pepperstone fills.
- Historical quotes are not a record of executed trades.
- Spread alone is not total execution cost: commission, slippage, swaps, and
  latency must be modelled separately.
- Do not claim an MT5 Strategy Tester result from Python-resampled data.
  Validate the EA separately in MT5 using suitable broker tick history.
