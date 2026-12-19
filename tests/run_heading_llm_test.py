"""Başlık odaklı LLM ikinci geçişi.

Yalnızca OCR sinyali taşıyan başlık kelimeleri modele sorulur; gövde metni,
özel isimler ve işaretlenmemiş kelimeler değişmez. Satır içi etiketler korunur.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.chapter_engine import detect_chapters
from core.epub_io import unpack_epub
from core.heading_llm import fix_headings_with_llm, needs_llm
from core.llm_adapter import LLMAdapter, LLMResponse
from core.models import AppConfig
from core.spell_detector import tr_lower

ROOT = Path(__file__).resolve().parent.parent

CONTENT = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>Başlık LLM Testi</title><link rel="stylesheet" href="style.css"/></head>
<body class="book">
  <h1>Erkeğin Yolu</h1>
  <h2>Yaşamdaki Bir Şeyin Tamamlanacağini Bırak</h2>
  <p>Bu gövde paragrafı Tamamlanacağini kelimesini içerir ve başlık değildir,
     bu yüzden dokunulmamalıdır.</p>
  <h2>Kadınlar <i>Gerçekten</i> Ne İster</h2>
  <p>Ara paragraf.</p>
  <h2>Saf Başlık <i>Tamamlanacağini</i> Son</h2>
  <p>Ara paragraf.</p>
  <h2>David Deida</h2>
  <p>Ara paragraf.</p>
  <h2>12 Hayatındaki Her Şeyi Değiştirmeye istekli Ol</h2>
  <p>Ara paragraf.</p>
  <h2>Bir Kadının Kendi DuygusalSorununu Düzeltmesini Tavsiye Etme</h2>
</body>
</html>
"""

OPF = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:heading-llm-test</dc:identifier>
    <dc:title>Başlık LLM Testi</dc:title>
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

VALID = {
    "erkeğin", "yolu", "yaşamdaki", "bir", "şeyin", "tamamlanacağını",
    "bırak", "bu", "gövde", "paragrafı", "kelimesini", "içerir", "ve",
    "başlık", "değildir", "yüzden", "dokunulmamalıdır", "kadınlar",
    "gerçekten", "ne", "ister", "saf", "son", "deida",
}


class FakeDetector:
    """Minimal dictionary: Hunspell gibi büyük/küçük harfe duyarsız."""

    def is_valid_word(self, word: str) -> bool:
        core = tr_lower(word.strip(".,;:!?\"'“”‘’()[]{}…—–-"))
        return core in VALID


def build(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", CONTAINER)
        zf.writestr("OEBPS/content.opf", OPF)
        zf.writestr("OEBPS/book.xhtml", CONTENT)
        zf.writestr("OEBPS/style.css", "body { font-family: serif; }")
    return path


async def fake_complete(self, system_prompt, user_prompt, max_retries=3):  # noqa: ANN001
    payload = json.loads(user_prompt)
    assert "başlık" in system_prompt and "JSON" in system_prompt
    fixes = {}
    for item in payload:
        heading = item["heading"]
        if "Saf Başlık" in heading:
            # İşaretlenmemiş 'Başlık' kelimesini değiştirmeye çalışır:
            # sadece 'Tamamlanacağini' düzeltilmelidir.
            fixes[item["id"]] = "Saf Başka Tamamlanacağını Son"
        elif "istekli" in heading:
            fixes[item["id"]] = heading.replace("istekli", "İstekli")
        elif "DuygusalSorununu" in heading:
            fixes[item["id"]] = heading.replace(
                "DuygusalSorununu", "Duygusal Sorununu"
            )
        else:
            fixes[item["id"]] = heading.replace(
                "Tamamlanacağini", "Tamamlanacağını"
            )
    return LLMResponse(
        text=json.dumps(
            [{"id": key, "fix": value} for key, value in fixes.items()],
            ensure_ascii=False,
        ),
        tokens_in=50,
        tokens_out=30,
    )


def main() -> None:
    sample = build(ROOT / "samples" / "heading_llm_book.epub")
    work = ROOT / "samples" / "_work_heading_llm"
    if work.exists():
        shutil.rmtree(work)

    book = unpack_epub(sample, work)
    detector = FakeDetector()  # type: ignore[arg-type]
    candidates = [c for c in detect_chapters(book) if c.level <= 2]

    assert needs_llm("Tamamlanacağini", detector) is True
    assert needs_llm("KAD1N", detector) is True
    assert needs_llm("NATO", detector) is False
    assert needs_llm("David", detector) is False
    assert needs_llm("3", detector) is False

    original = LLMAdapter.complete
    LLMAdapter.complete = fake_complete  # type: ignore[assignment]
    try:
        report = asyncio.run(
            fix_headings_with_llm(
                book,
                candidates,
                AppConfig(provider="ollama", model="test-model"),
                detector=detector,
            )
        )
    finally:
        LLMAdapter.complete = original  # type: ignore[assignment]

    print(
        "Tarama:", report.headings_scanned,
        "sorulan:", report.headings_asked,
        "düzeltilen:", report.headings_fixed,
        "kelime:", report.words_fixed,
    )
    for fix in report.fixes:
        print("FIX:", fix.file_href, "|", fix.before, "->", fix.after, fix.changes)

    assert report.headings_asked == 4, report.to_dict()
    assert report.headings_fixed == 4, report.to_dict()
    assert report.words_fixed == 4, report.to_dict()
    saf = next(fix for fix in report.fixes if "Saf" in fix.before)
    assert "Başka" not in saf.after, saf.after

    path = work / "OEBPS" / "book.xhtml"
    text = path.read_text(encoding="utf-8")

    # Başlıklar düzeldi, satır içi etiket korundu.
    assert "Tamamlanacağını Bırak" in text
    assert "<i>Tamamlanacağını</i>" in text
    # Gövde metni değişmedi.
    assert "paragrafı Tamamlanacağini kelimesini" in text
    # İşaretlenmemiş kelime modelin isteğine rağmen korunuyor.
    assert "Başka" not in text and "Başlık" in text
    # Büyük/küçük harf kayması düzeltildi.
    assert "İstekli" in text and "istekli" not in text
    # Bitişik OCR kelimesi güvenli biçimde ayrıldı.
    assert "Duygusal Sorununu" in text and "DuygusalSorununu" not in text
    # Özel isim korunuyor.
    assert "David Deida" in text

    print("\nBAŞLIK LLM İKİNCİ GEÇİŞ TESTLERİ GEÇTİ ✅")


if __name__ == "__main__":
    main()
