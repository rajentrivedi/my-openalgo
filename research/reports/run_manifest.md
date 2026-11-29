# Run manifest

- Generated (UTC): `2026-11-29T12:51:07Z`
- Code version: `git 2dbc4d6d4d529b6a1fa2d95ef53332e80c8adf77; research/src sha256 465503698928c7abe450e3533a13a3e483933f42046de10fd225f8c052585c9d`
- All hashes are SHA-256 of the input bytes at run time.

## Inputs

| Input | SHA-256 / supplied value | Bytes |
| --- | --- | --- |
| `scanner_csv` | `bbc1725e29ed935b72555719dec78ddf6d7be82d4b2f1a18a176ada67022afa6` | 342434 |
| `pipeline_yaml` | `cbd6f5bac8b2e2e62624fb2c7ebea1e66f097687a3a06a6c9acff63ade29dfa1` | 2087 |
| `historify_duckdb` | `symlink -> /home/pcadmin/Documents/nse/openalgo/db/historify.duckdb (size 3572248576 bytes, sha256 2ade960e3684ee91543b00471bcccc9e643bc591de981c3a130a1a700c820fcf; read-only)` | n/a |
| `signals` | `rows=2530, unique_dates=431, unique_signal_ids=2530` | n/a |
| `sessions` | `2530 (symbol, date) slices cached under /home/pcadmin/.local/share/opencode/worktree/85165e/intraday-scanner-research/research/data/cache` | n/a |
| `splits` | `research=1405 validation=707 oos=418 rows; fractions=(0.6, 0.2, 0.2)` | n/a |
| `stage` | `all` | n/a |
| `selection_rule` | `research partition only; shortlist frozen before validation/OOS evaluation` | n/a |
| `shortlist` | `24 candidates` | n/a |
| `scanner_floors_recorded_not_applied` | `{'chg_pct_min': 2.0, 'rsi_min': 75.0} (descriptive research finding only; no signal was filtered or re-selected)` | n/a |
| `expectancy_ci` | `95% Student-t interval on OOS trade net P&L` | n/a |
| `gate_verdict` | `no validated strategy found` | n/a |

Markdown reports are tracked by git; generated CSV tables are git-ignored. Every figure in the reports must be reproducible from these inputs and the pinned `research/config/pipeline.yaml`.

Labelling: `EXPLORATORY` means an observation from the research pass, not expectancy or a future-performance claim; `VALIDATED` requires every OOS acceptance condition to pass (see `conclusions.md`).
