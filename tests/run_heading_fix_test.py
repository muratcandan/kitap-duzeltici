"""Başlık odaklı OCR düzeltmesi: yerel kurallarla başlıklardaki hatalar."""
from __future__ import annotations

import shutil
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.chapter_engine import detect_chapters
from core.epub_io import unpack_epub
from core.heading_fix import fix_heading_text
from core.spell_detector import get_detector

ROOT = Path(__file__).resolve().parent.parent

CONTENT = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>Kapak</title><link rel="stylesheet" href="style.css"/></head>
<body class="book">
  <h1>Giriş</h1>
  <p>Giriş metni.</p>
  <p>BÖLÜM</p>
  <h2>BİR</h2>
  <p>Erkeğin Yolu</p>
  <p>İlk bölümün gövdesi burada.</p>
  <p>BÖLÜM</p>
  <h2>İKİ</h2>
  <p>İkinci Yol</p>
  <p>İkinci bölümün gövdesi burada.</p>
  <h2>Kadinlar Gerçekten Ne Ister</h2>
  <p>Gövde paragrafı.</p>
  <h2>Kad1n1n1n Yoğunluğuyla Kal</h2>
  <h2>Tamamlay1c1 Sekilde</h2>
  <p>Gövde paragrafı.</p>
</body>
</html>
"""

OPF = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:heading-fix-test</dc:identifier>
    <dc:title>Başlık Düzeltme Testi</dc:title>
    <dc:creator>Yazar</dc:creator>
    <dc:language>tr</dc:language>
  </metadata>
  <manifest>
    <item id="book" href="book.xhtml" media-type="application/xhtml+xml"/>
    <item id="css" href="style.css" media-type="text/css"/>
  </manifest>
  <spine>
    <itemref idref="book"/>
  </spine>
</package>
"""

CONTAINER = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>
"""


def build(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", CONTAINER)
        zf.writestr("OEBPS/content.opf", OPF)
        zf.writestr("OEBPS/book.xhtml", CONTENT)
        zf.writestr("OEBPS/style.css", "body { font-family: serif; }")
    return path


def main() -> None:
    sample = build(ROOT / "samples" / "heading_fix_book.epub")
    work = ROOT / "samples" / "_work_heading_fix"
    if work.exists():
        shutil.rmtree(work)

    book = unpack_epub(sample, work)
    detector = get_detector(ROOT / "assets" / "dictionaries" / "tr_TR")
    candidates = detect_chapters(book)

    report = fix_heading_text(book, candidates=candidates, detector=detector, write=True)

    print("Tarama:", report.headings_scanned, "düzeltilen:", report.headings_fixed, "kelime:", report.words_fixed)
    for fix in report.fixes:
        print("FIX:", fix.file_href, "|", fix.before, "->", fix.after, fix.changes)

    assert report.headings_scanned >= 3
    assert report.words_fixed >= 2, report.to_dict()
    assert any("İster" in f.after for f in report.fixes)

    text = (work / "OEBPS" / "book.xhtml").read_text(encoding="utf-8")
    assert "Ister" not in text, "Başlıkta kalan OCR hatası: " + text
    assert "Kad1n1n1n" not in text, "Başlıkta kalan tekrarlı OCR hatası: " + text
    assert "Kadının Yoğunluğuyla Kal" in text
    assert "Karanlık" in text or "Tamamlayıcı" in text

    for cand in report.touched:
        print("TOUCHED:", cand.file_href, cand.is_chapter, cand.title)

    print("\nBAŞLIK DÜZELLTME TESTLERİ GEÇTİ ✅")


if __name__ == "__main__":
    main()
