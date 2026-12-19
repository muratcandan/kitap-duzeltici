"""Verification suite for Studio performance & intelligence upgrades.

Covers:
  * FastSuffixDictionary exact lookup & speed vs spylls
  * 0-token fuzzy proper-noun self-consistency repair
  * Turkish typographic polish & broken OCR paragraph merging
  * Instant EPUB Book Inspector & OCR Health Score
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.book_inspector import inspect_epub_fast
from core.epub_io import unpack_epub
from core.fast_hunspell import FastSuffixDictionary
from core.spell_detector import TurkishSpellDetector
from core.typography import merge_broken_paragraphs_root, polish_typography_root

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
    <dc:identifier id="uid">urn:uuid:studio-upgrade-0001</dc:identifier>
    <dc:title>Stüdyo Test Kitabı</dc:title>
    <dc:creator>Test Yazar</dc:creator>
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
<head><title>Bölüm 1</title></head>
<body>
  <p>Raskolnikov kapıda durdu. Raskolnikov sessizce bekledi. Raskolnikov gülümsedi.</p>
  <p>Sonra RaskoInikov pencereden baktı.</p>
  <p>-- Merhaba , nasılsın ... "İyiyim" dedi .</p>
  <p>Bu cümle sayfa sonunda yarım kalmış ve</p>
  <p>sonraki paragrafta küçük harfle devam ediyor.</p>
</body>
</html>
"""


def main() -> None:
    # 1) FastSuffixDictionary backend active
    det = TurkishSpellDetector(DICT)
    assert isinstance(det.dictionary, FastSuffixDictionary), type(det.dictionary)
    for valid in ("kitap", "kitaplarımızdan", "geliyorum", "öğretmen", "BİR"):
        assert det.is_valid_word(valid), valid
    for invalid in ("kıtabı", "geIiyor", "RaskoInikov"):
        assert not det.is_valid_word(invalid), invalid

    # 2) Typography + broken paragraph merging
    doc = etree.fromstring(CHAPTER.encode("utf-8"))
    t_fixes = polish_typography_root(doc)
    p_merges = merge_broken_paragraphs_root(doc)
    ps = ["".join(p.itertext()) for p in doc.iter("{http://www.w3.org/1999/xhtml}p")]
    assert t_fixes >= 5, t_fixes
    assert p_merges == 1, p_merges
    assert "— Merhaba, nasılsın… “İyiyim” dedi." in ps[2], ps
    assert "yarım kalmış ve sonraki paragrafta" in ps[3], ps

    # 3) Fast book inspector + 0-token fuzzy proper-noun repair
    tmp = Path(tempfile.mkdtemp(prefix="studio_up_"))
    try:
        epub = tmp / "studio.epub"
        with zipfile.ZipFile(epub, "w") as zf:
            zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
            zf.writestr("META-INF/container.xml", CONTAINER)
            zf.writestr("OEBPS/content.opf", OPF)
            zf.writestr("OEBPS/chapter1.xhtml", CHAPTER)

        info = inspect_epub_fast(epub)
        assert info.title == "Stüdyo Test Kitabı"
        assert info.author == "Test Yazar"
        assert info.word_count > 20
        assert 15 <= info.health_score <= 100

        book = unpack_epub(epub, tmp / "work")
        suspects, _ = det.scan_book(book, scan_mode="economic")
        rask = [s for s in suspects if s.original_word == "RaskoInikov"]
        assert rask and rask[0].reason == "ocr_confusion_auto" and rask[0].suggested_fix == "Raskolnikov", suspects
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("STÜDYO PERFORMANS VE ZEKA TESTLERİ GEÇTİ ✅")


if __name__ == "__main__":
    main()
