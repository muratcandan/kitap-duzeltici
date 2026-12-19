"""Conservative, dictionary-only repair for joined OCR words."""
from __future__ import annotations

import re
from collections import Counter
from typing import Callable, Optional

from lxml import etree

from core.epub_io import EpubBook, parse_xhtml, write_xhtml
from core.tr_frequency import word_frequency

WORD_RE = re.compile(r"[A-Za-zÇĞİÖŞÜçğıöşüÂÎÛâîû]+")
PAIR_RE = re.compile(
    r"([A-Za-zÇĞİÖŞÜçğıöşüÂÎÛâîû]{2,})\s+([A-Za-zÇĞİÖŞÜçğıöşüÂÎÛâîû]{2,})"
)
BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "td", "th"}

_COMMON_2_LETTER = frozenset({
    "ve", "de", "da", "bu", "şu", "ki", "mi", "mı", "mu", "mü",
    "ne", "en", "az", "el", "ev", "iş", "su", "ay", "at", "et",
    "iç", "ön", "öz", "ek", "ad", "an", "ya", "ak", "al", "ol",
    "on", "il", "ip", "iz", "ok", "ot", "oy", "uç", "un", "üs",
    "ah", "oh", "eh", "of", "ay", "ey", "ha", "he", "hi", "ho",
})

# Common compounds that OCR frequently separates even though both fragments
# are valid words on their own. Keep this list deliberately small: phrases
# such as "her şey" and "bir an" must remain separated.
_COMMON_COMPOUND_PAIRS = {
    ("bu", "gün"),
    ("bu", "günkü"),
    ("bu", "günün"),
    ("bu", "güne"),
    ("bu", "günde"),
    ("bu", "günden"),
    ("bu", "günlerde"),
    ("bir", "çok"),
    ("bir", "kaç"),
    ("hiç", "bir"),
    ("her", "hangi"),
}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def repair_joined_words(
    book: EpubBook,
    is_valid: Callable[[str], bool],
    local_fix: Optional[Callable[[str], Optional[str]]] = None,
    boundary_fix: Optional[Callable[[str], Optional[str]]] = None,
    apply_local_splits: bool = False,
    progress_cb: Optional[Callable[[int, int], None]] = None,
) -> int:
    """Split a non-word only when exactly one plausible dictionary split exists.

    Inline markup is intentionally skipped: changing text across element
    boundaries is better handled by the normal proposal/replacement path.
    """
    if boundary_fix is None:
        boundary_fix = local_fix

    files = []
    frequencies: Counter[str] = Counter()
    total_units = 0
    for href in book.spine_hrefs():
        path = book.resolve_href(href)
        if not path.exists():
            continue
        tree = parse_xhtml(path)
        files.append((path, tree))
        total_units += sum(
            1
            for el in tree.getroot().iter()
            if _local(el.tag) in BLOCK_TAGS and len(el) == 0 and el.text
        )

    total_units = max(1, total_units * 2)
    completed_units = 0
    last_reported_percent = -1

    def notify_progress() -> None:
        nonlocal last_reported_percent
        if progress_cb is None:
            return
        percent = completed_units * 100 // total_units
        if percent != last_reported_percent or completed_units >= total_units:
            last_reported_percent = percent
            progress_cb(completed_units, total_units)

    if progress_cb:
        progress_cb(0, total_units)

    # Frequency collection is the first half of this pass. It is deliberately
    # reported separately because it can be the longest step on large EPUBs.
    for _path, tree in files:
        for el in tree.getroot().iter():
            if _local(el.tag) in BLOCK_TAGS and len(el) == 0 and el.text:
                for word in WORD_RE.findall(el.text):
                    frequencies[word.lower()] += 1
                completed_units += 1
                notify_progress()

    total = 0
    boundary_cache: dict[str, Optional[str]] = {}
    for path, tree in files:
        changed = False
        for el in tree.getroot().iter():
            if _local(el.tag) not in BLOCK_TAGS or len(el) != 0 or not el.text:
                continue

            def replace(match: re.Match[str]) -> str:
                nonlocal total, changed
                word = match.group(0)
                # Leave ordinary word-level OCR fixes for the proposal scan.
                # Otherwise a token such as ``kıtabı`` could be split into
                # temporary dictionary fragments and written during phase 1.
                if local_fix is not None and not is_valid(word):
                    fixed = local_fix(word)
                    if fixed:
                        if apply_local_splits and " " in fixed:
                            total += 1
                            changed = True
                            return fixed
                        return word
                if (
                    len(word) < 6
                    or len(word) > 24
                    or is_valid(word)
                ):
                    return word
                options = []
                for cut in range(2, len(word) - 1):
                    left, right = word[:cut], word[cut:]
                    if len(left) >= 3 and len(right) >= 3 and is_valid(left) and is_valid(right):
                        score = frequencies[left.lower()] + frequencies[right.lower()]
                        options.append((score, left + " " + right))
                if not options:
                    return word
                options.sort(reverse=True)
                # A tie means the dictionary cannot decide safely.
                if len(options) > 1 and options[0][0] == options[1][0]:
                    return word
                total += 1
                changed = True
                return options[0][1]

            new_text = WORD_RE.sub(replace, el.text)
            # Reverse OCR damage: two fragments where only the concatenation
            # is a dictionary word. Ordinary phrases such as "bir şey" are
            # preserved because both parts are valid words.

            def merge(match: re.Match[str]) -> str:
                nonlocal total, changed
                left, right = match.group(1), match.group(2)
                combined = left + right
                if len(combined) > 24:
                    return match.group(0)

                # Fast exit: if both halves are already valid words, only merge
                # explicitly whitelisted common compounds ("bu gün" -> "bugün").
                # Checking this BEFORE boundary_fix avoids running quadratic OCR
                # edit generation on ~85,000 valid adjacent word pairs per book.
                # Rare 2-letter fragments (e.g. "Yu" in "Yu kan" -> "Yukarı")
                # still fall through to boundary_fix.
                if is_valid(left) and is_valid(right):
                    pair_key = (left.casefold(), right.casefold())
                    if pair_key in _COMMON_COMPOUND_PAIRS and is_valid(combined):
                        total += 1
                        changed = True
                        return combined
                    left_common = len(left) >= 3 or left.casefold() in _COMMON_2_LETTER
                    right_common = len(right) >= 3 or right.casefold() in _COMMON_2_LETTER
                    if left_common and right_common:
                        return match.group(0)

                if not is_valid(combined) and boundary_fix is not None:
                    if combined not in boundary_cache:
                        boundary_cache[combined] = boundary_fix(combined)
                    fixed = boundary_cache[combined]
                    if fixed and fixed != combined and " " not in fixed:
                        total += 1
                        changed = True
                        return fixed
                return match.group(0)

            # Check every possible adjacent pair, including overlapping
            # candidates. A normal regex substitution would consume
            # ``bugün Yu`` and never revisit the overlapping ``Yu kan`` pair.
            merged_text = new_text
            cursor = 0
            while cursor < len(merged_text):
                match = PAIR_RE.match(merged_text, cursor)
                if match is None:
                    cursor += 1
                    continue
                replacement = merge(match)
                original = match.group(0)
                if replacement != original:
                    merged_text = (
                        merged_text[: match.start()]
                        + replacement
                        + merged_text[match.end() :]
                    )
                    cursor = match.start()
                else:
                    # Move past the first word, not the whole pair, so an
                    # overlapping pair such as ``bugün Yu kan`` is checked.
                    cursor = match.end(1) + 1
            new_text = merged_text
            if new_text != el.text:
                el.text = new_text
            completed_units += 1
            notify_progress()
        if changed:
            write_xhtml(path, tree)
    completed_units = total_units
    notify_progress()
    return total
