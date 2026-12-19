"""Yan yana fark görünümü: orijinal ve düzeltilmiş metin, değişen kelimeler vurgulu."""
from __future__ import annotations

import difflib
import re
from typing import List, Tuple

from core.epub_io import EpubBook, parse_xhtml
from core.spell_detector import iter_text_blocks

WORD_RE = re.compile(r"\S+")


def paragraphs(book: EpubBook) -> List[str]:
    out: List[str] = []
    for href in book.spine_hrefs():
        path = book.resolve_href(href)
        if not path.exists():
            continue
        tree = parse_xhtml(path)
        for _idx, _el, text in iter_text_blocks(tree.getroot()):
            t = " ".join(text.split())
            if t:
                out.append(t)
    return out


def _highlight_words(original_words: List[str], corrected_words: List[str]) -> Tuple[str, str]:
    """Returns (original_html, corrected_html) with differing words highlighted."""
    sm = difflib.SequenceMatcher(a=original_words, b=corrected_words, autojunk=False)
    left: List[str] = []
    right: List[str] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            left.extend(_escape(w) for w in original_words[i1:i2])
            right.extend(_escape(w) for w in corrected_words[j1:j2])
        elif tag == "replace":
            left.append('<span class="chg">' + " ".join(_escape(w) for w in original_words[i1:i2]) + "</span>")
            right.append('<span class="chg">' + " ".join(_escape(w) for w in corrected_words[j1:j2]) + "</span>")
        elif tag == "delete":
            left.append('<span class="del">' + " ".join(_escape(w) for w in original_words[i1:i2]) + "</span>")
        elif tag == "insert":
            right.append('<span class="ins">' + " ".join(_escape(w) for w in corrected_words[j1:j2]) + "</span>")
    return " ".join(left), " ".join(right)


def _escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build_diff_html(
    original: EpubBook, corrected: EpubBook, dark: bool = False
) -> Tuple[str, str, int]:
    """Builds two HTML documents (left=original, right=corrected) with highlights.

    Returns (left_html, right_html, changed_paragraph_count).
    """
    left_paras = paragraphs(original)
    right_paras = paragraphs(corrected)

    # Align by count; if lengths differ, pad with empty strings.
    n = max(len(left_paras), len(right_paras))
    left_out: List[str] = []
    right_out: List[str] = []
    changed = 0
    for i in range(n):
        o = left_paras[i] if i < len(left_paras) else ""
        c = right_paras[i] if i < len(right_paras) else ""
        if o == c:
            left_out.append(f"<p>{_escape(o)}</p>")
            right_out.append(f"<p>{_escape(c)}</p>")
        else:
            changed += 1
            lo, ro = _highlight_words(o.split(), c.split())
            left_out.append(f'<p class="diff">{lo}</p>')
            right_out.append(f'<p class="diff">{ro}</p>')

    left_html = _wrap("".join(left_out), dark)
    right_html = _wrap("".join(right_out), dark)
    return left_html, right_html, changed


def _wrap(body: str, dark: bool = False) -> str:
    if dark:
        css = (
            "body{font-family:-apple-system,'Segoe UI',Roboto,sans-serif;font-size:14px;"
            "line-height:1.6;padding:12px 16px;margin:0;background:#171b22;color:#e4e9f1;}"
            "p{margin:0 0 10px 0;}"
            ".diff{background:#1d222b;border-left:3px solid #3d4757;padding-left:8px;}"
            ".chg{background:#5a4a1f;color:#ffe9a8;border-radius:3px;padding:0 2px;}"
            ".del{background:#4a2323;color:#ffd6d6;border-radius:3px;padding:0 2px;"
            "text-decoration:line-through;}"
            ".ins{background:#1f4a2a;color:#d6f5d6;border-radius:3px;padding:0 2px;}"
        )
    else:
        css = (
            "body{font-family:-apple-system,'Segoe UI',Roboto,sans-serif;font-size:14px;"
            "line-height:1.6;padding:12px 16px;margin:0;background:#fafbfd;color:#1c2430;}"
            "p{margin:0 0 10px 0;}"
            ".diff{background:#f7f9fc;border-left:3px solid #c6cfdb;padding-left:8px;}"
            ".chg{background:#ffe9a8;border-radius:3px;padding:0 2px;}"
            ".del{background:#ffd6d6;border-radius:3px;padding:0 2px;text-decoration:line-through;}"
            ".ins{background:#d6f5d6;border-radius:3px;padding:0 2px;}"
        )
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<style>" + css + "</style></head><body>" + body + "</body></html>"
    )
