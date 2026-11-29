# Run manifest

- Generated (UTC): `2026-11-29T10:15:15Z`
- Code version: `git 6dca126a272064005c706d183c75bbd41702990f; research/src sha256 d49169597847ee1e45ffb3873adf59d46e35b06a4de04b35fe8965e7530fa50a`
- All hashes are SHA-256 of the input bytes at run time.

## Inputs

| Input | SHA-256 / supplied value | Bytes |
| --- | --- | --- |
| `scanner_csv` | `bbc1725e29ed935b72555719dec78ddf6d7be82d4b2f1a18a176ada67022afa6` | 342434 |
| `pipeline_yaml` | `edfc75204dbf7d8ba0e5dc83bbac8ee94e9ff20145e4fe40814c6cd140b25e8f` | 1886 |
| `historify_duckdb` | `symlink -> /home/pcadmin/Documents/nse/openalgo/db/historify.duckdb (size 3572248576 bytes, sha256 ead6d46e9d31a3f58c9ffbdb7c51a80fe7d5a3c99c4eb04493114d536928c0c3; read-only)` | n/a |
| `signals` | `rows=2530, unique_dates=431, unique_signal_ids=2530` | n/a |
| `sessions` | `2530 (symbol, date) slices cached under /home/pcadmin/.local/share/opencode/worktree/85165e/intraday-scanner-research/research/data/cache` | n/a |
| `splits` | `research=1405 validation=707 oos=418 rows; fractions=(0.6, 0.2, 0.2)` | n/a |
| `stage` | `all` | n/a |
| `selection_rule` | `research partition only; shortlist frozen before validation/OOS evaluation` | n/a |
| `shortlist` | `24 candidates` | n/a |
| `scanner_floors_recorded_not_applied` | `{'chg_pct_min': 2.0, 'rsi_min': 75.0} (descriptive research finding only; no signal was filtered or re-selected)` | n/a |
| `expectancy_ci` | `95% Student-t interval on OOS trade net P&L` | n/a |

Markdown reports are tracked by git; generated CSV tables are git-ignored. Every figure in the reports must be reproducible from these inputs and the pinned `research/config/pipeline.yaml`.

Labelling: `EXPLORATORY` means an observation from the research pass, not expectancy or a future-performance claim; `VALIDATED` requires every OOS acceptance condition to pass (see `conclusions.md`).
