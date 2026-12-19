"""User dictionary: protected words are never flagged, fixed pairs are applied free."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["EPUB_FIXER_DATA_DIR"] = tempfile.mkdtemp(prefix="ud_test_")

from core.epub_io import unpack_epub
from core.models import AppConfig
from core.pipeline import JobOptions, run_job
from core.spell_detector import TurkishSpellDetector, get_detector
from core.user_dictionary import UserDictionary, load_user_dictionary, save_user_dictionary
from tests.make_sample_epub import build_sample_epub

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ["EPUB_FIXER_DATA_DIR"])


def main() -> None:
    sample = DATA / "book.epub"
    build_sample_epub(sample)
    work = DATA / "work"
    book = unpack_epub(sample, work)
    from core.sanitizer import sanitize_book

    sanitize_book(book)

    ud = UserDictionary()
    ud.add_protected("Raskolnikov")
    ud.add_replacement("geIiyor", "geliyor")
    save_user_dictionary(ud)

    det = get_detector(ROOT / "assets" / "dictionaries" / "tr_TR")
    suspects, stats = det.scan_book(book, scan_mode="deep", user_dict=ud)
    assert not any("Raskolnikov" in s.original_word for s in suspects), "protected leaked"
    user_fix = [s for s in suspects if s.original_word == "geIiyor"]
    assert user_fix and user_fix[0].reason == "user_dict"
    assert user_fix[0].suggested_fix == "geliyor"
    print(f"tarama: {stats['suspect_count']} şüpheli, korunan kelime sızmadı, sabit düzeltme bulundu")

    # Save/load roundtrip
    loaded = load_user_dictionary()
    assert loaded.protected == ["Raskolnikov"]
    assert loaded.replacements == [("geIiyor", "geliyor")]
    print("kayıt/yükleme turu: OK")

    # Pipeline with explicit user dict produces a user_dict proposal
    sample2 = DATA / "book2.epub"
    build_sample_epub(sample2)
    opts = JobOptions(apply_fixes=False, write_output=False, keep_workdir=True, user_dict=ud)
    report = run_job(sample2, AppConfig(provider="ollama"), opts, ROOT)
    ud_props = [p for p in report.proposals_detail if p.note == "kişisel sözlük"]
    assert ud_props, "pipeline user_dict önerisi üretmedi"
    print(f"boru hattı: {len(ud_props)} kişisel sözlük önerisi")

    # Cleanup
    shutil.rmtree(DATA, ignore_errors=True)
    print("\nKULLANICI SÖZLÜĞÜ TESTLERİ GEÇTİ ✅")


if __name__ == "__main__":
    main()
