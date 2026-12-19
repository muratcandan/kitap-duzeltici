"""Turkish typographic polish & OCR broken-paragraph repair (0 tokens).

Inspired by Calibre's Smarten Punctuation and Sigil's heuristic cleaners,
tailored for ABBYY FineReader Turkish EPUB scans:

1. **Typography cleanup** (``polish_typography``):
   * Removes stray spaces before punctuation (``kelime ,`` -> ``kelime,``).
   * Collapses duplicate spaces inside text runs.
   * Normalizes ASCII ellipsis (``...``) to ``…``.
   * Converts balanced straight double quotes (``"..."``) inside a paragraph
     into Turkish typographic curly quotes (``“...”``).
   * Normalizes paragraph-leading OCR dialogue dashes (``-- `` / ``- `` -> ``— ``).

2. **Broken OCR paragraph merging** (``merge_broken_paragraphs``):
   * ABBYY often cuts a single sentence across two ``<p>`` elements at page
     breaks. When ``p1`` ends mid-sentence (no terminal punctuation) and ``p2``
     begins with a lowercase Turkish letter under the same parent with matching
     class attributes, they are safely joined with a single space.
"""
from __future__ import annotations

import re
from typing import Dict

from lxml import etree

from core.epub_io import EpubBook, parse_xhtml, write_xhtml

_TR_LOWER = "abcçdefgğhıijklmnoöprsştuüvyzâîû"
_SPACE_BEFORE_PUNCT_RE = re.compile(r"(?<=\S)[ \t]+([,.;:!?])")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")
_ELLIPSIS_RE = re.compile(r"(?<!\.)\.{3}(?!\.)")
_DIALOGUE_DASH_RE = re.compile(r"^(\s*)(?:--|—-|-)\s+(?=\S)")
_TERMINAL_END_RE = re.compile(r'[.!?:;…"\'”’»)\]\-–—]\s*$')
_LOWER_CONT_RE = re.compile(rf"^\s*[{_TR_LOWER}]")


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _polish_text_run(text: str, is_block_start: bool = False) -> tuple[str, int]:
    changes = 0
    out = text

    if is_block_start:
        new_out, n = _DIALOGUE_DASH_RE.subn(r"\1— ", out, count=1)
        if n:
            out = new_out
            changes += n

    new_out, n = _SPACE_BEFORE_PUNCT_RE.subn(r"\1", out)
    if n:
        out = new_out
        changes += n

    new_out, n = _ELLIPSIS_RE.subn("…", out)
    if n:
        out = new_out
        changes += n

    new_out, n = _MULTI_SPACE_RE.subn(" ", out)
    if n:
        out = new_out
        changes += n

    return out, changes


def _smarten_balanced_quotes(block: etree._Element) -> int:
    """Replace straight double quotes inside *block* only if balanced."""
    full_text = "".join(block.itertext())
    quote_count = full_text.count('"')
    if quote_count < 2 or quote_count % 2 != 0:
        return 0

    opened = False
    replaced = 0

    def _convert(s: str) -> str:
        nonlocal opened, replaced
        if '"' not in s:
            return s
        chars = []
        for ch in s:
            if ch == '"':
                chars.append("”" if opened else "“")
                opened = not opened
                replaced += 1
            else:
                chars.append(ch)
        return "".join(chars)

    def _walk(node: etree._Element, is_root: bool) -> None:
        if node.text:
            node.text = _convert(node.text)
        for child in node:
            _walk(child, is_root=False)
        if not is_root and node.tail:
            node.tail = _convert(node.tail)

    _walk(block, is_root=True)
    return replaced // 2


def polish_typography_root(root: etree._Element) -> int:
    """Applies safe Turkish typographic polish across all prose blocks."""
    body = None
    for el in root.iter():
        if _local_name(el.tag) == "body":
            body = el
            break
    if body is None:
        return 0

    total = 0
    for el in body.iter():
        tag = _local_name(el.tag)
        if tag not in ("p", "li", "blockquote", "dd"):
            continue
        first_seen = False
        for node in el.iter():
            if node.text:
                polished, n = _polish_text_run(node.text, is_block_start=not first_seen)
                first_seen = True
                if n:
                    node.text = polished
                    total += n
            if node is not el and node.tail:
                polished, n = _polish_text_run(node.tail, is_block_start=False)
                if n:
                    node.tail = polished
                    total += n
        total += _smarten_balanced_quotes(el)
    return total


def merge_broken_paragraphs_root(root: etree._Element) -> int:
    """Merges adjacent ``<p>`` elements split mid-sentence by OCR page breaks."""
    body = None
    for el in root.iter():
        if _local_name(el.tag) == "body":
            body = el
            break
    if body is None:
        return 0

    merged = 0
    # Walk every container that holds <p> siblings
    for container in list(body.iter()):
        children = list(container)
        i = 0
        while i < len(children) - 1:
            p1 = children[i]
            p2 = children[i + 1]
            if _local_name(p1.tag) != "p" or _local_name(p2.tag) != "p":
                i += 1
                continue
            # Do not merge paragraphs with different CSS classes or explicit IDs
            if p1.get("class") != p2.get("class") or p2.get("id"):
                i += 1
                continue
            t1 = "".join(p1.itertext()).strip()
            t2 = "".join(p2.itertext()).strip()
            if (
                len(t1) >= 25
                and len(t2) >= 8
                and not _TERMINAL_END_RE.search(t1)
                and _LOWER_CONT_RE.match(t2)
            ):
                # Append p2's leading text and children cleanly onto p1
                lead = (p2.text or "").lstrip()
                if len(p1) == 0:
                    p1.text = (p1.text or "").rstrip() + (" " + lead if lead else "")
                else:
                    last_child = p1[-1]
                    last_child.tail = (last_child.tail or "").rstrip() + (
                        " " + lead if lead else ""
                    )
                for child in list(p2):
                    p1.append(child)
                container.remove(p2)
                children.pop(i + 1)
                merged += 1
                continue
            i += 1
    return merged


def polish_book_typography(
    book: EpubBook,
    *,
    fix_typography: bool = True,
    merge_broken_paragraphs: bool = False,
) -> Dict[str, int]:
    stats = {"typography_fixes": 0, "paragraphs_merged": 0}
    if not (fix_typography or merge_broken_paragraphs):
        return stats
    for href in book.spine_hrefs():
        path = book.resolve_href(href)
        if not path.exists():
            continue
        tree = parse_xhtml(path)
        root = tree.getroot()
        t_fixes = polish_typography_root(root) if fix_typography else 0
        p_merges = merge_broken_paragraphs_root(root) if merge_broken_paragraphs else 0
        if t_fixes or p_merges:
            write_xhtml(path, tree)
            stats["typography_fixes"] += t_fixes
            stats["paragraphs_merged"] += p_merges
    return stats
