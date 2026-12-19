"""Report (HTML/CSV) generation and one-click undo."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["EPUB_FIXER_DATA_DIR"] = tempfile.mkdtemp(prefix="report_test_")

from core.models import AppConfig
from core.pipeline import JobOptions, run_job
from core.backup import last_record, undo_last
from tests.make_sample_epub import build_sample_epub

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ["EPUB_FIXER_DATA_DIR"])


def main() -> None:
    sample = DATA / "book.epub"
    build_sample_epub(sample)
    output = sample.with_name("book_fixed.epub")
    report_dir = DATA / "reports"
    report_dir.mkdir(exist_ok=True)

    # Pre-existing output -> backup path tested.
    output.write_bytes(b"OLD OUTPUT SENTINEL")

    opts = JobOptions(write_output=True, write_report=True, report_dir=report_dir, create_backup=True)
    report = run_job(sample, AppConfig(provider="ollama"), opts, ROOT)
    assert Path(report.report_html).exists()
    assert Path(report.report_csv).exists()
    assert "kitabı" in Path(report.report_html).read_text("utf-8")
    assert output.read_bytes()[:2] != b"OL"
    print("rapor: HTML + CSV yazıldı")

    # Undo restores the previous file and removes reports.
    record = last_record()
    assert record is not None and record.get("backup")
    results = undo_last()
    assert results and results[0]["action"] == "restored"
    assert output.read_bytes() == b"OLD OUTPUT SENTINEL"
    assert not Path(report.report_html).exists()
    print("geri alma: yedek geri yüklendi, raporlar silindi")

    # No pre-existing output -> undo deletes the new file.
    build_sample_epub(sample)
    output.unlink(missing_ok=True)
    opts2 = JobOptions(write_output=True, write_report=False, create_backup=True)
    run_job(sample, AppConfig(provider="ollama"), opts2, ROOT)
    assert output.exists()
    results2 = undo_last()
    assert results2 and results2[0]["action"] == "deleted"
    assert not output.exists()
    print("geri alma: yeni dosya silindi")

    shutil.rmtree(DATA, ignore_errors=True)
    print("\nRAPOR + GERİ ALMA TESTLERİ GEÇTİ ✅")


if __name__ == "__main__":
    main()
