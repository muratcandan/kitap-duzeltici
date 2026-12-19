"""ABBYY-style plain-<p> headings, bold formatting and layout protection."""
from __future__ import annotations

import shutil
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.chapter_engine import (
    detect_chapters,
    format_headings,
    rebuild_chapters,
    remap_selection,
)
from core.epub_io import parse_xhtml, unpack_epub
from core.layout_guard import audit_and_repair_layout
from core.sanitizer import sanitize_book

ROOT = Path(__file__).resolve().parent.parent

CONTENT = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>Kapak</title><link rel="stylesheet" href="style.css"/></head>
<body class="book">
  <p>KAPAK</p>
  <p>ISBN 978-0000000000</p>
  <p>&#169; Yayıncı, 2026</p>
  <h1>Giriş</h1>
  <p>Giriş metni kısa.</p>
  <p>BÖLÜM</p>
  <h2>BİR</h2>
  <p>Başlangıç Yolu</p>
  <p>İlk bölümün gövdesi burada.</p>
  <h3>13</h3>
  <p>Kısa Bir Başlık</p>
  <p>Bölümün devamı.</p>
  <p>Bölünmüş Bir</p>
  <p>Başlık</p>
  <p>Bölünmüş başlığın gövdesi.</p>
  <img src="images/KAPAK.JPG" alt="kapak"/>
  <p>BÖLÜM</p>
  <h2>İKİ</h2>
  <p>İkinci Yol</p>
  <p>İkinci bölümün gövdesi.</p>
</body>
</html>
"""

OPF = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:heading-test</dc:identifier>
    <dc:title>Başlık Testi</dc:title>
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
        # Deliberately wrong case in the XHTML reference.
        zf.writestr("OEBPS/images/kapak.jpg", b"\xff\xd8\xff\xd9")
    return path


def main() -> None:
    sample = build(ROOT / "samples" / "heading_book.epub")
    work = ROOT / "samples" / "_work_heading"
    if work.exists():
        shutil.rmtree(work)

    book = unpack_epub(sample, work)
    sanitize_book(book)

    candidates = detect_chapters(book)
    chapters = [c for c in candidates if c.is_chapter]
    sections = [c for c in candidates if not c.is_chapter]
    print("Bölümler:", [c.title for c in chapters])
    print("Başlıklar:", [c.title for c in sections])

    assert [c.title for c in chapters] == [
        "Giriş",
        "Başlangıç Yolu",
        "İkinci Yol",
    ], [c.title for c in chapters]
    assert any("Kısa Bir Başlık" in c.title for c in sections)

    chosen = [c for c in chapters]
    stats = format_headings(book, candidates)
    print("Başlık biçimlendirme:", stats)
    assert stats["chapters"] == 3
    assert stats["sections"] >= 2
    assert stats["merged"] >= 1

    fresh = detect_chapters(book)
    remapped = remap_selection(chosen, fresh)
    assert [c.title for c in remapped] == [c.title for c in chosen]

    result = rebuild_chapters(book, remapped)
    print("Oluşturulan:", result.created_files)
    print("İçindekiler:", [c.title for c in result.chapters])

    # Title page is protected in its own front-matter document.
    front = (work / "OEBPS" / "book_front.xhtml").read_text(encoding="utf-8")
    assert "ISBN" in front and "Başlangıç Yolu" not in front

    chapter_one = (work / "OEBPS" / "book_ch02.xhtml").read_text(encoding="utf-8")
    chapter_two = (work / "OEBPS" / "book_ch03.xhtml").read_text(encoding="utf-8")
    intro = (work / "OEBPS" / "book_ch01.xhtml").read_text(encoding="utf-8")
    assert "<h1" in intro and "Giriş" in intro and "font-weight:bold" in intro
    # Real headings, bold, and page numbers gone.
    assert "<h1" in chapter_one and "Başlangıç Yolu" in chapter_one
    assert "font-weight:bold" in chapter_one
    assert "<h2" in chapter_one and "Kısa Bir Başlık" in chapter_one
    assert "Bölünmüş Bir Başlık" in chapter_one
    assert "<h3>13</h3>" not in chapter_one
    assert "<h1" in chapter_two and "İkinci Yol" in chapter_two

    # Layout guard fixes the case-mismatched image and adds the overflow guard.
    layout = audit_and_repair_layout(book)
    print("Düzen:", layout.to_dict())
    assert layout.total_fixes >= 1
    assert any("KAPAK.JPG" in item for item in layout.fixed_references)
    fixed = (work / "OEBPS" / "book_ch02.xhtml").read_text(encoding="utf-8")
    assert "images/kapak.jpg" in fixed
    assert 'id="layout-guard-style"' in fixed
    opf = (work / "OEBPS" / "content.opf").read_text(encoding="utf-8")
    assert "images/kapak.jpg" in opf

    print("\nBAŞLIK + DÜZEN TESTLERİ GEÇTİ ✅")


if __name__ == "__main__":
    main()
