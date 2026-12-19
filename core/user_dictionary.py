"""Kullanıcı sözlüğü: kitap/seri bazında özel isimler ve sabit düzeltmeler.

İki iş yapar:

* **Korunan kelimeler** — özel isim, terim, yer adı… Hiç şüpheli sayılmaz,
  modele gitmez, yanlışlıkla "düzeltilmez".
* **Sabit düzeltmeler** — "kıtabı → kitabı" gibi kullanıcının bildiği OCR
  hataları. Taranırken doğrudan uygulanır: 0 token.

Dosya, ayarlarla aynı klasörde `user_dictionary.json` olarak durur. Testler ve
taşınabilir kullanım için EPUB_FIXER_DATA_DIR ile yer değiştirilebilir.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

from core.ocr_confusions import case_class, split_suffix
from core.paths import user_dictionary_path

# Same alphabet as the scanner; keeps "İ" handling correct when uppercasing.
def tr_lower(s: str) -> str:
    return s.replace("İ", "i").replace("I", "ı").lower()


def tr_upper(s: str) -> str:
    return s.replace("i", "İ").replace("ı", "I").upper()


def tr_capitalize(s: str) -> str:
    if not s:
        return s
    first = "İ" if s[0] == "i" else "I" if s[0] == "ı" else s[0].upper()
    return first + tr_lower(s[1:])


@dataclass
class UserDictionary:
    # Kept as lists so the dialog can show the user's own order.
    protected: List[str] = field(default_factory=list)
    replacements: List[Tuple[str, str]] = field(default_factory=list)
    rejected: List[Tuple[str, str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._protected_keys: Set[str] = set()
        self._replacement_map: Dict[str, str] = {}
        self._rejected_keys: Set[Tuple[str, str]] = set()
        self._reindex()

    def _reindex(self) -> None:
        self._protected_keys = {tr_lower(w.strip()) for w in self.protected if w.strip()}
        self._replacement_map = {}
        for wrong, right in self.replacements:
            wrong = wrong.strip()
            right = right.strip()
            if wrong and right:
                self._replacement_map[tr_lower(wrong)] = right
        self._rejected_keys = {
            (tr_lower(w.strip()), tr_lower(r.strip())) for w, r in self.rejected if w.strip() and r.strip()
        }

    # ---------- editing ----------
    def add_protected(self, word: str) -> bool:
        word = word.strip()
        if not word:
            return False
        if tr_lower(word) in self._protected_keys:
            return False
        self.protected.append(word)
        self._reindex()
        return True

    def remove_protected(self, word: str) -> None:
        key = tr_lower(word.strip())
        self.protected = [w for w in self.protected if tr_lower(w) != key]
        self._reindex()

    def add_replacement(self, wrong: str, right: str) -> bool:
        wrong = wrong.strip()
        right = right.strip()
        if not wrong or not right or tr_lower(wrong) == tr_lower(right):
            return False
        key = tr_lower(wrong)
        self.replacements = [
            (w, r) for (w, r) in self.replacements if tr_lower(w) != key
        ]
        self.replacements.append((wrong, right))
        self._reindex()
        return True

    def remove_replacement(self, wrong: str) -> None:
        key = tr_lower(wrong.strip())
        self.replacements = [(w, r) for (w, r) in self.replacements if tr_lower(w) != key]
        self._reindex()

    # ---------- rejected (learned) ----------
    def add_rejected(self, original: str, fixed: str) -> bool:
        original = original.strip()
        fixed = fixed.strip()
        if not original or not fixed or tr_lower(original) == tr_lower(fixed):
            return False
        key = (tr_lower(original), tr_lower(fixed))
        if key in self._rejected_keys:
            return False
        self.rejected.append((original, fixed))
        self._reindex()
        return True

    def remove_rejected(self, original: str, fixed: str) -> None:
        key = (tr_lower(original.strip()), tr_lower(fixed.strip()))
        self.rejected = [
            (w, r) for (w, r) in self.rejected
            if (tr_lower(w), tr_lower(r)) != key
        ]
        self._reindex()

    def is_rejected(self, original: str, fixed: str) -> bool:
        return (tr_lower(original.strip()), tr_lower(fixed.strip())) in self._rejected_keys

    # ---------- queries used by the scanner ----------
    def is_protected(self, token: str) -> bool:
        stem, _, _ = split_suffix(token)
        return tr_lower(stem) in self._protected_keys

    def replacement_for(self, token: str) -> Optional[str]:
        """Returns the fixed token, matching the scanner's capitalisation."""
        stem, apostrophe, suffix = split_suffix(token)
        right = self._replacement_map.get(tr_lower(stem))
        if right is None:
            return None
        cls = case_class(stem)
        if cls == "upper":
            right = tr_upper(right)
        elif cls == "title":
            right = tr_capitalize(right)
        return right + apostrophe + suffix

    def is_empty(self) -> bool:
        return not self.protected and not self.replacements

    def summary(self) -> str:
        return f"{len(self.protected)} korunan kelime, {len(self.replacements)} sabit düzeltme, {len(self.rejected)} reddedilen"

    def merge(self, other: "UserDictionary") -> None:
        """Merge *other* into this dictionary; later entries take precedence."""
        for word in other.protected:
            self.add_protected(word)
        for wrong, right in other.replacements:
            self.add_replacement(wrong, right)
        for original, fixed in other.rejected:
            self.add_rejected(original, fixed)


def _parse(data: object) -> UserDictionary:
    if not isinstance(data, dict):
        return UserDictionary()

    protected_raw = data.get("protected", [])
    protected = [str(w) for w in protected_raw if str(w).strip()] if isinstance(protected_raw, list) else []

    replacements: List[Tuple[str, str]] = []
    raw_replacements = data.get("replacements", [])
    if isinstance(raw_replacements, list):
        for item in raw_replacements:
            if isinstance(item, dict) and "wrong" in item and "right" in item:
                replacements.append((str(item["wrong"]), str(item["right"])))
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                replacements.append((str(item[0]), str(item[1])))
    elif isinstance(raw_replacements, dict):
        # Tolerate a simple {wrong: right} mapping written by hand.
        replacements = [(str(k), str(v)) for k, v in raw_replacements.items()]

    rejected: List[Tuple[str, str]] = []
    raw_rejected = data.get("rejected", [])
    if isinstance(raw_rejected, list):
        for item in raw_rejected:
            if isinstance(item, dict) and "original" in item and "fixed" in item:
                rejected.append((str(item["original"]), str(item["fixed"])))
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                rejected.append((str(item[0]), str(item[1])))

    return UserDictionary(protected=protected, replacements=replacements, rejected=rejected)


def load_user_dictionary(path: Optional[Path] = None) -> UserDictionary:
    target = path or user_dictionary_path()
    if not target.exists():
        return UserDictionary()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return UserDictionary()
    return _parse(data)


def save_user_dictionary(dictionary: UserDictionary, path: Optional[Path] = None) -> Path:
    target = path or user_dictionary_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "protected": list(dictionary.protected),
        "replacements": [
            {"wrong": wrong, "right": right} for wrong, right in dictionary.replacements
        ],
        "rejected": [
            {"original": original, "fixed": fixed} for original, fixed in dictionary.rejected
        ],
    }
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def load_user_dictionaries(paths: Iterable[Path]) -> UserDictionary:
    """Load several dictionaries in order; later files override earlier ones."""
    result = UserDictionary()
    for path in paths:
        result.merge(load_user_dictionary(path))
    return result


def book_dictionary_paths(epub_path: Path) -> List[Path]:
    """Return global, folder/series, and book-specific dictionary paths."""
    epub_path = Path(epub_path)
    return [
        user_dictionary_path(),
        epub_path.parent / "dictionary.json",
        epub_path.with_name(f"{epub_path.stem}.dictionary.json"),
    ]


def load_dictionary_for_book(epub_path: Path) -> UserDictionary:
    return load_user_dictionaries(book_dictionary_paths(epub_path))


def save_dictionary_for_book(dictionary: UserDictionary, epub_path: Path) -> Path:
    """Persist learned entries beside the book for portable, scoped reuse."""
    return save_user_dictionary(dictionary, Path(epub_path).with_name(
        f"{Path(epub_path).stem}.dictionary.json"
    ))
