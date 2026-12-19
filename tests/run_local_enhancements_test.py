"""Zero-LLM local enhancements: Turkish frequency disambiguation, split, and merge."""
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
from core.ocr_confusions import local_split_fix
from core.spell_detector import get_detector
from core.storage import JobStorage
from core.tr_frequency import word_frequency
from core.word_boundaries import repair_joined_words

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
    <dc:identifier id="uid">urn:uuid:local-enh-0001</dc:identifier>
    <dc:title>Yerel İyileştirme Testi</dc:title>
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

CHAPTER = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>Bölüm</title></head>
<body>
  <p>Bu kitabın güzel oldugu ve degil mi cünkü hergün okunmalı.</p>
  <p>Genç ka dın kapıyıaçtı ve DuygusalSorununu anlattı.</p>
  <p>Bu gün Yu kan yukarıyı gösterdi.</p>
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

    # 1) Frequency helper sanity
    assert word_frequency("olduğu") >= 1000
    assert word_frequency("değil") >= 1000
    assert word_frequency("çünkü") >= 1000

    # 2) Split helper
    sp = local_split_fix("kapıyıaçtı", detector.is_valid_word, frequency=word_frequency)
    assert sp is not None and sp.word == "kapıyı açtı", sp
    sp2 = local_split_fix("DuygusalSorununu", detector.is_valid_word, frequency=word_frequency)
    assert sp2 is not None and sp2.word == "Duygusal Sorununu", sp2

    # 3) Full zero-LLM pipeline
    tmp = Path(tempfile.mkdtemp(prefix="local_enh_"))
    try:
        epub = build_epub(tmp / "enh.epub")
        work = tmp / "work"
        book = unpack_epub(epub, work)

        boundary_fixes = repair_joined_words(
            book,
            detector.is_valid_word,
            local_fix=detector.suggest_fix,
            boundary_fix=detector.suggest_boundary_fix,
        )
        assert boundary_fixes > 0

        suspects, _stats = detector.scan_book(book, scan_mode="economic")
        # Boundary repair may already have applied every deterministic local
        # fix before the spell scan. In that case there is intentionally
        # nothing left for the proposal pipeline to process.
        unresolved = [s for s in suspects if s.reason != "ocr_confusion_auto"]
        assert not unresolved, [(s.original_word, s.reason) for s in unresolved]

        storage = JobStorage(tmp / "enh.job.db")
        job_stats = JobStats()
        try:
            proposals = (
                asyncio.run(
                    run_correction_pipeline(
                        book,
                        "local-enh-test",
                        suspects,
                        AppConfig(provider="ollama"),
                        storage,
                        job_stats,
                    )
                )
                if suspects
                else []
            )
        finally:
            storage.close()

        assert job_stats.llm_calls == 0, f"LLM çağrısı yapılmamalı: {job_stats.llm_calls}"
        assert all(p.status == "auto" for p in proposals)

        html = (work / "OEBPS" / "chapter1.xhtml").read_text(encoding="utf-8")
        for expected in (
            "olduğu",
            "değil",
            "çünkü",
            "her gün",
            "kadın",
            "kapıyı açtı",
            "Duygusal Sorununu",
            "Bugün Yukarı yukarıyı",
        ):
            assert expected in html, f"Eksik: {expected} -> {html}"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("YEREL FREKANS + BÖL/BİRLEŞTİR TESTLERİ GEÇTİ ✅")


if __name__ == "__main__":
    main()
