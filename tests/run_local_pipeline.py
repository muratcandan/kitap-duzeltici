"""Runs the local part of the pipeline (no API) and reports what it finds."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.epub_io import pack_epub, unpack_epub, validate_epub_xml
from core.sanitizer import sanitize_book
from core.spell_detector import TurkishSpellDetector
from tests.make_sample_epub import build_sample_epub

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    sample = ROOT / "samples" / "sample_book.epub"
    build_sample_epub(sample)

    work_dir = ROOT / "samples" / "_work"
    if work_dir.exists():
        shutil.rmtree(work_dir)

    book = unpack_epub(sample, work_dir)
    print(f"Kitap: {book.title} / {book.author} / {book.language}")
    print(f"Spine: {book.spine_hrefs()}")

    stats = sanitize_book(book)
    print(f"Sanitizer: {stats}")

    detector = TurkishSpellDetector(ROOT / "assets" / "dictionaries" / "tr_TR")

    for mode in ("economic", "deep"):
        suspects, scan_stats = detector.scan_book(book, scan_mode=mode)  # type: ignore[arg-type]
        print(f"\n[{mode}] tarama: {scan_stats}")
        for s in suspects[:15]:
            print(f"  #{s.id} '{s.original_word}' ({s.reason}) -> ...{s.context_snippet[:70]}...")

    print("\n--- Temizlenmiş metin ---")
    for href in book.spine_hrefs():
        path = book.resolve_href(href)
        from core.epub_io import parse_xhtml

        tree = parse_xhtml(path)
        for el in tree.getroot().iter():
            if el.tag.rsplit("}", 1)[-1].lower() == "p":
                print(f"  {href}: {''.join(el.itertext()).strip()}")

    problems = validate_epub_xml(book)
    print(f"\nXML doğrulama: {'SORUN YOK' if not problems else problems}")

    out = ROOT / "samples" / "sample_book_rebuilt.epub"
    pack_epub(work_dir, out)
    print(f"Yeniden paketlendi: {out} ({out.stat().st_size} bayt)")


if __name__ == "__main__":
    main()
