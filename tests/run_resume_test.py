"""Tests persistence and restoration of an approval preview."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="resume_test_") as data_dir:
        os.environ["EPUB_FIXER_DATA_DIR"] = data_dir
        from core.models import FixProposal, JobStats
        from core.pipeline import JobOptions, JobReport
        from core.resume import clear_pending_preview, load_pending_preview, save_pending_preview

        work = Path(tempfile.mkdtemp(prefix="resume_work_"))
        source = work / "book.epub"
        source.write_bytes(b"test")
        report = JobReport(
            source=str(source),
            title="Test",
            stats=JobStats(suspect_count=1),
            proposals_detail=[
                FixProposal(
                    1,
                    "book.xhtml",
                    0,
                    0,
                    5,
                    "k1tap",
                    "kitap",
                    "[k1tap]",
                    "accepted",
                    reason="ocr_confusion",
                )
            ],
            work_dir=str(work),
        )
        try:
            save_pending_preview(
                report,
                JobOptions(apply_fixes=False, write_output=False, keep_workdir=True),
                None,
                None,
            )
            restored = load_pending_preview()
            assert restored is not None
            assert restored[0].proposals_detail[0].fixed_word == "kitap"
            assert restored[1].apply_fixes is False
        finally:
            clear_pending_preview()
    print("DEVAM ET TESTİ GEÇTİ ✅")


if __name__ == "__main__":
    main()
