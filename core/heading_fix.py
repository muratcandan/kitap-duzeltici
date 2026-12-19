"""Heading-focused OCR correction (local, LLM-free).

The general correction pass is tuned for body text: it keeps sentences intact,
respects case classes and only rewrites words that look damaged.  Headings are
short, often ALL-CAPS, frequently proper nouns and almost never repeated enough
to win the book-wide frequency whitelist, so ABBYY noise survives there even
after a perfect body-text pass.

This module therefore takes the *detected heading candidates* and repairs the
visible heading text with the cheap local (dictionary + OCR confusion) rules
only:

* mixed-case OCR damage ("GiRiŞ" -> "Giriş") is normalised to title case,
* unambiguous local fixes are applied ("Ister" -> "İster", "Arars1n" -> "Ararsın",
  "KAD1N" -> "KADIN"),
* ambiguous or unsafe cases are left untouched for the LLM pass.

Nothing here runs on body paragraphs, so ordinary prose keeps its flow.

The fix runs *before* :func:`core.chapter_engine.format_headings`, so the
converted ``h1``/``h2`` elements and the derived chapter titles both carry the
repaired text, and the Kindle TOC stays in sync with what the reader sees.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from core.chapter_engine import (
    _chapter_number,
    _content_children,
    _elem_text,
    _find_body,
    _is_page_number,
    _title_case_words,
)
from core.chapter_engine import _nice_title
from core.epub_io import EpubBook, parse_xhtml, write_xhtml
from core.models import ChapterCandidate
from core.ocr_confusions import candidates as confusion_candidates
from core.ocr_confusions import same_case_class
from core.spell_detector import TurkishSpellDetector

MIN_HEADING_FIX_LEN = 2
MIN_HEADING_FIX_WEIGHT = 0.4


def _collapse_repeated_ocr_fragment(word: str) -> str:
    """Remove one extra repeated OCR fragment from a heading token.

    ABBYY can repeat a short glyph group while a line is being reconstructed:
    ``Kad1n1n1n`` is the common example of ``Kadının`` with an extra ``1n``.
    Only fragments containing a digit are considered, and only one copy is
    removed.  The normal dictionary-backed correction still has to accept the
    result, so ordinary repeated words are not changed here.
    """
    max_fragment_len = min(4, len(word) // 3)
    for fragment_len in range(1, max_fragment_len + 1):
        for start in range(0, len(word) - fragment_len * 3 + 1):
            fragment = word[start : start + fragment_len]
            if not any(ch.isdigit() for ch in fragment):
                continue
            pos = start + fragment_len
            repeats = 1
            while word[pos : pos + fragment_len] == fragment:
                repeats += 1
                pos += fragment_len
            if repeats >= 3:
                # Keep all but one copy: Kad1n1n1n -> Kad1n1n.
                return word[:start] + fragment * (repeats - 1) + word[pos:]
    return word


@dataclass
class HeadingFix:
    """One heading that was rewritten (before -> after)."""

    file_href: str
    before: str
    after: str
    changes: List[str] = field(default_factory=list)


@dataclass
class HeadingFixReport:
    headings_scanned: int = 0
    headings_fixed: int = 0
    words_fixed: int = 0
    fixes: List[HeadingFix] = field(default_factory=list)
    touched: List[ChapterCandidate] = field(default_factory=list)

    def to_dict(self) -> Dict[str, object]:
        return {
            "headings_scanned": self.headings_scanned,
            "headings_fixed": self.headings_fixed,
            "words_fixed": self.words_fixed,
            "fixes": [
                {
                    "file": fix.file_href,
                    "before": fix.before,
                    "after": fix.after,
                    "changes": list(fix.changes),
                }
                for fix in self.fixes
            ],
        }


def _local_fix_heading(
    word: str, is_valid, max_edits: int = 2, min_weight: float = MIN_HEADING_FIX_WEIGHT
) -> Optional[str]:
    """Local-only fix for a heading token; the heading-specific relaxation.

    The body pass refuses ALL-CAPS + digit tokens ('B1R') because they are often
    real codes ('F16', 'MP3').  Inside a heading, a single digit next to letters
    is almost always OCR noise ('KAD1N' -> 'KADIN'), so the relaxed heading rule
    is safe here.
    """
    if len(word) < MIN_HEADING_FIX_LEN:
        return None
    if word.strip(".,:;!?\"'").isdigit():
        return None
    if _is_page_number(word) or _chapter_number(word) is not None:
        return None
    if not is_valid(word):
        found = confusion_candidates(
            word, is_valid, limit=6, max_edits=max_edits, max_double_len=24
        )
        if not found:
            return None
        best_edits = found[0].edits
        minimal = [c for c in found if c.edits == best_edits]
        if len(minimal) != 1:
            return None
        candidate = minimal[0]
        if candidate.weight < min_weight:
            return None
        if not same_case_class(word, candidate.word):
            return None
        return candidate.word
    return None


def _looks_mixed(word: str) -> bool:
    """True when a heading token mixes cases (OCR damage like 'GiRiŞ').

    The shared ``MIXED_CASE_OCR_RE`` requires a lowercase first letter, which
    misses damage where the *second* glyph carries the capital ('GiRiŞ').
    Here any mix of lower/upper letters *inside* one token counts, as long as
    the token is not simply ALL-CAPS or ordinary Title Case ('David').  The
    latter is a normal heading word, not damage.
    """
    letters = [c for c in word if c.isalpha()]
    if len(letters) < 2:
        return False
    if all(c.isupper() for c in letters) or all(c.islower() for c in letters):
        return False
    if letters[0].isupper() and all(c.islower() for c in letters[1:]):
        return False
    return True


def _fix_heading_word(word: str, detector: Optional[TurkishSpellDetector]) -> Tuple[str, bool]:
    """Returns (fixed_word, changed)."""
    if len(word) < MIN_HEADING_FIX_LEN:
        return word, False
    if _is_page_number(word) or _chapter_number(word) is not None or word.strip(".,:;!?\"'").isdigit():
        return word, False
    if detector is None:
        return word, False

    if _looks_mixed(word):
        fixed = _title_case_words(word)
        if len(fixed) >= MIN_HEADING_FIX_LEN and detector.is_valid_word(fixed) and fixed != word:
            return fixed, True

    collapsed = _collapse_repeated_ocr_fragment(word)
    if collapsed != word:
        local = _local_fix_heading(collapsed, detector.is_valid_word)
        if local is not None and local != word:
            return local, True

    local = _local_fix_heading(word, detector.is_valid_word)
    if local is not None and local != word:
        return local, True
    return word, False


def _heading_words(text: str, detector: Optional[TurkishSpellDetector]) -> Tuple[str, List[str], int]:
    """Applies local heading fixes word by word.

    Returns (new_text, changes, words_fixed).
    """
    words = text.split()
    if not words:
        return text, [], 0
    new_words: List[str] = []
    changes: List[str] = []
    fixed = 0
    for word in words:
        fixed_word, changed = _fix_heading_word(word, detector)
        if changed and fixed_word != word:
            fixed += 1
            changes.append(f"{word} → {fixed_word}")
        new_words.append(fixed_word)
    return " ".join(new_words), changes, fixed


def _set_heading_text(heading, new_text: str) -> None:
    """Writes *new_text* back into a heading element, preserving inline tags."""
    if len(heading) == 0:
        heading.text = new_text
        return
    nodes = []

    def walk(el) -> None:
        if el.text and el.text.strip():
            nodes.append([el, "text", el.text])
        for child in el:
            walk(child)
            if child.tail and child.tail.strip():
                nodes.append([child, "tail", child.tail])

    walk(heading)
    if not nodes:
        heading.text = new_text or None
        return
    values = [v for (_el, _attr, v) in nodes]
    new_values = [new_text if i == 0 else v for i, v in enumerate(values)]
    for (el, attr, _v), value in zip(nodes, new_values):
        if attr == "text":
            el.text = value or None
        else:
            el.tail = value or None


def _process_file(
    book: EpubBook,
    href: str,
    candidates: List[ChapterCandidate],
    detector: Optional[TurkishSpellDetector],
    write: bool,
    fixes: List[HeadingFix],
    touched: List[ChapterCandidate],
    counters: Dict[str, int],
) -> None:
    path = book.resolve_href(href)
    if not path.exists():
        return
    try:
        tree = parse_xhtml(path)
    except Exception:  # noqa: BLE001
        return
    body = _find_body(tree.getroot())
    if body is None:
        return
    top_children, _container = _content_children(body)

    for cand in sorted(candidates, key=lambda c: c.top_index, reverse=True):
        if cand.title_index < 0 or cand.title_index >= len(top_children):
            continue
        end = min(cand.title_end_index, len(top_children) - 1)
        if end < cand.title_index:
            continue
        elements = [top_children[i] for i in range(cand.title_index, end + 1)]
        new_texts: List[str] = []
        changes: List[str] = []
        words_fixed = 0
        for element in elements:
            new_value, element_changes, fixed = _heading_words(_elem_text(element), detector)
            new_texts.append(new_value)
            words_fixed += fixed
            changes.extend(element_changes)
        before = " ".join(t for t in (_elem_text(e) for e in elements) if t.strip())
        new_text = " ".join(t for t in new_texts if t.strip())
        if words_fixed == 0 and new_text == before:
            continue
        fixes.append(HeadingFix(file_href=href, before=before, after=new_text, changes=changes))
        touched.append(cand)
        counters["headings_fixed"] += 1
        counters["words_fixed"] += words_fixed
        if not write or new_text == before:
            continue
        for element, new_value in zip(elements, new_texts):
            _set_heading_text(element, new_value)
        write_xhtml(path, tree)
        book.chapter_blocks_cache.clear()
        cand.title = _nice_title(new_text)


def _group_by_file(
    candidates: List[ChapterCandidate],
) -> Dict[str, List[ChapterCandidate]]:
    by_file: Dict[str, List[ChapterCandidate]] = {}
    for cand in candidates:
        by_file.setdefault(cand.file_href, []).append(cand)
    for href in by_file:
        by_file[href].sort(key=lambda c: c.top_index)
    return by_file


def fix_heading_text(
    book: EpubBook,
    candidates: Optional[List[ChapterCandidate]] = None,
    detector: Optional[TurkishSpellDetector] = None,
    write: bool = True,
) -> HeadingFixReport:
    """Scans detected headings, repairs local OCR damage and writes it back."""
    report = HeadingFixReport()
    by_file = _group_by_file(candidates if candidates is not None else [])
    for href in sorted(by_file, key=lambda h: min((c.top_index for c in by_file[h]), default=0)):
        file_candidates = by_file[href]
        report.headings_scanned += len(file_candidates)
        fixes_here: List[HeadingFix] = []
        touched_here: List[ChapterCandidate] = []
        counters = {"headings_fixed": 0, "words_fixed": 0}
        _process_file(
            book,
            href,
            file_candidates,
            detector,
            write,
            fixes_here,
            touched_here,
            counters,
        )
        report.fixes.extend(fixes_here)
        report.touched.extend(touched_here)
        report.headings_fixed += counters["headings_fixed"]
        report.words_fixed += counters["words_fixed"]
    return report
