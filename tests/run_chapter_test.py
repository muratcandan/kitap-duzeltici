"""Verifies chapter splitting + Kindle TOC rebuild on a single-file EPUB."""
from __future__ import annotations

import shutil
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.chapter_engine import detect_chapters, rebuild_chapters
from core.epub_io import pack_epub, parse_xhtml, unpack_epub, validate_epub_xml

ROOT = Path(__file__).resolve().parent.parent

BIG_CHAPTER = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>Kitap</title><link rel="stylesheet" href="style.css"/></head>
<body>
  <p>Bu sayfa kapak sayfasıdır.</p>
  <h1>BİRİNCİ BÖLÜM</h1>
  <p>Birinci bölümün ilk paragrafı.</p>
  <p>Birinci bölümün ikinci paragrafı.</p>
  <h1>İKİNCİ BÖLÜM</h1>
  <p>İkinci bölümün ilk paragrafı.</p>
  <h2>Alt başlık</h2>
  <p>İkinci bölümün devamı.</p>
  <h1>ÜÇÜNCÜ BÖLÜM</h1>
  <p>Üçüncü bölümün tek paragrafı.</p>
</body>
</html>
"""

OPF = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:chapter-test</dc:identifier>
    <dc:title>Bölüm Testi</dc:title>
    <dc:creator>Yazar</dc:creator>
    <dc:language>tr</dc:language>
  </metadata>
  <manifest>
    <item id="book" href="book.xhtml" media-type="application/xhtml+xml"/>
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
        zf.writestr("OEBPS/book.xhtml", BIG_CHAPTER)
        zf.writestr("OEBPS/style.css", "body { font-family: serif; }")
    return path


def main() -> None:
    sample = build(ROOT / "samples" / "single_file_book.epub")
    work = ROOT / "samples" / "_work_ch"
    if work.exists():
        shutil.rmtree(work)

    book = unpack_epub(sample, work)
    print(f"Başlangıç spine: {book.spine_hrefs()}")

    candidates = detect_chapters(book)
    print(f"\nTespit edilen bölümler ({len(candidates)}):")
    for c in candidates:
        print(f"  #{c.id} [{c.tag_name}] {c.title} (top_index={c.top_index})")

    # Include the h2 as a chapter too, to confirm multi-level handling
    result = rebuild_chapters(book, candidates)
    print(f"\nOluşturulan dosyalar: {result.created_files}")
    print(f"Silinen dosyalar: {result.removed_files}")
    print(f"Spine giriş sayısı: {result.spine_entries}")

    out_epub = ROOT / "samples" / "single_file_book_fixed.epub"
    pack_epub(work, out_epub)

    work2 = ROOT / "samples" / "_work_ch_verify"
    if work2.exists():
        shutil.rmtree(work2)
    book2 = unpack_epub(out_epub, work2)
    print(f"\nYeni spine: {book2.spine_hrefs()}")

    problems = validate_epub_xml(book2)
    print(f"XML doğrulama: {'SORUN YOK' if not problems else problems}")
    assert not problems

    nav = (work / "OEBPS" / "nav.xhtml").read_text(encoding="utf-8")
    ncx = (work / "OEBPS" / "toc.ncx").read_text(encoding="utf-8")
    print("\n--- nav.xhtml ---")
    print(nav)
    print("--- toc.ncx (ilk 20 satır) ---")
    print("\n".join(ncx.splitlines()[:20]))

    opf = (work / "OEBPS" / "content.opf").read_text(encoding="utf-8")
    print("\n--- content.opf ---")
    print(opf)

    # Assertions: styling link preserved, title page protected, all chapters
    # separate, TOC matches spine count.
    assert 'href="style.css"' in (work / "OEBPS" / "book_ch01.xhtml").read_text(encoding="utf-8")
    assert len(result.created_files) == 5, result.created_files
    front = (work / "OEBPS" / "book_front.xhtml").read_text(encoding="utf-8")
    assert "kapak sayfasıdır" in front
    assert "BİRİNCİ BÖLÜM" not in front
    assert "Birinci Bölüm" in nav and "Üçüncü Bölüm" in nav
    assert nav.count("<li>") == 5
    assert "book_ch01.xhtml" in opf and "book_ch04.xhtml" in opf
    assert 'toc="ncx"' in opf
    print("\nBÖLÜM TESTLERİ GEÇTİ ✅")


if __name__ == "__main__":
    main()
