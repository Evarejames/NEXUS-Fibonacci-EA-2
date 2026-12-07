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

## Important limitations

- Exness quotes are not Pepperstone quotes and do not reproduce Pepperstone fills.
- Historical quotes are not a record of executed trades.
- Spread alone is not total execution cost: commission, slippage, swaps, and
  latency must be modelled separately.
- Do not claim an MT5 Strategy Tester result from Python-resampled data.
  Validate the EA separately in MT5 using suitable broker tick history.
