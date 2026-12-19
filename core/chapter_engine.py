"""Chapter detection, heading repair and Kindle-friendly EPUB restructure.

ABBYY FineReader (and many OCR tools) do not emit semantic headings.  A real
book often looks like this::

    <p>BÖLÜM</p><h2>ÜÇ</h2><p>Polarite ve Enerji ile Çalışmak</p>
    <p>Dişil Olana Çekimin Kaçınılmazdır</p>
    <p>Uzun gövde paragrafı...</p>

The chapter number is an ``h2``, the chapter title and every section title are
plain ``<p>`` elements, and page numbers are mixed into the same stream.  This
module turns that into a readable structure without touching the actual text:

* detects chapter markers (BÖLÜM / KISIM / CHAPTER …), chapter numbers
  (BİR, İKİ, UÇ, DORT …) and the title that follows them,
* detects section headings (short, title-like, unpunctuated blocks), merges
  headings that OCR split across two paragraphs, and ignores page numbers,
  running headers and dialogue lines,
* converts detected headings to real ``h1``/``h2`` elements and makes them
  bold, so Kindle and other readers show a proper hierarchy,
* splits only real chapters into spine documents, preserving the original
  ``<head>``, ``<body>`` attributes, wrappers and image paths,
* rebuilds ``content.opf``, ``nav.xhtml`` and ``toc.ncx`` with a nested TOC.

Everything is local and costs zero tokens.
"""
from __future__ import annotations

import copy
import posixpath
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import unquote

from lxml import etree

from core.epub_io import OPF_NS, EpubBook, parse_xhtml, write_xhtml
from core.models import ChapterCandidate
from core.toc_builder import (
    ChapterDoc,
    RebuildResult,
    _abs_from_opf,
    _ensure_manifest_item,
    _unique_id,
    _write_nav,
    _write_ncx,
    write_opf,
)

HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BLOCK_TAGS = {
    "p", "div", "section", "article", "blockquote", "li", "td", "th", "pre",
    "h1", "h2", "h3", "h4", "h5", "h6", "figure", "figcaption",
}
MIN_TITLE_LEN = 2
MAX_TITLE_LEN = 160

# Turkish letters are folded before matching so OCR variants such as
# "UÇ" / "UC" / "ÜÇ" and "DORT" / "DÖRT" compare equal.
_TR_FOLD = str.maketrans(
    {
        "ç": "c", "Ç": "C", "ğ": "g", "Ğ": "G", "ı": "i", "İ": "I",
        "ö": "o", "Ö": "O", "ş": "s", "Ş": "S", "ü": "u", "Ü": "U",
        "â": "a", "Â": "A", "î": "i", "Î": "I", "û": "u", "Û": "U",
    }
)

_NUMBER_WORDS = {
    "BIR": 1, "IKI": 2, "UC": 3, "DORT": 4, "BES": 5, "ALTI": 6,
    "YEDI": 7, "SEKIZ": 8, "DOKUZ": 9, "ON": 10,
    "ONBIR": 11, "ONIKI": 12, "ONUC": 13, "ONDORT": 14, "ONBES": 15,
    "ONALTI": 16, "ONYEDI": 17, "ONSEKIZ": 18, "ONDOKUZ": 19,
    "YIRMI": 20, "OTUZ": 30, "KIRK": 40, "ELLI": 50,
    "ALTMIS": 60, "YETMIS": 70, "SEKSEN": 80, "DOKSAN": 90, "YUZ": 100,
}
_ORDINAL_WORDS = {
    "BIRINCI": 1, "IKINCI": 2, "UCUNCU": 3, "DORDUNCU": 4, "BESINCI": 5,
    "ALTINCI": 6, "YEDINCI": 7, "SEKIZINCI": 8, "DOKUZUNCU": 9, "ONUNCU": 10,
}

_FRONT_MATTER = {
    "ONSOZ", "SUNUS", "GIRIS", "SONSOZ", "EPILOG", "PROLOG", "TESHEKKUR",
    "CEVIRMENIN ONSOZU", "YAZARIN NOTU", "ITHAF", "TAKDIM", "BASLANGIC",
    "ON SOZ", "ONSOZ", "SUNUS", "GIRIS", "SONSOZ", "EPILOG", "PROLOG",
}
_TOC_TITLES = {"ICINDEKILER", "ICINDEKILERI", "CONTENTS", "TABLE OF CONTENTS"}

_CONNECTORS = {"VE", "ILE", "VEYA", "ICIN", "OLAN", "BIR", "BU", "DA", "DE", "KI"}

_TITLE_PAGE_RE = re.compile(
    r"(ISBN|COPYRIGHT|TELIF|BASKI|YAYIN|MATBAA|OZGUN ADI|EDITOR|KAPAK|"
    r"GRAFIK|SERTIFIKA|TEL:|WWW\.|©)",
    re.IGNORECASE,
)
_SENTENCE_END_RE = re.compile(r"[.!?…][\"'”’\)\]]*\s*$")
_COMMA_END_RE = re.compile(r"[,;:]\s*$")
_HYPHEN_END_RE = re.compile(r"[-–—]\s*$")
_NUMERIC_PREFIX_RE = re.compile(r"^\s*\d{1,3}(?:[\.\)\-–—]|\s)\s*\S")
_CHAPTER_WORD_RE = re.compile(
    r"^\s*(BOLUM|KISIM|KITAP|CHAPTER|PART|BOOK|SECTION)\b", re.IGNORECASE
)


def _local_name(tag: str) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].lower()


def _fold(text: str) -> str:
    return " ".join(text.translate(_TR_FOLD).upper().split())


def _tr_lower(text: str) -> str:
    return text.replace("I", "ı").replace("İ", "i").lower()


def _tr_upper_first(text: str) -> str:
    if not text:
        return text
    first = text[0]
    if first == "i":
        return "İ" + text[1:]
    if first == "ı":
        return "I" + text[1:]
    return first.upper() + text[1:]


def _title_case_words(text: str) -> str:
    words = []
    for i, word in enumerate(text.split()):
        lowered = _tr_lower(word)
        if i > 0 and lowered in {"ve", "ile", "için", "bir", "de", "da", "ki", "veya"}:
            words.append(lowered)
        else:
            words.append(_tr_upper_first(lowered))
    return " ".join(words)


def _nice_title(text: str) -> str:
    text = " ".join(text.split())
    if not text:
        return ""
    letters = [c for c in text if c.isalpha()]
    upper_ratio = sum(1 for c in letters if c.isupper()) / max(1, len(letters))
    folded = _fold(text)
    # OCR often leaves front-matter titles in a mixed case such as "GiRiŞ".
    if folded in _FRONT_MATTER or folded in _TOC_TITLES:
        return _title_case_words(text)
    if (upper_ratio >= 0.8 and len(text.split()) <= 14) or (
        _chapter_number(text) is not None and len(text.split()) <= 2
    ):
        return _title_case_words(text)
    return text


def _find_body(root: etree._Element) -> Optional[etree._Element]:
    for el in root.iter():
        if _local_name(el.tag) == "body":
            return el
    return None


def _find_head(root: etree._Element) -> Optional[etree._Element]:
    for el in root.iter():
        if _local_name(el.tag) == "head":
            return el
    return None


def _elem_text(el: etree._Element) -> str:
    return " ".join("".join(el.itertext()).split())


def _qname_like(template: etree._Element, local: str) -> str:
    tag = template.tag if isinstance(template.tag, str) else ""
    if tag.startswith("{"):
        ns = tag[1:].split("}", 1)[0]
        return f"{{{ns}}}{local}"
    return local


def _child_tag(parent: etree._Element, local: str) -> str:
    tag = parent.tag if isinstance(parent.tag, str) else ""
    if tag.startswith("{"):
        return "{" + tag[1:].split("}", 1)[0] + "}" + local
    return local


def _set_tag(el: etree._Element, local: str) -> None:
    el.tag = _qname_like(el, local)


def _append_text(el: etree._Element, text: str) -> None:
    if not text:
        return
    if len(el):
        last = el[-1]
        last.tail = (last.tail or "") + text
    else:
        el.text = (el.text or "") + text


def _add_class(el: etree._Element, cls: str) -> None:
    classes = (el.get("class") or "").split()
    if cls not in classes:
        classes.append(cls)
        el.set("class", " ".join(classes))


def _append_style(el: etree._Element, extra: str) -> None:
    style = (el.get("style") or "").strip()
    if style and not style.endswith(";"):
        style += ";"
    el.set("style", (style + extra).strip())


def _remove_element(el: etree._Element) -> None:
    parent = el.getparent()
    if parent is not None:
        parent.remove(el)


def _content_children(body: etree._Element) -> Tuple[List[etree._Element], Optional[etree._Element]]:
    """Returns the block children of *body*, descending into a single wrapper.

    Some OCR tools wrap the whole book in ``<div class="book">``.  Splitting at
    the wrapper would move the entire book into one chapter, so we look one
    level inside.  The wrapper is returned too, so new files can recreate it
    and keep its class/style.
    """
    children = [c for c in body if isinstance(c.tag, str)]
    if len(children) == 1 and not (body.text or "").strip():
        only = children[0]
        if _local_name(only.tag) in {"div", "section", "article", "main"}:
            inner = [c for c in only if isinstance(c.tag, str)]
            if len(inner) >= 2:
                return inner, only
    return children, None


# ---------------------------------------------------------------------------
# Block analysis
# ---------------------------------------------------------------------------


@dataclass
class _Block:
    index: int
    pos: int
    element: etree._Element
    tag: str
    text: str
    words: int
    chars: int
    heading_tag: bool
    bold: bool
    centered: bool
    font_size: float
    class_hint: bool
    page_like: bool
    number: Optional[int]
    marker: bool
    ends_sentence: bool
    ends_comma: bool
    ends_hyphen: bool
    starts_lower: bool
    starts_upper: bool
    all_caps: bool
    title_case: bool
    numeric_prefix: bool
    quote: bool
    score: float = 0.0
    heading_like: bool = False


def _roman_to_int(text: str) -> Optional[int]:
    values = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
    if not re.fullmatch(r"[IVXLCDM]{1,7}", text):
        return None
    total = 0
    prev = 0
    for ch in reversed(text):
        val = values[ch]
        if val < prev:
            total -= val
        else:
            total += val
            prev = val
    return total if total > 0 else None


def _chapter_number(text: str) -> Optional[int]:
    t = _fold(text).strip(" .,:;-–—()[]")
    if not t:
        return None
    if t in _NUMBER_WORDS:
        return _NUMBER_WORDS[t]
    if t in _ORDINAL_WORDS:
        return _ORDINAL_WORDS[t]
    match = re.match(r"^(BOLUM|KISIM|CHAPTER|PART|BOOK|SECTION)\s+(\d{1,3})$", t)
    if match:
        return int(match.group(2))
    match = re.match(r"^(BOLUM|KISIM|CHAPTER|PART|BOOK|SECTION)\s+(.+)$", t)
    if match:
        rest = match.group(2).strip()
        if rest in _NUMBER_WORDS:
            return _NUMBER_WORDS[rest]
        if rest in _ORDINAL_WORDS:
            return _ORDINAL_WORDS[rest]
        if re.fullmatch(r"\d{1,3}", rest):
            return int(rest)
    if re.fullmatch(r"\d{1,3}", t):
        return int(t)
    if re.fullmatch(r"[IVXLCDM]{1,7}", t):
        return _roman_to_int(t)
    return None


def _is_page_number(text: str) -> bool:
    t = " ".join(text.split())
    if not t:
        return False
    if re.fullmatch(r"[-–—]?\s*\d{1,4}\s*[-–—]?", t):
        return True
    if t in {"ı", "I", "l", "ll", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10"}:
        return True
    if re.fullmatch(r"[ıIl1]{1,4}", t):
        return True
    return False


def _has_chapter_word(text: str) -> bool:
    words = _fold(text).split()
    return any(
        word in {"BOLUM", "KISIM", "KITAP", "CHAPTER", "PART", "BOOK", "SECTION"}
        for word in words[:3]
    )


def _is_front_matter(text: str) -> bool:
    t = _fold(text).strip(" .,:;-–—()[]")
    if t in _FRONT_MATTER:
        return True
    if t.startswith("CEVIRMEN") and len(t.split()) <= 5:
        return True
    return False


def _is_toc_title(text: str) -> bool:
    t = _fold(text).strip(" .,:;-–—()[]")
    return t in _TOC_TITLES or t.startswith("ICINDEKILER")


def _title_page_evidence(text: str) -> bool:
    return bool(_TITLE_PAGE_RE.search(_fold(text)))


def _parse_font_size(value: str) -> float:
    value = (value or "").strip().lower()
    match = re.match(r"([0-9.]+)\s*(px|pt|em|rem|%)?", value)
    if not match:
        return 0.0
    number = float(match.group(1))
    unit = match.group(2) or "px"
    if unit in {"em", "rem"}:
        return number * 16.0
    if unit == "pt":
        return number * 1.333
    if unit == "%":
        return number * 16.0 / 100.0
    return number


def _inline_style_value(el: etree._Element, prop: str) -> str:
    for node in [el] + list(el.iter()):
        style = node.get("style") or ""
        for part in style.split(";"):
            if ":" not in part:
                continue
            key, value = part.split(":", 1)
            if key.strip().lower() == prop:
                return value.strip()
    return ""


def _is_bold(el: etree._Element) -> bool:
    for node in [el] + list(el.iter()):
        if _local_name(node.tag) in {"b", "strong"}:
            return True
        weight = _inline_style_value(node, "font-weight")
        if weight:
            if weight.lower() in {"bold", "bolder"}:
                return True
            try:
                if int(weight) >= 600:
                    return True
            except ValueError:
                pass
        if (node.get("class") or "").lower().find("bold") >= 0:
            return True
    return False


def _is_centered(el: etree._Element) -> bool:
    for node in [el] + list(el.iter()):
        if (node.get("align") or "").lower() == "center":
            return True
        if _inline_style_value(node, "text-align").lower() == "center":
            return True
        hint = ((node.get("class") or "") + " " + (node.get("id") or "")).lower()
        if any(word in hint for word in ("center", "centre", "ortala")):
            return True
    return False


def _font_size(el: etree._Element) -> float:
    sizes = []
    for node in [el] + list(el.iter()):
        value = _inline_style_value(node, "font-size")
        if value:
            size = _parse_font_size(value)
            if size:
                sizes.append(size)
    return max(sizes) if sizes else 0.0


def _class_hint(el: etree._Element) -> bool:
    hint = ((el.get("class") or "") + " " + (el.get("id") or "")).lower()
    return any(
        word in hint
        for word in (
            "title", "heading", "baslik", "başlık", "chapter", "bolum", "bölüm",
            "section", "altbaslik", "alt-baslik", "alt_başlık",
        )
    )


def _make_block(index: int, pos: int, el: etree._Element, text: str) -> _Block:
    tag = _local_name(el.tag)
    words = len(text.split()) if text else 0
    chars = len(text)
    first_alpha = next((c for c in text if c.isalpha()), "")
    starts_upper = bool(first_alpha and first_alpha.isupper())
    starts_lower = bool(first_alpha and first_alpha.islower())
    letters = [c for c in text if c.isalpha()]
    upper_ratio = sum(1 for c in letters if c.isupper()) / max(1, len(letters))
    all_caps = bool(letters) and upper_ratio >= 0.8 and words <= 12
    title_words = re.findall(r"[^\W\d_]+", text, re.UNICODE)
    upper_initials = sum(1 for word in title_words if word and word[0].isupper())
    title_case = bool(title_words) and (
        upper_initials / max(1, len(title_words)) >= 0.6
    ) and (len(title_words) >= 2 or starts_upper)
    quote = text.lstrip().startswith(('"', "“", "‘", "«", "'", "-", "–", "—"))
    return _Block(
        index=index,
        pos=pos,
        element=el,
        tag=tag,
        text=text,
        words=words,
        chars=chars,
        heading_tag=tag in HEADING_TAGS,
        bold=_is_bold(el),
        centered=_is_centered(el),
        font_size=_font_size(el),
        class_hint=_class_hint(el),
        page_like=_is_page_number(text),
        number=_chapter_number(text),
        marker=bool(_CHAPTER_WORD_RE.match(_fold(text))),
        ends_sentence=bool(_SENTENCE_END_RE.search(text)),
        ends_comma=bool(_COMMA_END_RE.search(text)),
        ends_hyphen=bool(_HYPHEN_END_RE.search(text)),
        starts_lower=starts_lower,
        starts_upper=starts_upper,
        all_caps=all_caps,
        title_case=title_case,
        numeric_prefix=bool(_NUMERIC_PREFIX_RE.match(text)),
        quote=quote,
    )


def _score_block(block: _Block, baseline: float, prev: Optional[_Block], nxt: Optional[_Block]) -> float:
    if block.page_like and block.number is None:
        return -10.0
    score = 0.0
    if block.marker:
        score += 4.0
    if block.heading_tag:
        score += 3.0
    if block.bold:
        score += 1.5
    if block.centered:
        score += 1.2
    if block.class_hint:
        score += 1.5
    if baseline and block.font_size >= baseline * 1.15:
        score += 1.0
    if block.words <= 12:
        score += 0.6
    if block.chars <= 90:
        score += 0.4
    if not block.ends_sentence:
        score += 0.8
    if block.all_caps:
        score += 0.8
    if block.title_case and block.words <= 12:
        score += 0.7
    if block.numeric_prefix:
        score += 0.7
    if block.number is not None and block.words <= 4:
        score += 1.0
    if block.starts_lower:
        score -= 1.5
    if block.quote:
        score -= 2.0
    if block.ends_comma:
        score -= 1.2
    if block.ends_hyphen:
        score -= 1.2
    if block.words > 18:
        score -= 2.5
    if block.words == 1 and not (
        block.all_caps or block.number is not None or block.heading_tag or block.bold
    ):
        score -= 0.8
    if prev is not None and prev.ends_hyphen:
        score -= 1.5
    if nxt is not None and nxt.heading_like and block.words <= 4 and not block.ends_sentence:
        score += 0.6
    return score


def _analyze_blocks(body: etree._Element) -> Tuple[List[_Block], Optional[etree._Element]]:
    children, container = _content_children(body)
    blocks: List[_Block] = []
    for index, el in enumerate(children):
        text = _elem_text(el)
        if not text:
            continue
        blocks.append(_make_block(index, len(blocks), el, text))

    sizes = [b.font_size for b in blocks if b.words >= 5 and b.font_size > 0]
    baseline = Counter(round(s, 1) for s in sizes).most_common(1)[0][0] if sizes else 16.0

    # First pass without neighbour context, so the second pass can use
    # "the next block looks like a heading" as a signal for split headings.
    for block in blocks:
        block.score = _score_block(block, baseline, None, None)
        block.heading_like = (
            block.heading_tag and not block.page_like
        ) or block.score >= 2.2

    for i, block in enumerate(blocks):
        prev = blocks[i - 1] if i > 0 else None
        nxt = blocks[i + 1] if i + 1 < len(blocks) else None
        block.score = _score_block(block, baseline, prev, nxt)
        block.heading_like = (
            block.heading_tag and not block.page_like
        ) or block.score >= 2.2
    return blocks, container


# ---------------------------------------------------------------------------
# Chapter / section detection
# ---------------------------------------------------------------------------


def _title_page_bounds(blocks: List[_Block], doc_index: int) -> Tuple[bool, int]:
    """Finds the title-page region so a cover page is not turned into chapters.

    A real title page usually contains ISBN, copyright, publisher and printing
    lines.  When that evidence exists, everything before the first front-matter
    title / chapter marker / h1 chapter is treated as front matter.
    """
    # Only the front-matter region can be a title page.  Body text often
    # mentions "yayın", "baskı" or "telif" too, and must not confuse us.
    first_front = min(
        (
            b.index
            for b in blocks
            if _is_front_matter(b.text) or b.marker
        ),
        default=len(blocks),
    )
    first_long = next(
        (b.index for b in blocks if b.words >= 25 and not b.heading_like),
        len(blocks),
    )
    stop = min(first_front, first_long)

    evidence = [
        b.index
        for b in blocks
        if b.index < stop and _title_page_evidence(b.text)
    ]
    if len(evidence) < 3:
        return False, 0

    has_body = any(b.words >= 25 for b in blocks)
    last_evidence = max(evidence)
    if not has_body:
        # Short document: protect only the leading title-page block.  If a
        # heading follows the evidence, the book continues after it.
        after = next(
            (
                b.index
                for b in blocks
                if b.index > last_evidence
                and (
                    _is_front_matter(b.text)
                    or b.marker
                    or (b.tag == "h1" and b.heading_like)
                )
            ),
            len(blocks),
        )
        return True, after

    candidates = [
        b.index
        for b in blocks
        if b.index > last_evidence
        and (_is_front_matter(b.text) or b.marker)
    ]
    h1_chapters = [
        b.index
        for b in blocks
        if b.index > last_evidence
        and b.tag == "h1"
        and b.heading_like
        and not _is_toc_title(b.text)
    ]
    candidates.extend(h1_chapters)
    if candidates:
        return True, min(candidates)

    long_body = next(
        (b.index for b in blocks if b.words >= 25 and not b.heading_like),
        len(blocks),
    )
    return True, long_body


def _ends_with_connector(text: str) -> bool:
    words = _fold(text).split()
    return bool(words) and words[-1] in _CONNECTORS


def _ends_with_genitive(text: str) -> bool:
    words = _fold(text).split()
    if not words:
        return False
    last = re.sub(r"[^A-Z]", "", words[-1])
    if len(last) < 5:
        return False
    return bool(re.search(r"(LARIN|LERIN|NIN|NUN|IN|UN)$", last))


def _should_merge_title(prev: _Block, nxt: _Block, for_chapter: bool) -> bool:
    if nxt.page_like or nxt.marker or nxt.number is not None or nxt.numeric_prefix:
        return False
    if prev.ends_sentence or prev.ends_comma or prev.ends_hyphen:
        return False
    if prev.words + nxt.words > 18:
        return False
    if not (
        nxt.heading_like
        or (nxt.words <= 3 and nxt.starts_upper and not nxt.ends_sentence)
    ):
        return False
    if _ends_with_connector(prev.text) or _ends_with_genitive(prev.text):
        return True
    if not for_chapter and (prev.words <= 2 or nxt.words <= 2):
        return True
    return False


def _take_title_blocks(
    blocks: List[_Block], start: int, for_chapter: bool
) -> List[_Block]:
    result: List[_Block] = []
    i = start
    while i < len(blocks) and i < start + 4:
        block = blocks[i]
        if block.page_like:
            if result:
                break
            i += 1
            continue
        if block.marker or block.number is not None:
            break
        if not result:
            if not block.heading_like:
                break
            result.append(block)
            i += 1
            continue
        if block.numeric_prefix:
            break
        if not _should_merge_title(result[-1], block, for_chapter):
            break
        result.append(block)
        if len(result) >= 2:
            break
        i += 1
    return result


def _candidate(
    href: str,
    marker_block: Optional[_Block],
    number_block: Optional[_Block],
    title_blocks: List[_Block],
    title: str,
    is_chapter: bool,
    cid: int,
) -> ChapterCandidate:
    if marker_block is not None:
        top = marker_block.index
    elif number_block is not None:
        top = number_block.index
    elif title_blocks:
        top = title_blocks[0].index
    else:
        top = 0

    if title_blocks:
        title_index = title_blocks[0].index
        title_end = title_blocks[-1].index
    elif number_block is not None:
        title_index = number_block.index
        title_end = number_block.index
    else:
        title_index = -1
        title_end = -1

    scores = [b.score for b in title_blocks]
    if marker_block is not None:
        scores.append(marker_block.score)
    if number_block is not None:
        scores.append(number_block.score)

    return ChapterCandidate(
        id=cid,
        file_href=href,
        element_index=top,
        top_index=top,
        title=title,
        tag_name="h1" if is_chapter else (title_blocks[0].tag if title_blocks else "p"),
        level=1 if is_chapter else 2,
        preview_text=title[:80],
        selected=is_chapter,
        word_count=0,
        is_chapter=is_chapter,
        marker_index=marker_block.index if marker_block is not None else -1,
        number_index=number_block.index if number_block is not None else -1,
        title_index=title_index,
        title_end_index=title_end,
        score=max(scores) if scores else 0.0,
    )


def _detect_document(
    href: str,
    blocks: List[_Block],
    doc_index: int,
    title_counts: Counter,
    cid: int,
) -> Tuple[List[ChapterCandidate], int]:
    out: List[ChapterCandidate] = []
    title_page, skip_before = _title_page_bounds(blocks, doc_index)
    used: Set[int] = set()

    def skipped(block: _Block) -> bool:
        return title_page and block.index < skip_before

    # 1) Explicit chapter markers: BÖLÜM / KISIM / CHAPTER ...
    for marker in [b for b in blocks if b.marker and not skipped(b)]:
        if marker.pos in used:
            continue
        number_block: Optional[_Block] = None
        for block in blocks[marker.pos + 1:marker.pos + 4]:
            if block.number is not None:
                number_block = block
                break
        if number_block is None and marker.number is not None:
            number_block = marker
        title_start = (
            number_block.pos + 1 if number_block is not None else marker.pos + 1
        )
        title_blocks = _take_title_blocks(blocks, title_start, for_chapter=True)
        # A marker at the very end of a spine document often continues in the
        # next file (ABBYY sometimes splits BÖLÜM / number / title across
        # documents).  Emitting a bare "Bölüm" would create a duplicate TOC
        # entry, so leave it to the document that actually holds the title.
        if not title_blocks and number_block is None:
            continue
        title = _nice_title(" ".join(b.text for b in title_blocks))
        if not title:
            title = (
                f"Bölüm {number_block.number}"
                if number_block is not None and number_block.number
                else "Bölüm"
            )
        out.append(_candidate(href, marker, number_block, title_blocks, title, True, cid))
        cid += 1
        used.add(marker.pos)
        if number_block is not None:
            used.add(number_block.pos)
        used.update(b.pos for b in title_blocks)

    # 2) Front matter, h1 chapters and standalone chapter numbers.
    for block in blocks:
        if block.pos in used or skipped(block) or block.page_like or block.marker:
            continue
        if _is_toc_title(block.text):
            used.add(block.pos)
            continue
        if _is_front_matter(block.text):
            out.append(
                _candidate(href, None, None, [block], _nice_title(block.text), True, cid)
            )
            cid += 1
            used.add(block.pos)
            continue
        if block.tag == "h1" and block.heading_like:
            if block.number is not None:
                title_blocks = _take_title_blocks(blocks, block.pos + 1, for_chapter=True)
                title = _nice_title(" ".join(b.text for b in title_blocks))
                if not title:
                    title = f"Bölüm {block.number}"
                out.append(
                    _candidate(href, None, block, title_blocks, title, True, cid)
                )
                cid += 1
                used.add(block.pos)
                used.update(b.pos for b in title_blocks)
            else:
                title_blocks = _take_title_blocks(blocks, block.pos, for_chapter=True)
                title = _nice_title(" ".join(b.text for b in title_blocks))
                out.append(
                    _candidate(href, None, None, title_blocks, title, True, cid)
                )
                cid += 1
                used.update(b.pos for b in title_blocks)
            continue
        if (
            block.tag in {"h1", "h2"}
            and block.heading_like
            and _has_chapter_word(block.text)
        ):
            title_blocks = _take_title_blocks(blocks, block.pos, for_chapter=True)
            title = _nice_title(" ".join(b.text for b in title_blocks))
            out.append(_candidate(href, None, None, title_blocks, title, True, cid))
            cid += 1
            used.update(b.pos for b in title_blocks)
            continue
        if (
            block.number is not None
            and block.tag in {"h2", "h3"}
            and block.heading_like
            and (block.tag == "h2" or not block.page_like)
        ):
            title_blocks = _take_title_blocks(blocks, block.pos + 1, for_chapter=True)
            if title_blocks:
                title = _nice_title(" ".join(b.text for b in title_blocks))
                out.append(
                    _candidate(href, None, block, title_blocks, title, True, cid)
                )
                cid += 1
                used.add(block.pos)
                used.update(b.pos for b in title_blocks)
                continue

    # 3) Section headings: bold them, do not split them by default.
    for block in blocks:
        if (
            block.pos in used
            or skipped(block)
            or block.page_like
            or block.marker
        ):
            continue
        if _is_toc_title(block.text) or _is_front_matter(block.text):
            continue
        if not block.heading_like:
            continue
        if title_counts.get(_fold(block.text), 0) > 3:
            continue
        merged = _take_title_blocks(blocks, block.pos, for_chapter=False)
        if not merged:
            continue
        title = _nice_title(" ".join(b.text for b in merged))
        if not title:
            continue
        out.append(_candidate(href, None, None, merged, title, False, cid))
        cid += 1
        used.update(b.pos for b in merged)

    return out, cid


def detect_chapters(book: EpubBook) -> List[ChapterCandidate]:
    """Detects chapters and section headings. Cheap, local, zero tokens.

    Chapters are ``selected=True`` by default.  Sections are returned too (so
    the preview dialog can show them and the formatter can make them bold),
    but ``selected=False`` keeps them inside their chapter file.
    """
    docs: List[Tuple[str, List[_Block]]] = []
    for doc_index, href in enumerate(book.spine_hrefs()):
        path = book.resolve_href(href)
        if not path.exists():
            continue
        cached_blocks = book.chapter_blocks_cache.get(href)
        if cached_blocks is not None:
            docs.append((href, cached_blocks))  # type: ignore[arg-type]
            continue
        try:
            tree = parse_xhtml(path)
        except Exception:  # noqa: BLE001
            continue
        body = _find_body(tree.getroot())
        if body is None:
            continue
        blocks, _container = _analyze_blocks(body)
        if blocks:
            book.chapter_blocks_cache[href] = blocks
            docs.append((href, blocks))

    title_counts: Counter = Counter()
    for _href, blocks in docs:
        for block in blocks:
            if block.heading_like:
                title_counts[_fold(block.text)] += 1

    candidates: List[ChapterCandidate] = []
    cid = 1
    for doc_index, (href, blocks) in enumerate(docs):
        doc_candidates, cid = _detect_document(href, blocks, doc_index, title_counts, cid)
        candidates.extend(doc_candidates)

    # Fallback for books without markers/h1: promote the first strong heading
    # in each document so Kindle still gets chapter breaks.
    if not any(c.is_chapter for c in candidates):
        seen_docs: Set[str] = set()
        for cand in candidates:
            if cand.file_href in seen_docs:
                continue
            if cand.score >= 2.5:
                cand.is_chapter = True
                cand.level = 1
                cand.selected = True
                seen_docs.add(cand.file_href)

    order = {href: i for i, href in enumerate(book.spine_hrefs())}
    candidates.sort(key=lambda c: (order.get(c.file_href, 9999), c.top_index))
    for index, cand in enumerate(candidates, start=1):
        cand.id = index
    return candidates


def remap_selection(
    selected: Sequence[ChapterCandidate],
    fresh: Sequence[ChapterCandidate],
    all_old: Optional[Sequence[ChapterCandidate]] = None,
) -> List[ChapterCandidate]:
    """Carries a user's selection over to a re-detected candidate list.

    ``format_headings`` merges split headings and converts ``<p>`` titles to
    ``h1``/``h2``, which changes block indices.  The chapters themselves stay
    the same, so matching by element position first, then file + folded title,
    then relative order keeps the user's choice intact even when OCR fixes
    change a title between the preview and the run.  Pass *all_old* (the full
    preview candidate list) for the most reliable order-based fallback.
    """
    by_key: Dict[Tuple[str, str], ChapterCandidate] = {}
    by_pos: Dict[Tuple[str, int], ChapterCandidate] = {}
    by_file: Dict[str, List[ChapterCandidate]] = defaultdict(list)
    for cand in fresh:
        by_key.setdefault((cand.file_href, _fold(cand.title)), cand)
        by_pos.setdefault((cand.file_href, cand.top_index), cand)
        by_file[cand.file_href].append(cand)
    for items in by_file.values():
        items.sort(key=lambda c: c.top_index)

    # Ordinal of each original candidate among all candidates of its kind in
    # the same file.  This survives title changes *and* sanitizer removals,
    # because it compares relative order rather than absolute block indices.
    ordinal: Dict[int, int] = {}
    if all_old is not None:
        groups: Dict[Tuple[str, bool], List[ChapterCandidate]] = defaultdict(list)
        for cand in all_old:
            groups[(cand.file_href, cand.is_chapter)].append(cand)
        for items in groups.values():
            items.sort(key=lambda c: c.top_index)
            for index, cand in enumerate(items):
                ordinal[cand.id] = index

    chosen: Set[int] = set()
    result: List[ChapterCandidate] = []
    for old in selected:
        # Element positions survive text fixes; titles may not.  Try the
        # exact position first, then the folded title, then file order.
        match = by_pos.get((old.file_href, old.top_index))
        if match is None:
            match = by_key.get((old.file_href, _fold(old.title)))
        if match is None and old.id in ordinal:
            same_kind = [
                c
                for c in by_file.get(old.file_href, [])
                if c.is_chapter == old.is_chapter
            ]
            index = ordinal[old.id]
            if index < len(same_kind):
                match = same_kind[index]
        if match is None:
            same_file = by_file.get(old.file_href, [])
            same_kind = [c for c in same_file if c.is_chapter == old.is_chapter]
            index = sum(
                1
                for c in selected
                if c.file_href == old.file_href
                and c.is_chapter == old.is_chapter
                and c.top_index < old.top_index
            )
            if index < len(same_kind):
                match = same_kind[index]
        if match is not None and match.id not in chosen:
            chosen.add(match.id)
            result.append(match)

    order = {c.id: i for i, c in enumerate(fresh)}
    result.sort(key=lambda c: order.get(c.id, 9999))
    return result


# ---------------------------------------------------------------------------
# Word counts for the preview dialog
# ---------------------------------------------------------------------------


def chapter_word_counts(
    book: EpubBook,
    candidates: List[ChapterCandidate],
    progress_cb: Optional[Callable[[int, int], None]] = None,
) -> Dict[int, int]:
    """Estimates words per chapter and per section.

    A chapter runs until the next chapter (sections included).  A section runs
    until the next section or chapter.  This makes the preview dialog useful
    for both levels.
    """
    counts: Dict[int, int] = {c.id: 0 for c in candidates}
    by_file: Dict[str, Dict[int, ChapterCandidate]] = defaultdict(dict)
    for cand in candidates:
        by_file[cand.file_href][cand.top_index] = cand

    active_chapter: Optional[int] = None
    active_section: Optional[int] = None
    total_children = 0
    for href in book.spine_hrefs():
        path = book.resolve_href(href)
        if not path.exists():
            continue
        try:
            tree = parse_xhtml(path)
        except Exception:  # noqa: BLE001
            continue
        body = _find_body(tree.getroot())
        if body is not None:
            total_children += len(_content_children(body)[0])
    total_children = max(1, total_children)
    completed_children = 0
    if progress_cb:
        progress_cb(0, total_children)

    for href in book.spine_hrefs():
        path = book.resolve_href(href)
        if not path.exists():
            continue
        try:
            tree = parse_xhtml(path)
        except Exception:  # noqa: BLE001
            continue
        body = _find_body(tree.getroot())
        if body is None:
            continue
        children, _container = _content_children(body)
        starts = by_file.get(href, {})
        for index, child in enumerate(children):
            cand = starts.get(index)
            if cand is not None:
                if cand.is_chapter:
                    active_chapter = cand.id
                    active_section = None
                else:
                    active_section = cand.id
            words = len(" ".join(child.itertext()).split())
            if active_chapter is not None:
                counts[active_chapter] = counts.get(active_chapter, 0) + words
            if active_section is not None:
                counts[active_section] = counts.get(active_section, 0) + words
            completed_children += 1
            if progress_cb:
                progress_cb(completed_children, total_children)
    if progress_cb:
        progress_cb(total_children, total_children)
    return counts


# ---------------------------------------------------------------------------
# Heading formatting
# ---------------------------------------------------------------------------


def _merge_blocks_to_heading(
    blocks: Sequence[etree._Element], target: str, cand: ChapterCandidate
) -> etree._Element:
    first = blocks[0]
    parent = first.getparent()
    if parent is None:
        return first
    new_el = etree.Element(_qname_like(first, target), nsmap=first.nsmap)
    for key, value in first.attrib.items():
        new_el.set(key, value)
    new_el.tail = blocks[-1].tail
    for index, block in enumerate(blocks):
        if index > 0:
            _append_text(new_el, " ")
        if block.text:
            _append_text(new_el, block.text)
        for child in list(block):
            new_el.append(child)
    parent.replace(first, new_el)
    for block in blocks[1:]:
        _remove_element(block)
    return new_el


def format_headings(
    book: EpubBook, candidates: Optional[List[ChapterCandidate]] = None
) -> Dict[str, int]:
    """Converts detected headings to real, bold ``h1``/``h2`` elements.

    Plain ``<p>`` headings are the norm in OCR output.  Converting them has
    two benefits: readers render them bold and the Kindle navigation/TOC can
    point at a real heading.  Inline tags inside the heading are preserved.
    """
    stats = {
        "chapters": 0,
        "sections": 0,
        "merged": 0,
        "page_numbers_removed": 0,
    }
    if candidates is None:
        candidates = detect_chapters(book)

    by_file: Dict[str, List[ChapterCandidate]] = defaultdict(list)
    for cand in candidates:
        if cand.title_index >= 0:
            by_file[cand.file_href].append(cand)

    for href, file_candidates in by_file.items():
        path = book.resolve_href(href)
        if not path.exists():
            continue
        try:
            tree = parse_xhtml(path)
        except Exception:  # noqa: BLE001
            continue
        body = _find_body(tree.getroot())
        if body is None:
            continue
        top_children, _container = _content_children(body)
        modified = False

        # Process bottom-up so removing/merging a later heading does not shift
        # the indices of an earlier one.
        for cand in sorted(file_candidates, key=lambda c: c.top_index, reverse=True):
            if cand.title_index >= len(top_children):
                continue
            end = min(cand.title_end_index, len(top_children) - 1)
            title_elements = [
                top_children[i] for i in range(cand.title_index, end + 1)
            ]

            clean: List[etree._Element] = []
            for element in title_elements:
                if _is_page_number(_elem_text(element)):
                    _remove_element(element)
                    stats["page_numbers_removed"] += 1
                    modified = True
                else:
                    clean.append(element)
            if not clean:
                continue

            if 0 <= cand.marker_index < len(top_children):
                marker = top_children[cand.marker_index]
                _add_class(marker, "chapter-label")
                _append_style(
                    marker,
                    "text-align:center; font-size:0.85em; letter-spacing:0.08em; "
                    "margin-bottom:0.2em;",
                )
                modified = True

            if 0 <= cand.number_index < len(top_children):
                number = top_children[cand.number_index]
                _add_class(number, "chapter-number")
                _append_style(number, "text-align:center; font-weight:bold;")
                modified = True

            target = "h1" if cand.is_chapter else "h2"
            if len(clean) == 1:
                heading = clean[0]
                _set_tag(heading, target)
                _add_class(
                    heading, "chapter-title" if cand.is_chapter else "section-title"
                )
                _append_style(heading, "font-weight:bold;")
                if not heading.get("id"):
                    heading.set(
                        "id", f"{'chapter' if cand.is_chapter else 'section'}-{cand.id}"
                    )
                modified = True
            else:
                heading = _merge_blocks_to_heading(clean, target, cand)
                _add_class(
                    heading, "chapter-title" if cand.is_chapter else "section-title"
                )
                _append_style(heading, "font-weight:bold;")
                if not heading.get("id"):
                    heading.set(
                        "id", f"{'chapter' if cand.is_chapter else 'section'}-{cand.id}"
                    )
                stats["merged"] += len(clean) - 1
                modified = True

            stats["chapters" if cand.is_chapter else "sections"] += 1

        # Remove stray page numbers that were emitted as headings.  The
        # sanitizer does this too, but heading formatting must stay safe when
        # page-number stripping is turned off.
        for element in list(body.iter()):
            tag = _local_name(element.tag)
            if tag not in {"h2", "h3", "h4", "h5", "h6"}:
                continue
            text = _elem_text(element)
            if tag == "h2":
                page_like = bool(re.fullmatch(r"[-–—]?\s*\d{1,4}\s*[-–—]?", text))
            else:
                page_like = _is_page_number(text)
            if page_like:
                _remove_element(element)
                stats["page_numbers_removed"] += 1
                modified = True

        if modified:
            write_xhtml(path, tree)
            # Heading tags/indices may have changed; force the next chapter
            # detection to read the updated XHTML.
            book.chapter_blocks_cache.clear()
    return stats


# ---------------------------------------------------------------------------
# EPUB restructure
# ---------------------------------------------------------------------------


def _opf_rel_href(book: EpubBook, abs_file: str) -> str:
    rel = abs_file
    if book.opf_dir_rel and book.opf_dir_rel != ".":
        prefix = book.opf_dir_rel.rstrip("/") + "/"
        if rel.startswith(prefix):
            rel = rel[len(prefix):]
    return rel


def _new_chapter_tree(
    source_root: etree._Element,
    source_body: etree._Element,
    container: Optional[etree._Element],
    title: str,
    children: Sequence[etree._Element],
) -> etree._ElementTree:
    """Creates a chapter document without losing the original presentation.

    The full ``<head>`` (meta, styles, fonts), the ``<html>`` attributes and
    the ``<body>`` attributes are copied.  If the book was wrapped in a single
    ``<div>``, the wrapper is recreated as well.
    """
    new_root = etree.Element(source_root.tag, nsmap=source_root.nsmap)
    for key, value in source_root.attrib.items():
        new_root.set(key, value)

    source_head = _find_head(source_root)
    new_head = etree.SubElement(new_root, _qname_like(source_body, "head"))
    if source_head is not None:
        for child in source_head:
            new_head.append(copy.deepcopy(child))

    title_el = next(
        (child for child in new_head if _local_name(child.tag) == "title"), None
    )
    if title_el is None:
        title_el = etree.SubElement(new_head, _qname_like(new_head, "title"))
    title_el.text = title

    new_body = etree.SubElement(new_root, _qname_like(source_body, "body"))
    for key, value in source_body.attrib.items():
        new_body.set(key, value)

    target_parent = new_body
    if container is not None:
        if container.nsmap:
            wrapper = etree.SubElement(new_body, container.tag, nsmap=container.nsmap)
        else:
            wrapper = etree.SubElement(new_body, container.tag)
        for key, value in container.attrib.items():
            wrapper.set(key, value)
        target_parent = wrapper

    for child in children:
        target_parent.append(copy.deepcopy(child))
    return new_root.getroottree()


def _remap_internal_links(
    book: EpubBook,
    file_map: Dict[str, str],
    anchor_map: Dict[Tuple[str, str], str],
) -> int:
    """Rewrites ``old.xhtml#anchor`` links after a file has been split.

    Without this, footnotes, cross-references and the original TOC keep
    pointing at a file that no longer exists.
    """
    changed = 0
    for path in book.work_dir.rglob("*"):
        if path.suffix.lower() not in {".xhtml", ".html", ".htm"}:
            continue
        try:
            rel = path.relative_to(book.opf_dir_abs).as_posix()
        except ValueError:
            continue
        try:
            tree = parse_xhtml(path)
        except Exception:  # noqa: BLE001
            continue
        base_dir = posixpath.dirname(rel)
        modified = False
        for element in tree.getroot().iter():
            value = element.get("href")
            if not value or value.startswith(
                ("http:", "https:", "mailto:", "tel:", "data:", "#")
            ):
                continue
            target, sep, anchor = value.partition("#")
            if not target:
                continue
            target_abs = posixpath.normpath(
                posixpath.join(base_dir, unquote(target))
            )
            new_target: Optional[str] = None
            if anchor and (target_abs, anchor) in anchor_map:
                new_target = anchor_map[(target_abs, anchor)]
            elif target_abs in file_map:
                new_target = file_map[target_abs]
            if new_target is None:
                continue
            new_rel = (
                posixpath.relpath(new_target, base_dir) if base_dir else new_target
            )
            new_value = new_rel + (("#" + anchor) if sep and anchor else "")
            if new_value != value:
                element.set("href", new_value)
                modified = True
                changed += 1
        if modified:
            write_xhtml(path, tree)
    return changed


def rebuild_chapters(
    book: EpubBook,
    selected: List[ChapterCandidate],
    chapter_subdir: str = "",
) -> RebuildResult:
    """Splits spine documents at selected headings and rebuilds TOC + OPF."""
    result = RebuildResult()
    if not selected:
        return result

    by_file: Dict[str, List[int]] = defaultdict(list)
    cand_for_top: Dict[Tuple[str, int], ChapterCandidate] = {}
    for cand in selected:
        if cand.top_index < 0:
            continue
        if cand.top_index not in by_file[cand.file_href]:
            by_file[cand.file_href].append(cand.top_index)
        cand_for_top[(cand.file_href, cand.top_index)] = cand

    opf_tree = etree.parse(str(book.opf_abs_path))
    opf_root = opf_tree.getroot()
    manifest_el = opf_root.find(f"{{{OPF_NS}}}manifest")
    if manifest_el is None:
        manifest_el = opf_root.find("manifest")
    spine_el = opf_root.find(f"{{{OPF_NS}}}spine")
    if spine_el is None:
        spine_el = opf_root.find("spine")
    if manifest_el is None or spine_el is None:
        raise ValueError("OPF yapısı beklenmedik: manifest/spine bulunamadı.")

    manifest_by_href: Dict[str, etree._Element] = {}
    existing_ids = set()
    for item in manifest_el:
        if not isinstance(item.tag, str):
            continue
        existing_ids.add(item.get("id", ""))
        href = item.get("href", "")
        if href:
            manifest_by_href[href] = item

    spine_itemrefs = {el.get("idref"): el for el in spine_el if isinstance(el.tag, str)}

    toc: List[ChapterDoc] = []
    file_map: Dict[str, str] = {}
    anchor_map: Dict[Tuple[str, str], str] = {}

    for href, tops in by_file.items():
        path = book.resolve_href(href)
        if not path.exists():
            continue
        tree = parse_xhtml(path)
        root = tree.getroot()
        body = _find_body(root)
        if body is None:
            continue

        top_children, container = _content_children(body)
        boundaries = sorted({t for t in tops if 0 <= t < len(top_children)})
        if not boundaries:
            continue

        doc_dir_rel = posixpath.dirname(href)
        stem = posixpath.splitext(posixpath.basename(href))[0]
        item = manifest_by_href.get(href)
        old_id = item.get("id") if item is not None else stem
        old_props = (item.get("properties") or "") if item is not None else ""

        # Already one chapter per file? Don't rename or rewrite anything, just
        # register it in the TOC. This keeps ABBYY output untouched when it is
        # already well structured.
        if len(boundaries) == 1 and boundaries[0] == 0:
            cand = cand_for_top.get((href, 0))
            toc.append(
                ChapterDoc(
                    href=href,
                    title=cand.title if cand else (_document_title(book, href) or stem),
                    level=cand.level if cand else 1,
                )
            )
            file_map[href] = href
            continue

        # Build chunks.  Content before the first heading (title page, ISBN,
        # epigraph) becomes its own front-matter document.  Merging it into
        # chapter 1 would visibly damage the title page, so we protect it.
        chunks: List[Tuple[int, int, Optional[ChapterCandidate], bool]] = []
        if boundaries[0] > 0:
            chunks.append((0, boundaries[0], None, True))
        for i, start in enumerate(boundaries):
            end = boundaries[i + 1] if i + 1 < len(boundaries) else len(top_children)
            chunks.append((start, end, cand_for_top.get((href, start)), False))

        new_refs: List[str] = []
        chapter_no = 0
        for start, end, cand, is_front in chunks:
            piece = top_children[start:end]
            if not piece:
                continue
            if is_front:
                title = _document_title(book, href) or "Başlangıç"
                level = 1
                new_name = f"{stem}_front.xhtml"
                new_suffix = "front"
            else:
                chapter_no += 1
                title = cand.title if cand else f"{stem} {chapter_no}"
                level = cand.level if cand else 1
                new_name = f"{stem}_ch{chapter_no:02d}.xhtml"
                new_suffix = f"ch{chapter_no:02d}"

            if chapter_subdir:
                new_opf_href = posixpath.join(
                    doc_dir_rel, chapter_subdir, new_name
                ) if doc_dir_rel else posixpath.join(chapter_subdir, new_name)
            else:
                new_opf_href = (
                    posixpath.join(doc_dir_rel, new_name) if doc_dir_rel else new_name
                )
            new_abs_rel = _abs_from_opf(book, new_opf_href)
            new_abs = book.work_dir / new_abs_rel

            new_tree = _new_chapter_tree(root, body, container, title, piece)
            write_xhtml(new_abs, new_tree)

            for element in new_tree.getroot().iter():
                element_id = element.get("id")
                if element_id:
                    anchor_map[(href, element_id)] = new_opf_href
            file_map.setdefault(href, new_opf_href)

            new_id = _unique_id(existing_ids, f"{old_id}_{new_suffix}")
            mi = etree.SubElement(manifest_el, _child_tag(manifest_el, "item"))
            mi.set("id", new_id)
            mi.set("href", new_opf_href)
            mi.set("media-type", "application/xhtml+xml")
            if old_props:
                mi.set("properties", old_props)
            new_refs.append(new_id)

            if not is_front:
                toc.append(ChapterDoc(href=new_opf_href, title=title, level=level))
            result.created_files.append(new_abs_rel)

        old_ref = spine_itemrefs.get(old_id or "")
        if old_ref is not None:
            insert_pos = list(spine_el).index(old_ref)
            old_linear = old_ref.get("linear")
            spine_el.remove(old_ref)
        else:
            insert_pos = len(spine_el)
            old_linear = None

        for offset, ref_id in enumerate(new_refs):
            ref = etree.Element(_child_tag(spine_el, "itemref"))
            ref.set("idref", ref_id)
            if old_linear is not None:
                ref.set("linear", old_linear)
            spine_el.insert(insert_pos + offset, ref)

        if item is not None:
            manifest_el.remove(item)
            manifest_by_href.pop(href, None)
        try:
            path.unlink()
        except OSError:
            pass
        result.removed_files.append(href)

    if file_map:
        _remap_internal_links(book, file_map, anchor_map)

    # --- TOC targets (nav + ncx) ---
    # Build the TOC in final spine order so Kindle's reading-time estimate lines
    # up with what the reader actually sees.
    title_by_href: Dict[str, Tuple[str, int]] = {
        c.href: (c.title, c.level) for c in toc
    }
    ordered_toc: List[ChapterDoc] = []
    for ref in spine_el:
        if not isinstance(ref.tag, str):
            continue
        idref = ref.get("idref", "")
        item = next(
            (
                i
                for i in manifest_el
                if isinstance(i.tag, str) and i.get("id") == idref
            ),
            None,
        )
        if item is None:
            continue
        href = item.get("href", "")
        if href in title_by_href:
            title, level = title_by_href[href]
            ordered_toc.append(ChapterDoc(href=href, title=title, level=level))
            continue
        guessed = _document_title(book, href)
        if guessed:
            ordered_toc.append(ChapterDoc(href=href, title=guessed, level=1))
    toc = ordered_toc

    if book.nav_id and book.nav_id in book.manifest:
        nav_href = book.manifest[book.nav_id].href
    else:
        nav_href = "nav.xhtml"

    if book.ncx_id and book.ncx_id in book.manifest:
        ncx_href = book.manifest[book.ncx_id].href
    else:
        ncx_href = "toc.ncx"

    _write_nav(book, nav_href, toc)
    _write_ncx(book, ncx_href, toc, book.identifier, book.title)

    _ensure_manifest_item(
        manifest_el,
        existing_ids,
        book.nav_id or "nav",
        nav_href,
        "application/xhtml+xml",
        properties="nav",
    )
    ncx_item_id = _ensure_manifest_item(
        manifest_el,
        existing_ids,
        book.ncx_id or "ncx",
        ncx_href,
        "application/x-dtbncx+xml",
    )
    spine_el.set("toc", ncx_item_id)

    write_opf(book, opf_tree)
    result.chapters = toc
    result.spine_entries = len([el for el in spine_el if isinstance(el.tag, str)])
    return result


GENERIC_TITLES = {"", "untitled", "belge", "document", "html", "kitap", "bölüm", "chapter"}


def _document_title(book: EpubBook, opf_relative_href: str) -> str:
    """Falls back to the XHTML <title>, so untouched files still get a TOC entry."""
    path = book.work_dir / _abs_from_opf(book, opf_relative_href)
    if not path.exists():
        return ""
    try:
        tree = parse_xhtml(path)
    except Exception:  # noqa: BLE001
        return ""
    for el in tree.getroot().iter():
        if _local_name(el.tag) == "title" and el.text:
            title = " ".join(el.text.split())
            if title.strip().lower() in GENERIC_TITLES:
                return ""
            return title[:80]
    return ""
