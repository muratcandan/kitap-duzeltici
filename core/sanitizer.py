from __future__ import annotations

import re
from typing import Dict, List, Tuple
from lxml import etree

from core.epub_io import EpubBook, parse_xhtml, write_xhtml

TR_LOWER = "abcçdefgğhıijklmnoöprsştuüvyzwqx"
HYPHEN_LINE_RE = re.compile(rf"([{TR_LOWER}])-\s*\n\s*([{TR_LOWER}])")
HYPHEN_END_RE = re.compile(rf"([{TR_LOWER}])-\s*$")
LOWER_START_RE = re.compile(
    rf"^\s*([{TR_LOWER}]+[\.,;:!\?\"'’”\)]*)(.*)$", re.DOTALL
)
STRAY_PAGE_NUM_RE = re.compile(r"^\s*[-–—]?\s*\d{1,4}\s*[-–—]?\s*$")
# OCR often turns a page number into "ı", "l" or "ll" (1/11).
ROMAN_PAGE_NUM_RE = re.compile(r"^\s*[-–—]?\s*[ıIl1]{1,4}\s*[-–—]?\s*$")


def _local_name(tag: str) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].lower()


def _merge_adjacent_identical_spans(root: etree._Element) -> int:
    merged_count = 0
    for parent in root.iter():
        if not isinstance(parent.tag, str):
            continue
        children = list(parent)
        i = 0
        while i < len(children) - 1:
            curr = children[i]
            nxt = children[i + 1]
            if (
                _local_name(curr.tag) == "span"
                and _local_name(nxt.tag) == "span"
                and dict(curr.attrib) == dict(nxt.attrib)
                and len(curr) == 0
                and len(nxt) == 0
                and (curr.tail is None or curr.tail == "")
            ):
                curr.text = (curr.text or "") + (nxt.text or "")
                curr.tail = nxt.tail
                parent.remove(nxt)
                children.pop(i + 1)
                merged_count += 1
                continue
            i += 1
    return merged_count


def _fix_inline_hyphens(root: etree._Element) -> int:
    fixes = 0
    for el in root.iter():
        if el.text:
            cleaned = el.text.replace("\u00ad", "")
            new_text, n = HYPHEN_LINE_RE.subn(r"\1\2", cleaned)
            if new_text != el.text:
                el.text = new_text
                fixes += n
        if el.tail:
            cleaned_tail = el.tail.replace("\u00ad", "")
            new_tail, n = HYPHEN_LINE_RE.subn(r"\1\2", cleaned_tail)
            if new_tail != el.tail:
                el.tail = new_tail
                fixes += n
    return fixes


def _get_block_text(el: etree._Element) -> str:
    return "".join(el.itertext())


def _fix_cross_paragraph_hyphens(root: etree._Element) -> int:
    fixes = 0
    body = None
    for el in root.iter():
        if _local_name(el.tag) == "body":
            body = el
            break
    if body is None:
        return 0

    paragraphs = [el for el in body.iter() if _local_name(el.tag) == "p"]
    i = 0
    while i < len(paragraphs) - 1:
        p1 = paragraphs[i]
        p2 = paragraphs[i + 1]
        t1 = _get_block_text(p1)
        t2 = _get_block_text(p2)

        if t1 and t2 and HYPHEN_END_RE.search(t1):
            m = LOWER_START_RE.match(t2)
            if m:
                first_word_part = m.group(1)
                rest = m.group(2)
                # Append first_word_part to the last text node of p1
                last_node = None
                for node in p1.iter():
                    if node.text and node.text.strip():
                        last_node = ("text", node)
                    if node.tail and node.tail.strip():
                        last_node = ("tail", node)
                if last_node is not None:
                    kind, node = last_node
                    val = node.text if kind == "text" else node.tail
                    new_val = HYPHEN_END_RE.sub(r"\1", val) + first_word_part
                    if kind == "text":
                        node.text = new_val
                    else:
                        node.tail = new_val

                    # Remove first_word_part from p2's first text node
                    removed = False
                    for node2 in p2.iter():
                        if node2.text and node2.text.strip():
                            node2.text = node2.text.lstrip()[len(first_word_part):].lstrip()
                            removed = True
                            break
                    if removed:
                        fixes += 1
                        if not _get_block_text(p2).strip() and len(p2) == 0:
                            parent2 = p2.getparent()
                            if parent2 is not None:
                                parent2.remove(p2)
                                paragraphs.pop(i + 1)
                                continue
        i += 1
    return fixes


def _strip_stray_page_numbers(root: etree._Element) -> int:
    removed = 0
    body = None
    for el in root.iter():
        if _local_name(el.tag) == "body":
            body = el
            break
    if body is None:
        return 0

    candidates = [
        el
        for el in body.iter()
        if _local_name(el.tag) in ("p", "div", "h2", "h3", "h4", "h5", "h6")
    ]
    for el in candidates:
        if len(el) > 0:
            continue
        txt = (el.text or "").strip()
        if not txt:
            continue
        tag = _local_name(el.tag)
        is_page = bool(STRAY_PAGE_NUM_RE.match(txt))
        if not is_page and tag in ("h3", "h4", "h5", "h6"):
            is_page = bool(ROMAN_PAGE_NUM_RE.match(txt))
        if is_page:
            parent = el.getparent()
            if parent is not None:
                parent.remove(el)
                removed += 1
    return removed


def sanitize_book(
    book: EpubBook,
    fix_hyphenation: bool = True,
    strip_page_numbers: bool = True,
) -> Dict[str, int]:
    stats = {"spans_merged": 0, "hyphens_fixed": 0, "page_numbers_removed": 0}

    for href in book.spine_hrefs():
        path = book.resolve_href(href)
        if not path.exists():
            continue
        tree = parse_xhtml(path)
        root = tree.getroot()

        stats["spans_merged"] += _merge_adjacent_identical_spans(root)
        if fix_hyphenation:
            stats["hyphens_fixed"] += _fix_inline_hyphens(root)
            stats["hyphens_fixed"] += _fix_cross_paragraph_hyphens(root)
        if strip_page_numbers:
            stats["page_numbers_removed"] += _strip_stray_page_numbers(root)

        write_xhtml(path, tree)

    return stats
