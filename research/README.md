# Intraday Scanner Research

Reproducible research on NSE intraday scanner signals: audit 1-minute bars,
screen strategy families on an event-level exploratory pass, then cost-validate
a shortlist with chronological out-of-sample tests on both long and short sides.

Nothing here is a live strategy. Results are research artifacts, and Stage 2
never optimizes on the full dataset.

## Layout

```
research/
  config/pipeline.yaml      Pinned capital, risk, gate and parameter bands
  src/                      Pipeline modules (data loading, screening, engine)
  tests/                    pytest suite; conftest.py holds shared paths
  data/cache/               Parquet cache extracted from DuckDB (git-ignored)
  reports/                  Generated reports
```

## Inputs

- `research/backfill_730d_2026-11-29_pct2to3.csv` - scanner signals
  (2,530 rows, 211 symbols, 2024-11-29 to 2026-11-27, `chg_pct` 2.0-2.999).
- `db/historify.duckdb` - 1-minute NSE bars, table `market_data`,
  `exchange='NSE'`, `interval='1m'` (read-only; never modified).

Both are git-ignored local data files.

## Running

Always use `uv run` from the repository root:

```bash
uv run pytest research/tests/test_data_loader.py -v
uv run python -c "import research"
```

## Rules that are not negotiable

- Capital 100,000 INR, 0.5% risk per trade, 3,000 INR daily realised loss limit
  blocking **new** entries only, at most 5 concurrent positions.
- Signal time 09:29 IST, earliest entry 09:30 IST; entry never reads a bar
  before the signal.
- Same-bar stop/target ambiguity resolves to the **stop**.
- Long and short are costed and reported separately.
- Source data is never modified; cleaning is logged with row counts.
