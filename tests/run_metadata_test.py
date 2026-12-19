"""Metadata completion + optional EPUB 2->3 conversion."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["EPUB_FIXER_DATA_DIR"] = tempfile.mkdtemp(prefix="meta_test_")

from lxml import etree
from core.epub_io import unpack_epub, pack_epub, EpubBook
from core.models import AppConfig
from core.pipeline import JobOptions, run_job
from tests.make_sample_epub import build_sample_epub

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ["EPUB_FIXER_DATA_DIR"])
OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"


def strip_metadata(epub_path: Path) -> None:
    work = epub_path.parent / "_strip"
    if work.exists():
        shutil.rmtree(work)
    book = unpack_epub(epub_path, work)
    opf = etree.parse(str(book.opf_abs_path))
    meta = opf.getroot().find(f"{{{OPF_NS}}}metadata")
    for tag in ("title", "creator", "language", "identifier"):
        for el in meta.findall(f"{{{DC_NS}}}{tag}"):
            meta.remove(el)
    opf.write(str(book.opf_abs_path), encoding="utf-8", xml_declaration=True)
    out = epub_path.with_name("poor.epub")
    pack_epub(work, out)
    shutil.rmtree(work)
    # replace original
    epub_path.unlink()
    out.rename(epub_path)


def main() -> None:
    sample = DATA / "book.epub"
    build_sample_epub(sample)
    strip_metadata(sample)

    opts = JobOptions(fix_metadata=True, convert_to_epub3=True, write_output=True, write_report=False, create_backup=False)
    report = run_job(sample, AppConfig(provider="ollama"), opts, ROOT)

    print("metadata changes:")
    for c in report.metadata_changes:
        print("  -", c)
    assert any("Başlık" in c for c in report.metadata_changes)
    assert any("Yazar" in c for c in report.metadata_changes)
    assert any("Dil" in c for c in report.metadata_changes)
    assert any("Tanımlayıcı" in c for c in report.metadata_changes)
    assert any("3.0" in c or "gezinme" in c for c in report.metadata_changes)

    # Verify output OPF
    out = sample.with_name("book_fixed.epub")
    assert out.exists()
    work2 = DATA / "verify"
    book2 = unpack_epub(out, work2)
    opf = etree.parse(str(book2.opf_abs_path))
    meta = opf.getroot().find(f"{{{OPF_NS}}}metadata")
    assert meta.find(f"{{{DC_NS}}}title") is not None
    assert meta.find(f"{{{DC_NS}}}creator") is not None
    assert meta.find(f"{{{DC_NS}}}language") is not None
    assert meta.find(f"{{{DC_NS}}}identifier") is not None
    assert opf.getroot().get("version") == "3.0"
    # nav.xhtml created
    assert (work2 / "OEBPS" / "nav.xhtml").exists(), "nav.xhtml not created"
    print("çıktı OPF doğrulandı (3.0 + nav.xhtml)")

    shutil.rmtree(DATA, ignore_errors=True)
    print("\nMETADATA TESTLERİ GEÇTİ ✅")


if __name__ == "__main__":
    main()
