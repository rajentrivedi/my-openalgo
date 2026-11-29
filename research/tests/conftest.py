"""Shared pytest paths and fixtures for the intraday research pipeline.

Constants are derived from this file's location so the tests work from any cwd:
``research/tests/conftest.py`` -> parents[2] is the repository root.
"""

from pathlib import Path

import pandas as pd
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RESEARCH_ROOT = REPO_ROOT / "research"
DB_PATH = REPO_ROOT / "db" / "historify.duckdb"
SCANNER_CSV = RESEARCH_ROOT / "backfill_730d_2026-11-29_pct2to3.csv"


@pytest.fixture
def sample_signals() -> pd.DataFrame:
    """First five scanner signals, unmodified, for fast structural assertions."""
    return pd.read_csv(SCANNER_CSV).head(5)
