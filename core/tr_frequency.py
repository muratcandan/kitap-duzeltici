"""Built-in Turkish word frequency table for zero-LLM OCR disambiguation.

Ranks common Turkish words by corpus frequency so local OCR repair can settle
ambiguous candidates (e.g. 'kisi' -> 'kişi' vs 'kısı', 'oldugu' -> 'olduğu')
and score split/merge hypotheses without calling an LLM.

An optional external TSV file (``word<TAB>count``) at
``assets/dictionaries/tr_freq.tsv`` or ``<app_data_dir>/tr_freq.tsv`` is merged
automatically if present.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Dict

from core.paths import app_data_dir

# Tiered frequency weights (higher = more frequent in Turkish prose).
_TIER_1000 = (
    "ve", "bir", "bu", "da", "de", "için", "ile", "olarak", "ne", "o",
    "ama", "daha", "çok", "gibi", "en", "kadar", "var", "yok", "olan",
    "oldu", "olduğu", "olduğunu", "değil", "mi", "mı", "mu", "mü", "ki",
    "ben", "sen", "biz", "siz", "onlar", "onun", "benim", "senin", "kendi",
    "her", "hiç", "hep", "şimdi", "sonra", "önce", "zaman", "gün", "yıl",
    "şey", "insan", "kadın", "erkek", "çocuk", "adam", "kişi", "yer", "el",
    "göz", "yüz", "ses", "söz", "ev", "kapı", "yol", "büyük", "küçük",
    "yeni", "eski", "iyi", "kötü", "güzel", "doğru", "uzun", "kısa",
    "ancak", "fakat", "çünkü", "eğer", "ise", "göre", "karşı", "üzerine",
    "içinde", "arasında", "hakkında", "birlikte", "böyle", "şöyle", "öyle",
    "nasıl", "neden", "niçin", "nerede", "kim", "hangi", "bütün", "tüm",
    "biraz", "birçok", "birkaç", "başka", "yalnız", "sadece", "artık",
    "henüz", "hâlâ", "hala", "belki", "sanki", "meğer", "yine", "gene",
)

_TIER_500 = (
    "kitap", "kitabı", "kitabın", "kitapta", "öğretmen", "öğrenci", "okul",
    "sınıf", "ders", "bilgi", "düşünce", "duygu", "duygusal", "sorun",
    "sorunu", "sorununu", "durum", "olay", "konu", "örnek", "sonuç",
    "neden", "amaç", "yöntem", "sistem", "dünya", "hayat", "yaşam", "aile",
    "anne", "baba", "kardeş", "arkadaş", "komşu", "genç", "yaşlı", "kız",
    "sabah", "akşam", "gece", "öğle", "saat", "dakika", "hafta", "ay",
    "su", "ekmek", "yemek", "çay", "kahve", "masa", "sandalye", "pencere",
    "oda", "sokak", "cadde", "şehir", "köy", "ülke", "devlet", "millet",
    "tarih", "bilim", "sanat", "müzik", "resim", "şiir", "roman", "hikaye",
    "hikâye", "kalem", "kağıt", "kâğıt", "mektup", "gazete", "haber",
    "sevgi", "aşk", "korku", "umut", "mutlu", "üzgün", "sakin", "hızlı",
    "yavaş", "kolay", "zor", "açık", "kapalı", "temiz", "kirli", "sıcak",
    "soğuk", "karanlık", "aydınlık", "sessiz", "yüksek", "alçak", "derin",
    "yakın", "uzak", "erken", "geç", "az", "fazla", "tam", "yarım",
    "geldi", "geliyor", "gelecek", "gitti", "gidiyor", "gidecek", "baktı",
    "bakıyor", "gördü", "görüyor", "duydu", "duyuyor", "söyledi", "söylüyor",
    "dedi", "diyor", "yaptı", "yapıyor", "aldı", "alıyor", "verdi", "veriyor",
    "açtı", "açıyor", "kapattı", "kaldı", "kalıyor", "başladı", "bitti",
    "okudu", "okuyor", "yazdı", "yazıyor", "bildi", "biliyor", "düşündü",
    "hissetti", "istedi", "istiyor", "çalıştı", "oturdu", "kalktı", "yürüdü",
    "koştu", "durdu", "döndü", "bekledi", "anladı", "unuttu", "hatırladı",
    "buldu", "kaybetti", "sordu", "cevap", "yanıt", "tıbbi", "tıraş",
    "jandarma", "polis", "doktor", "hasta", "hastane", "sağlık", "para",
    "iş", "güç", "hak", "hukuk", "özgürlük", "adalet", "barış", "savaş",
    "toprak", "deniz", "gök", "güneş", "ay", "yıldız", "ağaç", "çiçek",
    "kuş", "at", "köpek", "kedi", "renk", "beyaz", "siyah", "kırmızı",
    "mavi", "yeşil", "sarı", "tek", "çift", "ilk", "son", "orta", "ikinci",
    "birinci", "üçüncü", "iki", "üç", "dört", "beş", "altı", "yedi",
    "sekiz", "dokuz", "on", "yüz", "bin",
)

_BUILTIN_FREQ: Dict[str, int] = {}
for _w in _TIER_500:
    _BUILTIN_FREQ[_w] = 500
for _w in _TIER_1000:
    _BUILTIN_FREQ[_w] = 1000

_EXT_LOCK = threading.Lock()
_EXT_FREQ: Dict[str, int] | None = None


def _tr_lower(word: str) -> str:
    return word.replace("İ", "i").replace("I", "ı").lower()


def _load_external_freq() -> Dict[str, int]:
    global _EXT_FREQ
    if _EXT_FREQ is not None:
        return _EXT_FREQ
    with _EXT_LOCK:
        if _EXT_FREQ is not None:
            return _EXT_FREQ
        merged: Dict[str, int] = {}
        root = Path(__file__).resolve().parent.parent
        candidates = [
            root / "assets" / "dictionaries" / "tr_freq.tsv",
            app_data_dir() / "tr_freq.tsv",
        ]
        for path in candidates:
            if not path.exists():
                continue
            try:
                for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                    parts = line.strip().split("\t")
                    if len(parts) >= 2:
                        w = _tr_lower(parts[0].strip())
                        try:
                            cnt = int(parts[1])
                        except ValueError:
                            continue
                        if w and cnt > merged.get(w, 0):
                            merged[w] = cnt
            except OSError:
                continue
        _EXT_FREQ = merged
        return _EXT_FREQ


def reload_external_freq() -> None:
    """Clears the cached external frequency table so a newly built TSV is loaded."""
    global _EXT_FREQ
    with _EXT_LOCK:
        _EXT_FREQ = None


def word_frequency(word: str) -> int:
    """Returns a non-negative corpus frequency weight for *word*."""
    lw = _tr_lower(word)
    ext = _load_external_freq().get(lw, 0)
    builtin = _BUILTIN_FREQ.get(lw, 0)
    return max(ext, builtin)


def known_valid_words() -> frozenset[str]:
    """Returns O(1) fast-path set of Hunspell-verified Turkish words."""
    ext = _load_external_freq()
    return frozenset(ext.keys()) | frozenset(_BUILTIN_FREQ.keys())
