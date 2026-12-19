"""Turkish OCR confusion model.

ABBYY FineReader (and every other OCR engine) confuses characters that look
alike in the scanned font. Turkish adds a second layer: the dotted/dotless
``i`` / ``ı`` pair, ``ş``/``s``, ``ğ``/``g``, ``ç``/``c``, ``ö``/``o`` and
``ü``/``u`` are routinely collapsed because the diacritics are tiny marks that
survive scanning badly.

This module turns those observations into candidate words:

    "k1tap"  -> kitap, kıtap
    "B1R"    -> BIR, BİR, BIR ...
    "geIiyor"-> geliyor
    "kadm"   -> kadın
    "Fandarma" -> Jandarma
    "kisi"   -> kişi

Two consumers use it:

* :func:`local_fix` — when exactly **one** minimal-edit candidate is a real
  Turkish word, the correction is unambiguous and can be applied without any
  LLM call (zero tokens, deterministic).
* :func:`candidates` — the ranked shortlist is handed to the model as a hint,
  so even ambiguous cases are cheap and much more accurate.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

Validator = Callable[[str], bool]

DIGITS = frozenset("0123456789")
_APOSTROPHE_RE = re.compile(r"['\u2019]")

# ---------------------------------------------------------------------------
# The confusion graph.
#
# char -> ((replacement, weight, family), ...)
# Weight is a rough confidence that *this* substitution is the real OCR
# mistake: 0.9 = the glyphs are nearly identical, 0.4 = plausible but rare.
# More than one character is allowed as a replacement ("m" -> "ın"), which is
# how ABBYY turns the two-letter sequence into a single glyph (and back).
# ---------------------------------------------------------------------------
_CONF: Dict[str, Tuple[Tuple[str, float, str], ...]] = {
    # --- Turkish diacritics: dropped or added by the scanner ---------------
    "ı": (("i", 0.90, "diacritic"), ("1", 0.55, "digit"), ("l", 0.40, "shape"),
          ("t", 0.35, "shape"), ("İ", 0.30, "diacritic")),
    "i": (("ı", 0.90, "diacritic"), ("l", 0.70, "shape"), ("1", 0.60, "digit"),
          ("î", 0.25, "diacritic")),
    "ş": (("s", 0.85, "diacritic"), ("5", 0.30, "digit")),
    "s": (("ş", 0.80, "diacritic"), ("5", 0.30, "digit")),
    "ğ": (("g", 0.80, "diacritic"), ("", 0.35, "diacritic"), ("9", 0.20, "digit")),
    "g": (("ğ", 0.80, "diacritic"), ("9", 0.25, "digit")),
    "ç": (("c", 0.85, "diacritic"),),
    "c": (("ç", 0.80, "diacritic"), ("e", 0.20, "shape")),
    "ö": (("o", 0.75, "diacritic"), ("0", 0.30, "digit")),
    "o": (("ö", 0.70, "diacritic"), ("0", 0.75, "digit")),
    "ü": (("u", 0.75, "diacritic"),),
    "u": (("ü", 0.70, "diacritic"), ("n", 0.25, "shape")),
    "â": (("a", 0.50, "diacritic"),),
    "î": (("i", 0.50, "diacritic"),),
    "û": (("u", 0.50, "diacritic"),),
    # --- i / I / l / 1 / | : the classic vertical-stem family --------------
    "I": (("1", 0.95, "shape"), ("l", 0.90, "shape"), ("İ", 0.60, "diacritic")),
    "İ": (("I", 0.50, "diacritic"), ("l", 0.35, "shape"), ("1", 0.40, "digit")),
    "l": (("I", 0.85, "shape"), ("1", 0.80, "shape"), ("i", 0.70, "shape"),
          ("ı", 0.40, "shape")),
    "1": (("I", 0.90, "shape"), ("İ", 0.85, "shape"), ("l", 0.80, "shape"),
          ("i", 0.55, "shape"), ("ı", 0.40, "shape")),
    "|": (("I", 0.80, "shape"), ("l", 0.75, "shape"), ("1", 0.70, "shape")),
    # --- Other glyph pairs reported from real ABBYY output -----------------
    "F": (("J", 0.85, "shape"),),
    "J": (("F", 0.85, "shape"),),
    "e": (("r", 0.50, "shape"), ("c", 0.20, "shape")),
    "r": (("e", 0.45, "shape"), ("n", 0.45, "shape")),
    "t": (("ı", 0.45, "shape"), ("l", 0.25, "shape")),
    "n": (("h", 0.30, "shape"), ("m", 0.20, "ri_nm"), ("rı", 0.30, "ri_nm"),
          ("r", 0.45, "ri_nm")),
    "h": (("n", 0.30, "shape"), ("b", 0.20, "shape"), ("tı", 0.50, "tı_h")),
    "m": (("n", 0.40, "ri_nm"), ("ın", 0.55, "ri_nm"), ("rı", 0.30, "ri_nm"),
          ("rn", 0.30, "ri_nm")),
    "d": (("cl", 0.30, "shape"),),
    "v": (("w", 0.25, "shape"),),
    "w": (("v", 0.25, "shape"),),
    # --- Digits that look like letters ------------------------------------
    "0": (("O", 0.90, "digit"), ("o", 0.70, "digit")),
    "O": (("0", 0.85, "digit"), ("ö", 0.35, "diacritic")),
    "5": (("S", 0.85, "digit"), ("s", 0.45, "digit")),
    "S": (("5", 0.80, "digit"), ("ş", 0.40, "diacritic")),
    "8": (("B", 0.85, "digit"),),
    "B": (("8", 0.80, "digit"),),
    "6": (("G", 0.80, "digit"),),
    "G": (("6", 0.75, "digit"), ("ğ", 0.35, "diacritic")),
    "2": (("Z", 0.55, "digit"),),
    "Z": (("2", 0.55, "digit"),),
    "7": (("T", 0.55, "digit"),),
    "T": (("7", 0.50, "digit"),),
}

# Multi-character sequences that collapse into one glyph (or split from one).
# These are applied as a whole, not per position.
PHRASE_RULES: Tuple[Tuple[str, str, float], ...] = (
    ("ın", "m", 0.65),
    ("ri", "n", 0.50),
    ("rı", "n", 0.70),
    ("rı", "m", 0.60),
    ("rn", "m", 0.70),
    ("nm", "m", 0.40),
    ("vv", "w", 0.55),
    ("w", "vv", 0.45),
    ("cl", "d", 0.55),
    ("l1", "lı", 0.25),
    ("tı", "h", 0.60),
    ("akll", "akıllı", 0.60),
    ("din", "dır", 0.45),
    ("din", "dir", 0.40),
)

MAX_CANDIDATES = 40


@dataclass(frozen=True)
class Candidate:
    """One possible correct spelling of a broken word."""

    word: str
    weight: float
    edits: int
    ops: Tuple[str, ...]

    def describe(self) -> str:
        return ", ".join(self.ops)


@dataclass(frozen=True)
class _Edit:
    word: str
    weight: float
    op: str


def count_digits(text: str) -> int:
    return sum(1 for ch in text if ch in DIGITS)


def has_digit(text: str) -> bool:
    return any(ch in DIGITS for ch in text)


def collapse_repeated_ocr_fragment(word: str) -> str:
    """Remove one extra repeated OCR fragment when it contains a digit.

    ABBYY may duplicate a short glyph group while reconstructing a line.  For
    example, ``Kad1n1n1n`` is ``Kad1n1n`` plus one repeated ``1n`` fragment.
    The returned value is only a candidate; the caller must still validate it
    against the Turkish dictionary.
    """
    max_fragment_len = min(4, len(word) // 3)
    for fragment_len in range(1, max_fragment_len + 1):
        for start in range(0, len(word) - fragment_len * 3 + 1):
            fragment = word[start : start + fragment_len]
            if not has_digit(fragment):
                continue
            pos = start + fragment_len
            repeats = 1
            while word[pos : pos + fragment_len] == fragment:
                repeats += 1
                pos += fragment_len
            if repeats >= 3:
                return word[:start] + fragment * (repeats - 1) + word[pos:]
    return word


def case_class(text: str) -> str:
    """'upper' | 'lower' | 'title' | 'mixed' | 'none' for a whole token."""
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return "none"
    if all(ch.isupper() for ch in letters):
        return "upper"
    if all(ch.islower() for ch in letters):
        return "lower"
    if letters[0].isupper() and all(ch.islower() for ch in letters[1:]):
        return "title"
    return "mixed"


def same_case_class(original: str, candidate: str) -> bool:
    """A fix may not change the capitalisation class of a word.

    'B1R' may become 'BIR' but never 'BiR'; 'Kadm' may become 'Kadın'.
    Mixed-case originals are exempt: 'geIiyor' -> 'geliyor' is the whole point.
    """
    source = case_class(original)
    if source in ("mixed", "none"):
        return True
    target = case_class(candidate)
    if target == "none":
        return True
    return source == target


# Both spellings are valid Turkish words, so a dictionary alone cannot tell
# which one the scan intended.  These pairs come from Turkish OCR guidance
# and are review candidates only; they are never auto-applied.
REAL_WORD_CONFUSION_PAIRS: Dict[str, Tuple[str, ...]] = {
    "sınır": ("sinir",),
    "sinir": ("sınır",),
    "kır": ("kir",),
    "kir": ("kır",),
    "şu": ("su",),
    "su": ("şu",),
    "açı": ("acı",),
    "acı": ("açı",),
}


def _tr_title(text: str) -> str:
    if not text:
        return text
    first = text[0]
    if first == "i":
        first = "İ"
    elif first == "ı":
        first = "I"
    else:
        first = first.upper()
    return first + text[1:]


def _restore_case(source: str, target: str) -> str:
    kind = case_class(source)
    if kind == "upper":
        return target.upper()
    if kind == "title":
        return _tr_title(target)
    return target


def real_word_confusion_candidates(word: str, is_valid: Validator) -> List[str]:
    """Return curated valid-word alternatives that need human/context review."""
    key = word.replace("İ", "i").replace("I", "ı").lower()
    out: List[str] = []
    for target in REAL_WORD_CONFUSION_PAIRS.get(key, ()):
        candidate = _restore_case(word, target)
        if candidate != word and same_case_class(word, candidate) and is_valid(candidate):
            out.append(candidate)
    return out


def split_suffix(word: str) -> Tuple[str, str, str]:
    """'Ankara'da' -> ('Ankara', "'", 'da') so the suffix is preserved."""
    parts = _APOSTROPHE_RE.split(word, maxsplit=1)
    if len(parts) == 2:
        sep = word[len(parts[0])]
        return parts[0], sep, parts[1]
    return word, "", ""


def _char_edits(word: str, families: Optional[Set[str]]) -> List[_Edit]:
    """Every single-character confusion applied at every position."""
    out: List[_Edit] = []
    for i, ch in enumerate(word):
        for repl, weight, family in _CONF.get(ch, ()):
            if families is not None and family not in families:
                continue
            out.append(
                _Edit(
                    word[:i] + repl + word[i + 1 :],
                    weight,
                    f"{ch}→{repl or '∅'}",
                )
            )
    return out


def _phrase_edits(word: str, families: Optional[Set[str]]) -> List[_Edit]:
    out: List[_Edit] = []
    for pattern, repl, weight in PHRASE_RULES:
        family = "tı_h" if pattern == "tı" else ("ri_nm" if "r" in pattern or pattern in ("ın", "nm") else "shape")
        if families is not None and family not in families:
            continue
        start = 0
        while True:
            pos = word.find(pattern, start)
            if pos < 0:
                break
            out.append(
                _Edit(
                    word[:pos] + repl + word[pos + len(pattern) :],
                    weight,
                    f"{pattern}→{repl or '∅'}",
                )
            )
            start = pos + 1
    return out


def _double_char_edits(word: str, families: Optional[Set[str]]) -> List[_Edit]:
    """Two independent single-character confusions at distinct positions."""
    out: List[_Edit] = []
    n = len(word)
    for i in range(n):
        alts_i = [
            (r, w, f) for r, w, f in _CONF.get(word[i], ())
            if families is None or f in families
        ]
        if not alts_i:
            continue
        for j in range(i + 1, n):
            alts_j = [
                (r, w, f) for r, w, f in _CONF.get(word[j], ())
                if families is None or f in families
            ]
            if not alts_j:
                continue
            for ri, wi, _fi in alts_i:
                for rj, wj, _fj in alts_j:
                    out.append(
                        _Edit(
                            word[:i] + ri + word[i + 1 : j] + rj + word[j + 1 :],
                            wi + wj,
                            f"{word[i]}→{ri or '∅'}, {word[j]}→{rj or '∅'}",
                        )
                    )
    return out


def candidates(
    word: str,
    is_valid: Validator,
    limit: int = MAX_CANDIDATES,
    max_edits: int = 2,
    families: Optional[Set[str]] = None,
    max_double_len: int = 12,
) -> List[Candidate]:
    """Ranked list of spellings of *word* that the dictionary accepts.

    ``max_double_len`` caps when the quadratic two-edit search runs.  Body
    scanning keeps the conservative default; the heading pass raises it so a
    long word with two lost diacritics ('Tamamlanacağini') is still repairable.
    """
    if len(word) < 2:
        return []

    stem, sep, suffix = split_suffix(word)
    if len(stem) < 2:
        return []

    collected: Dict[str, Candidate] = {}

    stem_has_digit = has_digit(stem)

    # All-caps tokens with two or more digits are almost always real codes
    # ('F16', 'B12', 'MP3'); generating guesses for them only creates noise.
    if case_class(stem) == "upper" and count_digits(stem) >= 2:
        return []

    def _keep(edit: _Edit, edits: int) -> None:
        if edit.word == stem:
            return
        # When the token already contains digits, only digit -> letter repairs
        # are meaningful. Otherwise "B12" happily becomes "812".
        if stem_has_digit and edit.op[0] not in DIGITS:
            return
        if not same_case_class(stem, edit.word):
            return
        full = edit.word + sep + suffix
        if not is_valid(full):
            return
        previous = collected.get(edit.word)
        if previous is not None and previous.weight >= edit.weight:
            return
        collected[edit.word] = Candidate(
            word=full, weight=round(edit.weight, 2), edits=edits, ops=(edit.op,)
        )

    # One edit is always preferred over two: if a single glyph explains the
    # word, a two-glyph explanation is usually over-fitting.
    for edit in _char_edits(stem, families) + _phrase_edits(stem, families):
        _keep(edit, 1)

    if not collected and max_edits >= 2 and len(stem) <= max_double_len:
        for edit in _double_char_edits(stem, families):
            _keep(edit, 2)

    ranked = sorted(
        collected.values(),
        key=lambda c: (c.edits, -c.weight, len(c.word), c.word),
    )
    return ranked[:limit]


def local_fix(
    word: str,
    is_valid: Validator,
    max_edits: int = 2,
    min_weight: float = 0.4,
    frequency: Optional[Callable[[str], int]] = None,
) -> Optional[Candidate]:
    """Returns a fix only when the evidence is unambiguous.

    A correction is applied without asking the model only if *exactly one*
    minimal-edit candidate is a real word. Anything ambiguous goes to the LLM.
    """
    if len(word) < 3:
        return None

    # Normalize one repeated OCR fragment before applying the ordinary
    # one-/two-edit search. This lets body text use the same protection as
    # headings without opening a broad arbitrary-distance correction path.
    collapsed = collapse_repeated_ocr_fragment(word)
    if collapsed != word:
        collapsed_fix = local_fix(
            collapsed,
            is_valid,
            max_edits=max_edits,
            min_weight=min_weight,
            frequency=frequency,
        )
        if collapsed_fix is not None:
            return Candidate(
                word=collapsed_fix.word,
                weight=collapsed_fix.weight,
                edits=collapsed_fix.edits + 1,
                ops=("tekrar→∅",) + collapsed_fix.ops,
            )

    # A token that *starts* with a digit ('1ki', '3kiz') is a sentence-start
    # capitalisation question as much as a letter question: let the model see it.
    if has_digit(word[:1]):
        return None
    if count_digits(word) > 2:
        return None
    # All-caps tokens with two or more digits are usually real codes
    # ('F16', 'B12', 'MP3'): ask the model instead of guessing.
    if case_class(word) == "upper" and count_digits(word) >= 2:
        return None
    # In ALL-CAPS Turkish, 'I' and 'İ' are both written as separate glyphs and
    # the Hunspell dictionary folds case, so 'B1R' looks equally like 'BIR' and
    # 'BİR'. That ambiguity is exactly what the model's context window solves.
    if case_class(word) == "upper" and has_digit(word):
        return None

    found = candidates(word, is_valid, max_edits=max_edits)
    if not found:
        return None
    best_edits = found[0].edits
    minimal = [c for c in found if c.edits == best_edits]
    if len(minimal) != 1:
        if frequency is None or not minimal:
            return None
        ranked = sorted(
            minimal,
            key=lambda c: (frequency(c.word), c.weight, -len(c.word)),
            reverse=True,
        )
        top = frequency(ranked[0].word)
        second = frequency(ranked[1].word) if len(ranked) > 1 else 0
        # Book-internal evidence resolves otherwise ambiguous OCR only when
        # the winner is both repeated and clearly more common.
        if top < 3 or top < max(2, second * 4):
            return None
        minimal = [ranked[0]]
    # A very weak glyph match (e.g. silently deleting 'ğ') is not enough to
    # rewrite the book without supervision.
    if minimal[0].weight < min_weight:
        return None
    return minimal[0]


def local_split_fix(
    word: str,
    is_valid: Validator,
    frequency: Optional[Callable[[str], int]] = None,
) -> Optional[Candidate]:
    """Splits a concatenated OCR token ('kapıyıaçtı' -> 'kapıyı açtı') locally.

    Requires both halves to be valid Turkish words and either a unique split
    or clear frequency dominance so legitimate words are never split.
    """
    if len(word) < 6 or not word.isalpha() or is_valid(word):
        return None
    if case_class(word) == "upper":
        # Avoid splitting unknown all-caps acronyms.
        return None

    scored: List[Tuple[Tuple[int, int, int], str]] = []
    n = len(word)
    for i in range(2, n - 1):
        left, right = word[:i], word[i:]
        f_l = frequency(left) if frequency is not None else 0
        f_r = frequency(right) if frequency is not None else 0
        if len(left) == 2 and f_l <= 0:
            continue
        if len(right) == 2 and f_r <= 0:
            continue
        if not (is_valid(left) and is_valid(right)):
            continue
        camel = 1 if (left[-1].islower() and right[0].isupper()) else 0
        if not camel and min(f_l, f_r) <= 0 and min(len(left), len(right)) < 4:
            continue
        score = (camel, min(f_l, f_r), f_l + f_r)
        scored.append((score, f"{left} {right}"))

    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    if len(scored) > 1:
        top_s = scored[0][0]
        sec_s = scored[1][0]
        if top_s[0] == sec_s[0] and top_s[1] < max(1, sec_s[1] * 3):
            return None
    return Candidate(word=scored[0][1], weight=0.85, edits=1, ops=("split",))


def explain(word: str, cand: Candidate) -> str:
    """Human-readable one-liner for the job report / log."""
    return f"{word} → {cand.word} ({cand.describe()})"
