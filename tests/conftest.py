"""Pytest configuration and shared fixtures for offline tests."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="session", autouse=True)
def isolated_data_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Isolate config, dictionary, and backup history from the user's real data dir."""
    data_dir = tmp_path_factory.mktemp("kitapduzeltici-pytest-")
    prev = os.environ.get("EPUB_FIXER_DATA_DIR")
    os.environ["EPUB_FIXER_DATA_DIR"] = str(data_dir)
    yield data_dir
    if prev is None:
        os.environ.pop("EPUB_FIXER_DATA_DIR", None)
    else:
        os.environ["EPUB_FIXER_DATA_DIR"] = prev
