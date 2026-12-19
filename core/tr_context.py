"""Local Turkish bigram & context scorer for zero-LLM real-word OCR repair.

Resolves real-word OCR confusions (such as 'r/ı <-> n/m': 'kanarmıştı' ->
'kararmıştı') in <1 ms using:
1. Document-internal bigrams collected from the book itself,
2. Curated Turkish collocation bigrams,
3. An optional external TSV (``w1<TAB>w2<TAB>count``) at
   ``assets/dictionaries/tr_bigrams.tsv`` or ``<app_data_dir>/tr_bigrams.tsv``.
"""
from __future__ import annotations

import threading
from collections import Counter
from pathlib import Path
from typing import Dict, Optional, Tuple

from core.paths import app_data_dir

_BUILTIN_BIGRAMS: Dict[Tuple[str, str], int] = {
    ("hava", "kararmıştı"): 500,
    ("ortalık", "kararmıştı"): 500,
    ("gözleri", "kararmıştı"): 500,
    ("gözü", "kararmıştı"): 400,
    ("akşam", "kararmıştı"): 300,
    ("söz", "konusu"): 600,
    ("dikkat", "çekti"): 500,
    ("karar", "verdi"): 600,
    ("devam", "etti"): 600,
    ("yardım", "etti"): 500,
    ("kabul", "etti"): 600,
    ("fark", "etti"): 500,
    ("teşekkür", "etti"): 500,
    ("rica", "etti"): 400,
    ("hareket", "etti"): 500,
    ("takip", "etti"): 400,
    ("ifade", "etti"): 500,
    ("işaret", "etti"): 400,
    ("buna", "göre"): 600,
    ("bunun", "için"): 600,
    ("bundan", "sonra"): 500,
    ("şu", "anda"): 600,
    ("o", "anda"): 500,
    ("ertesi", "gün"): 500,
    ("geçen", "yıl"): 400,
    ("uzun", "süre"): 500,
    ("kısa", "süre"): 500,
    ("ilk", "kez"): 500,
    ("son", "kez"): 400,
    ("aynı", "şekilde"): 500,
    ("diğer", "yandan"): 500,
    ("öte", "yandan"): 500,
    ("genel", "olarak"): 500,
    ("her", "şey"): 600,
    ("bir", "şey"): 600,
    ("yan", "yana"): 500,
    ("üst", "üste"): 500,
    ("karşı", "karşıya"): 500,
    ("el", "ele"): 400,
    ("göz", "göze"): 400,
    ("yüz", "yüze"): 400,
}

_EXT_LOCK = threading.Lock()
_EXT_BIGRAMS: Optional[Dict[Tuple[str, str], int]] = None


def _tr_lower(word: str) -> str:
    return word.replace("İ", "i").replace("I", "ı").lower()


def _load_external_bigrams() -> Dict[Tuple[str, str], int]:
    global _EXT_BIGRAMS
    if _EXT_BIGRAMS is not None:
        return _EXT_BIGRAMS
    with _EXT_LOCK:
        if _EXT_BIGRAMS is not None:
            return _EXT_BIGRAMS
        merged: Dict[Tuple[str, str], int] = {}
        root = Path(__file__).resolve().parent.parent
        candidates = [
            root / "assets" / "dictionaries" / "tr_bigrams.tsv",
            app_data_dir() / "tr_bigrams.tsv",
        ]
        for path in candidates:
            if not path.exists():
                continue
            try:
                for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                    parts = line.strip().split("\t")
                    if len(parts) >= 3:
                        w1 = _tr_lower(parts[0].strip())
                        w2 = _tr_lower(parts[1].strip())
                        try:
                            cnt = int(parts[2])
                        except ValueError:
                            continue
                        if w1 and w2 and cnt > merged.get((w1, w2), 0):
                            merged[(w1, w2)] = cnt
            except OSError:
                continue
        _EXT_BIGRAMS = merged
        return _EXT_BIGRAMS


def reload_external_bigrams() -> None:
    """Clears the cached external bigram table so a newly built TSV is loaded."""
    global _EXT_BIGRAMS
    with _EXT_LOCK:
        _EXT_BIGRAMS = None


def bigram_score(
    w1: str,
    w2: str,
    book_bigrams: Optional[Counter[Tuple[str, str]]] = None,
) -> int:
    if not w1 or not w2:
        return 0
    key = (_tr_lower(w1), _tr_lower(w2))
    cnt = book_bigrams.get(key, 0) if book_bigrams else 0
    # A single occurrence in the book is the suspect sentence itself; require
    # recurrence (>= 2) before treating a book bigram as supporting evidence.
    book_val = cnt * 25 if cnt >= 2 else 0
    ext_val = _load_external_bigrams().get(key, 0)
    builtin_val = _BUILTIN_BIGRAMS.get(key, 0)
    return max(book_val, ext_val, builtin_val)


def context_score(
    prev_word: str,
    word: str,
    next_word: str,
    book_bigrams: Optional[Counter[Tuple[str, str]]] = None,
) -> int:
    return bigram_score(prev_word, word, book_bigrams) + bigram_score(
        word, next_word, book_bigrams
    )
