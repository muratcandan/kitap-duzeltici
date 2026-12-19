"""Zero-LLM deep-mode context/bigram disambiguation tests."""
from __future__ import annotations

import asyncio
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.corrector import run_correction_pipeline
from core.epub_io import unpack_epub
from core.models import AppConfig, JobStats
from core.spell_detector import get_detector
from core.storage import JobStorage
from core.tr_context import context_score

ROOT = Path(__file__).resolve().parent.parent
DICT = ROOT / "assets" / "dictionaries" / "tr_TR"

CONTAINER = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""

OPF = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:ctx-local-0001</dc:identifier>
    <dc:title>Bağlam Yerel Testi</dc:title>
    <dc:language>tr</dc:language>
  </metadata>
  <manifest>
    <item id="ch1" href="chapter1.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine>
    <itemref idref="ch1"/>
  </spine>
</package>
"""

# "hava kararmıştı" (built-in collocation) vs "hava kanarmıştı" (real-word OCR typo)
CHAPTER = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>Bölüm</title></head>
<body>
  <p>Akşamüstü hava kanarmıştı ve sokaklar boşalmıştı.</p>
  <p>Bu durum dikkat çekti ve kimse itiraz etmedi.</p>
  <p>Sınır boyunca sessizce ilerlediler.</p>
</body>
</html>
"""


def build_epub(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", CONTAINER)
        zf.writestr("OEBPS/content.opf", OPF)
        zf.writestr("OEBPS/chapter1.xhtml", CHAPTER)
    return path


def main() -> None:
    detector = get_detector(DICT)
    assert context_score("hava", "kararmıştı", "ve") >= 500
    assert context_score("hava", "kanarmıştı", "ve") == 0

    tmp = Path(tempfile.mkdtemp(prefix="ctx_local_"))
    try:
        epub = build_epub(tmp / "ctx.epub")
        work = tmp / "work"
        book = unpack_epub(epub, work)

        suspects, _stats = detector.scan_book(book, scan_mode="deep")
        auto_fixes = [s for s in suspects if s.reason == "ocr_confusion_auto"]
        assert any(
            s.original_word == "kanarmıştı" and s.suggested_fix == "kararmıştı"
            for s in auto_fixes
        ), suspects
        assert any(
            s.original_word == "Sınır"
            and s.reason == "real_word_confusion"
            and "Sinir" in s.candidates
            for s in suspects
        ), suspects

        # Only run local auto fixes (filter to auto) to verify 0-LLM replacement
        storage = JobStorage(tmp / "ctx.job.db")
        job_stats = JobStats()
        try:
            proposals = asyncio.run(
                run_correction_pipeline(
                    book,
                    "ctx-local-test",
                    auto_fixes,
                    AppConfig(provider="ollama"),
                    storage,
                    job_stats,
                )
            )
        finally:
            storage.close()

        assert job_stats.llm_calls == 0
        assert proposals and all(p.status == "auto" for p in proposals)
        html = (work / "OEBPS" / "chapter1.xhtml").read_text(encoding="utf-8")
        assert "hava kararmıştı" in html, html
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("YEREL BAĞLAM / BİGRAM TESTLERİ GEÇTİ ✅")


if __name__ == "__main__":
    main()
