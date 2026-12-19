"""Chapter-aware grouping and diff text for the approval dialog.

Proposals know which *file* and which *leaf block* a word came from.  The
reader, however, thinks in chapters.  This module maps a proposal back to the
chapter heading that precedes it, so the approval step can be reviewed one
chapter at a time instead of as one giant book-wide list.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from core.chapter_engine import ChapterCandidate, _content_children, _find_body, detect_chapters
from core.epub_io import EpubBook, parse_xhtml
from core.models import FixProposal
from core.spell_detector import iter_text_blocks

_CTX_MARK_RE = re.compile(r"\[([^\[\]]+)\]")


@dataclass
class ChapterGroup:
    """All proposals that sit under one heading (or one document)."""

    key: str
    title: str
    file_href: str
    start_top: int
    is_chapter: bool = True
    proposals: List[FixProposal] = field(default_factory=list)

    @property
    def change_count(self) -> int:
        return sum(1 for p in self.proposals if p.status != "rejected")

    @property
    def selected_count(self) -> int:
        return sum(1 for p in self.proposals if p.status != "rejected")


def _block_top_map(book: EpubBook, href: str) -> Dict[int, int]:
    """Maps ``iter_text_blocks`` indices to top-level content-child indices."""
    path = book.resolve_href(href)
    if not path.exists():
        return {}
    try:
        tree = parse_xhtml(path)
    except Exception:  # noqa: BLE001
        return {}
    body = _find_body(tree.getroot())
    if body is None:
        return {}
    top_children, _container = _content_children(body)
    top_of_element: Dict[int, int] = {}
    for top_index, child in enumerate(top_children):
        for node in child.iter():
            top_of_element[id(node)] = top_index
    mapping: Dict[int, int] = {}
    for index, element, _text in iter_text_blocks(tree.getroot()):
        mapping[index] = top_of_element.get(id(element), 0)
    return mapping


def _file_candidates(
    candidates: Sequence[ChapterCandidate], href: str
) -> List[ChapterCandidate]:
    items = [
        c
        for c in candidates
        if c.file_href == href and c.title_index >= 0
    ]
    items.sort(key=lambda c: c.top_index)
    return items


def group_proposals_by_chapter(
    book: EpubBook,
    proposals: Sequence[FixProposal],
    candidates: Optional[Sequence[ChapterCandidate]] = None,
) -> List[ChapterGroup]:
    """Groups proposals by the chapter heading they belong to.

    The returned list follows the reading order.  Proposals before the first
    detected heading (front matter) become a synthetic "Başlangıç" group so
    nothing is ever hidden from the reviewer.
    """
    if not proposals:
        return []
    if candidates is None:
        candidates = detect_chapters(book)

    spine_order = {href: i for i, href in enumerate(book.spine_hrefs())}
    file_hrefs = list(
        dict.fromkeys(
            [p.file_href for p in proposals]
            + [c.file_href for c in candidates if c.file_href in {p.file_href for p in proposals}]
        )
    )
    file_hrefs.sort(key=lambda href: (spine_order.get(href, 10_000), href))

    groups: Dict[Tuple[str, int], ChapterGroup] = {}
    order: List[Tuple[str, int]] = []

    for href in file_hrefs:
        file_props = [p for p in proposals if p.file_href == href]
        if not file_props:
            continue
        file_candidates = _file_candidates(candidates, href)
        block_top = _block_top_map(book, href)

        for proposal in file_props:
            top = block_top.get(proposal.block_index, 0)
            chosen: Optional[ChapterCandidate] = None
            for cand in file_candidates:
                if cand.top_index <= top:
                    chosen = cand
                else:
                    break
            if chosen is None:
                key = (href, 0)
                title = "Başlangıç"
                is_chapter = True
            else:
                key = (href, chosen.top_index)
                title = chosen.title or Path(href).stem
                is_chapter = chosen.is_chapter
            group = groups.get(key)
            if group is None:
                group = ChapterGroup(
                    key=f"{href}::{key[1]}",
                    title=title,
                    file_href=href,
                    start_top=key[1],
                    is_chapter=is_chapter,
                )
                groups[key] = group
                order.append(key)
            group.proposals.append(proposal)

    return [groups[key] for key in order]


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def render_proposal_diff(proposal: FixProposal, dark: bool = False) -> str:
    """Small before/after context panel with the changed word highlighted."""
    context = proposal.context_snippet or proposal.original_word
    before = _escape(context)
    before = _CTX_MARK_RE.sub(
        r'<span class="bad">\1</span>', before
    )
    # The corpus snippet uses [word].  In the "after" line, swap the marked
    # word for the replacement so the reviewer sees exactly what changes.
    after = _CTX_MARK_RE.sub(
        lambda match: f'<span class="good">{_escape(proposal.fixed_word)}</span>',
        _escape(context),
    )

    if dark:
        bg, fg, border, bad_bg, good_bg = (
            "#1A1D24",
            "#F1F5F9",
            "#2E3545",
            "rgba(239, 68, 68, 0.28)",
            "rgba(34, 197, 94, 0.24)",
        )
    else:
        bg, fg, border, bad_bg, good_bg = (
            "#FFFFFF",
            "#0F172A",
            "#E2E8F0",
            "#FEE2E2",
            "#DCFCE7",
        )
    return (
        "<html><head><meta charset='utf-8'><style>"
        f"body{{font-family:-apple-system,'Segoe UI',sans-serif;font-size:13px;"
        f"line-height:1.45;background:{bg};color:{fg};margin:0;padding:4px 6px;}}"
        f".row{{margin:0 0 2px 0;}} .label{{color:#64748B;font-size:10.5px;font-weight:700;"
        "text-transform:uppercase;letter-spacing:.05em;}}"
        f".bad{{background:{bad_bg};border-radius:4px;padding:1px 4px;}}"
        f".good{{background:{good_bg};border-radius:4px;padding:1px 4px;font-weight:600;}}"
        f"hr{{border:0;border-top:1px solid {border};margin:5px 0;}}"
        "</style></head><body>"
        f'<div class="row"><span class="label">Önce</span><br>{before}</div>'
        "<hr>"
        f'<div class="row"><span class="label">Sonra</span><br>{after}</div>'
        "</body></html>"
    )
