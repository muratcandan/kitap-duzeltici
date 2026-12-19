"""Batch processing: find_epubs skips _fixed outputs, run_batch processes each."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["EPUB_FIXER_DATA_DIR"] = tempfile.mkdtemp(prefix="batch_test_")

from core.batch import find_epubs, run_batch
from core.models import AppConfig
from core.pipeline import JobOptions
from tests.make_sample_epub import build_sample_epub

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ["EPUB_FIXER_DATA_DIR"])


def main() -> None:
    folder = DATA / "books"
    folder.mkdir(parents=True, exist_ok=True)
    build_sample_epub(folder / "a.epub")
    build_sample_epub(folder / "b.epub")
    # A previously produced output must be skipped.
    (folder / "a_fixed.epub").write_bytes(b"old")

    found = find_epubs(folder)
    names = [p.name for p in found]
    assert names == ["a.epub", "b.epub"], names
    print(f"find_epubs: {names} (fixed atlandı)")

    opts = JobOptions(write_output=True, write_report=False, create_backup=False)
    batch = run_batch(folder, AppConfig(provider="ollama"), opts, ROOT)
    assert batch.processed == 2, batch.processed
    assert batch.failed == 0, batch.failed
    assert (folder / "a_fixed.epub").exists()
    assert (folder / "b_fixed.epub").exists()
    print(f"run_batch: {batch.processed} kitap, {batch.failed} hata")

    shutil.rmtree(DATA, ignore_errors=True)
    print("\nTOPLU İŞLEM TESTLERİ GEÇTİ ✅")


if __name__ == "__main__":
    main()
