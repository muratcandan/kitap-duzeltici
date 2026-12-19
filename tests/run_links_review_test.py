"""Dipnot bağlantısı onarımı ve bölüm bazlı öneri gruplaması testleri."""
from __future__ import annotations

import shutil
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.chapter_engine import detect_chapters
from core.epub_io import parse_xhtml, unpack_epub
from core.link_fix import repair_links
from core.models import FixProposal
from core.review import group_proposals_by_chapter, render_proposal_diff
from tests.make_sample_epub import build_sample_epub

ROOT = Path(__file__).resolve().parent.parent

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
    <dc:identifier id="uid">urn:uuid:link-test-0001</dc:identifier>
    <dc:title>Bağlantı Testi</dc:title>
    <dc:language>tr</dc:language>
  </metadata>
  <manifest>
    <item id="ch1" href="chapter1.xhtml" media-type="application/xhtml+xml"/>
    <item id="notes" href="notes.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine>
    <itemref idref="ch1"/>
    <itemref idref="notes"/>
  </spine>
</package>
"""

CHAPTER = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
<head><title>Bölüm</title></head>
<body>
  <h1>BİRİNCİ BÖLÜM</h1>
  <p>Metnin devamı.<sup><a href="#fn1" epub:type="noteref">1</a></sup></p>
  <p>İkinci not.<sup><a href="#fn2" epub:type="noteref">2</a></sup></p>
</body>
</html>
"""

NOTES = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>Notlar</title></head>
<body>
  <p id="footnote-1">1. Kimliği farklı yazılmış dipnot.</p>
  <p>2. Kimliği tamamen kaybolmuş dipnot.</p>
</body>
</html>
"""


def build_link_epub(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", CONTAINER)
        zf.writestr("OEBPS/content.opf", OPF)
        zf.writestr("OEBPS/chapter1.xhtml", CHAPTER)
        zf.writestr("OEBPS/notes.xhtml", NOTES)
    return path


def check_link_repair(tmp_root: Path) -> None:
    source = build_link_epub(tmp_root / "links.epub")
    book = unpack_epub(source, tmp_root / "links_work")
    report = repair_links(book)

    assert report.links_repaired == 2, report.to_dict()
    assert report.ids_added >= 1, report.to_dict()
    assert report.backlinks_added == 2, report.to_dict()

    chapter = parse_xhtml(book.work_dir / "OEBPS" / "chapter1.xhtml").getroot()
    hrefs = [a.get("href") for a in chapter.iter() if a.tag.endswith("a")]
    assert hrefs == ["notes.xhtml#footnote-1", "notes.xhtml#fn2"], hrefs

    notes = parse_xhtml(book.work_dir / "OEBPS" / "notes.xhtml").getroot()
    ids = {el.get("id") for el in notes.iter() if el.get("id")}
    assert {"footnote-1", "fn2"} <= ids, ids
    backlinks = [
        a.get("href")
        for a in notes.iter()
        if a.tag.endswith("a") and "kitap-backlink" in (a.get("class") or "")
    ]
    assert backlinks == ["chapter1.xhtml#fnref1", "chapter1.xhtml#fnref2"], backlinks
    print("  bağlantı onarımı: iki dipnot, iki geri dönüş bağlantısı")


def check_chapter_grouping(tmp_root: Path) -> None:
    sample = build_sample_epub(tmp_root / "group.epub")
    book = unpack_epub(sample, tmp_root / "group_work")
    candidates = detect_chapters(book)
    assert len(candidates) >= 2, [(c.file_href, c.title) for c in candidates]

    chapter_hrefs = {c.file_href for c in candidates}
    assert "chapter1.xhtml" in chapter_hrefs and "chapter2.xhtml" in chapter_hrefs

    proposals = [
        FixProposal(1, "chapter1.xhtml", 1, 0, 6, "kıtabı", "kitabı", "[kıtabı]", "auto"),
        FixProposal(2, "chapter2.xhtml", 1, 0, 6, "kıtabı", "kitabı", "[kıtabı]", "auto"),
    ]
    groups = group_proposals_by_chapter(book, proposals, candidates)
    assert len(groups) == 2, [(g.title, len(g.proposals)) for g in groups]
    assert groups[0].file_href == "chapter1.xhtml"
    assert groups[1].file_href == "chapter2.xhtml"
    assert "birinci" in groups[0].title.lower(), groups[0].title
    assert "kinci" in groups[1].title.lower(), groups[1].title

    html = render_proposal_diff(proposals[0])
    assert "kitabı" in html and "kıtabı" in html
    print(f"  bölüm gruplaması: {len(groups)} bölüm, başlıklar korundu")


def main() -> None:
    tmp_root = ROOT / "samples" / "_links_review_tmp"
    if tmp_root.exists():
        shutil.rmtree(tmp_root)
    tmp_root.mkdir(parents=True)
    try:
        check_link_repair(tmp_root)
        check_chapter_grouping(tmp_root)
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)
    print("\nBAĞLANTI VE BÖLÜM GRUPLAMA TESTLERİ GEÇTİ ✅")


if __name__ == "__main__":
    main()
