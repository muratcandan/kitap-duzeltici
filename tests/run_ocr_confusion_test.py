"""OCR karışıklık modeli testleri.

Kapsanan davranışlar:
  * Yaygın ABBYY hataları yerel olarak (0 token) düzeltiliyor
  * Belirsiz / kod benzeri tokenlar yerel düzeltilmiyor
  * Büyük harf sınıfı korunuyor
  * Satır içi etiketler (<i>, <span>) bozulmadan düzeltiliyor
  * Yerel düzeltmeler LLM çağrısı üretmiyor
"""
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
from core.ocr_confusions import (
    candidates,
    local_fix,
    real_word_confusion_candidates,
    same_case_class,
)
from core.spell_detector import TurkishSpellDetector
from core.storage import JobStorage
from core.word_boundaries import repair_joined_words

ROOT = Path(__file__).resolve().parent.parent
DICT = ROOT / "assets" / "dictionaries" / "tr_TR"

# word -> expected local fix (None = must stay untouched by the local model)
LOCAL_CASES = {
    "k1tap": "kitap",
    "kadm": "kadın",
    "kad1n": "kadın",
    "Kad1n1n1n": "Kadının",
    "kisi": "kişi",
    "Fandarma": "Jandarma",
    "geIiyor": "geliyor",
    "ogretmen": "öğretmen",
    "h1kaye": "hikaye",
    "kıtabı": "kitabı",
    "K1tap": "Kitap",
    "gosterdi": "gösterdi",
    "lstanbul": "istanbul",
    "hbbi": "tıbbi",
    "hraş": "tıraş",
}

# Tokens the local model must refuse to touch (ambiguity or real codes)
REFUSED_CASES = [
    "B1R",      # BIR mi BİR mi? bağlam gerekir
    "Y1L",
    "B12",      # kod
    "F16",      # kod
    "MP3",      # kod
    "1924",     # salt sayı
    "1ki",      # cümle başı büyük harf sorusu
    "THY",      # sözlükte yok ama kod
    "dağ",      # doğru kelime
    "kitap",    # doğru kelime
]

CHAPTER = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>OCR Testi</title></head>
<body>
  <h1>BİRİNCİ BÖLÜM</h1>
  <p>Öğrenci k1tap masaya bıraktı.</p>
  <p>Kadm uzun süre pencereden dışarı baktı.</p>
  <p>Fandarma kapıda bekliyordu ve kisi hiç konuşmadı.</p>
  <p>Çocuk geIiyor diye bağırdı, öğretmen ise ogretmen sözcüğünü yineledi.</p>
  <p>Okuduğu k1ta<span class="x">bı</span> masanın üstünde kaldı.</p>
  <p>Model numarası F16 ve MP3 çalar metinde korunmalı.</p>
  <p>Kad1n1n1n bugün Yu kan diye yukarıyı gösterdi.</p>
</body>
</html>
"""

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
    <dc:identifier id="uid">urn:uuid:ocr-test-0001</dc:identifier>
    <dc:title>OCR Testi</dc:title>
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


def build_ocr_epub(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", CONTAINER)
        zf.writestr("OEBPS/content.opf", OPF)
        zf.writestr("OEBPS/chapter1.xhtml", CHAPTER)
    return path


def check_local_model(detector: TurkishSpellDetector) -> None:
    for word, expected in LOCAL_CASES.items():
        cand = local_fix(word, detector.is_valid_word)
        got = cand.word if cand else None
        assert got == expected, f"{word}: beklenen {expected}, bulunan {got}"
        print(f"  yerel  {word:10s} -> {got}")

    for word in REFUSED_CASES:
        cand = local_fix(word, detector.is_valid_word)
        assert cand is None, f"{word}: yerel düzeltme yapılmamalı, {cand.word} bulundu"
    print(f"  reddedilen {len(REFUSED_CASES)} belirsiz/kod token doğru şekilde atlandı")

    hints = candidates("B1R", detector.is_valid_word)
    assert hints and hints[0].word in ("BIR", "BİR"), hints
    print(f"  ipucu  B1R -> {[c.word for c in hints]}")

    assert same_case_class("B1R", "BiR") is False
    assert same_case_class("geIiyor", "geliyor") is True
    print("  büyük/küçük harf sınıfı korunuyor")

    for original, expected in (("sınır", "sinir"), ("şu", "su"), ("açı", "acı")):
        assert expected in real_word_confusion_candidates(original, detector.is_valid_word)
    print("  gerçek kelime çiftleri otomatik değil, inceleme adayı olarak işaretleniyor")


def check_pipeline(detector: TurkishSpellDetector, tmp: Path) -> None:
    epub = build_ocr_epub(tmp / "ocr.epub")
    work = tmp / "work"
    book = unpack_epub(epub, work)

    boundary_fixes = repair_joined_words(
        book,
        detector.is_valid_word,
        local_fix=detector.suggest_fix,
        boundary_fix=detector.suggest_boundary_fix,
    )
    assert boundary_fixes > 0

    suspects, stats = detector.scan_book(book, scan_mode="economic")
    assert stats["local_auto"] > 0, stats
    unresolved = [s for s in suspects if s.reason != "ocr_confusion_auto"]
    assert not unresolved, [(s.original_word, s.reason) for s in unresolved]
    print(f"  tarama: {len(suspects)} şüpheli, hepsi yerel çözülebilir")

    job = JobStorage(tmp / "ocr.job.db")
    job_stats = JobStats()
    try:
        proposals = asyncio.run(
            run_correction_pipeline(
                book,
                "ocr-test",
                suspects,
                AppConfig(provider="gemini", api_key="", model="test"),
                job,
                job_stats,
            )
        )
    finally:
        job.close()

    assert job_stats.llm_calls == 0, f"LLM çağrısı yapılmamalı: {job_stats.llm_calls}"
    assert job_stats.tokens_in == 0 and job_stats.tokens_out == 0
    assert job_stats.local_fixes == job_stats.accepted_fixes
    assert proposals and all(p.status == "auto" for p in proposals), [p.status for p in proposals]
    print(f"  düzeltme: {job_stats.local_fixes} yerel, {job_stats.llm_calls} LLM çağrısı, 0 token")

    html = (work / "OEBPS" / "chapter1.xhtml").read_text(encoding="utf-8")
    for expected in (
        "kitap", "Kadın", "Kadının", "Jandarma", "kişi", "geliyor",
        "öğretmen", "Kadının bugün Yukarı diye yukarıyı", "kita<span",
    ):
        assert expected in html, f"eksik: {expected}"
    for untouched in ("F16", "MP3"):
        assert untouched in html, f"korunmalıydı: {untouched}"
    for broken in ("k1tap", "kadm", "kisi", "geIiyor", "ogretmen", "k1ta", "Kad1n1n1n"):
        assert broken not in html, f"düzeltilmedi: {broken}"
    print("  XHTML: düzeltmeler uygulandı, kodlar ve <span> korundu")
    shutil.rmtree(work, ignore_errors=True)


def main() -> None:
    print("OCR KARIŞIKLIK MODELİ TESTLERİ")
    detector = TurkishSpellDetector(DICT)
    check_local_model(detector)
    tmp = Path(tempfile.mkdtemp(prefix="ocr_conf_"))
    try:
        check_pipeline(detector, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\nOCR KARIŞIKLIK TESTLERİ GEÇTİ ✅")


if __name__ == "__main__":
    main()
