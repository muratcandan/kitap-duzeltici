"""Dipnot / endnote ve iç bağlantı onarımı.

OCR kaynaklı EPUB'larda en sık görülen bozulmalar:

* ``href="#fn1"`` hedefi varken kimlik ``id="footnote-1"`` olmuş,
* not bağlantısı dosya taşındıktan sonra eski dosyayı göstermeye devam ediyor,
* hedef paragrafın kimliği tamamen kaybolmuş, metin ise ``1. ...`` diye duruyor.

Bu modül önce yalnızca aynı numarayı/etiketi taşıyan benzersiz bir hedef arar.
Birden fazla aday varsa tahmin etmez; uyarı bırakır.  Onarılan her bağlantı
için not hedefine bir geri dönüş (↩) bağlantısı eklenir; Kindle'da dipnot
okuyucu bu bağlantıyla metne döner.
"""
from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import unquote

from lxml import etree

from core.epub_io import EpubBook, parse_xhtml, write_xhtml

_XHTML_SUFFIXES = {".xhtml", ".html", ".htm"}
_SKIP_FILES = {"nav.xhtml", "toc.xhtml"}
_BLOCK_TAGS = {"p", "div", "li", "aside", "section", "dd", "dt", "blockquote"}
_NOTE_TYPES = {"noteref", "footnote", "endnote", "rearnote", "note"}
_NOTE_ID_RE = re.compile(
    r"(?:^|[-_.])(?:fn|ftn|footnote|note|endnote|dipnot|not|en|n)"
    r"[-_.]?(\d{1,4})(?=$|[-_.])",
    re.IGNORECASE,
)
_DIGITS_RE = re.compile(r"(\d{1,4})")
_ROMAN_RE = re.compile(r"^[ivxlcdm]{1,7}$", re.IGNORECASE)
_NOTE_SYMBOLS = set("*†‡§¶")
_BACKLINK_CLASS = "kitap-backlink"


@dataclass
class LinkFix:
    file_href: str
    before: str
    after: str
    kind: str


@dataclass
class LinkFixReport:
    files_scanned: int = 0
    links_scanned: int = 0
    broken_links: int = 0
    links_repaired: int = 0
    ids_added: int = 0
    backlinks_added: int = 0
    fixes: List[LinkFix] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, object]:
        return {
            "files_scanned": self.files_scanned,
            "links_scanned": self.links_scanned,
            "broken_links": self.broken_links,
            "links_repaired": self.links_repaired,
            "ids_added": self.ids_added,
            "backlinks_added": self.backlinks_added,
            "fixes": [
                {
                    "file": fix.file_href,
                    "before": fix.before,
                    "after": fix.after,
                    "kind": fix.kind,
                }
                for fix in self.fixes
            ],
            "warnings": list(self.warnings),
        }

    def merge(self, other: "LinkFixReport") -> None:
        """Combines a second pass (after chapter splitting) with this one."""
        self.files_scanned += other.files_scanned
        self.links_scanned += other.links_scanned
        self.broken_links += other.broken_links
        self.links_repaired += other.links_repaired
        self.ids_added += other.ids_added
        self.backlinks_added += other.backlinks_added
        self.fixes.extend(other.fixes)
        self.warnings.extend(other.warnings)


def _local(tag: str) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].lower()


def _epub_type(element: etree._Element) -> str:
    for key, value in element.attrib.items():
        if key.rsplit("}", 1)[-1].lower() == "type":
            return value.lower()
    return ""


def _clean_text(text: str) -> str:
    return " ".join(text.split())


def _norm(value: str) -> str:
    return re.sub(r"[^0-9a-zçğıöşü]+", "", value.lower())


def _label(value: str) -> str:
    value = unquote(value or "").strip()
    match = _DIGITS_RE.search(value)
    if match:
        return match.group(1)
    stripped = value.strip("[](){} .,:;-–—_")
    if stripped in _NOTE_SYMBOLS:
        return stripped
    if _ROMAN_RE.match(stripped):
        return stripped.lower()
    return ""


def _href_label(href: str) -> str:
    return _label(href.rsplit("#", 1)[-1] if "#" in href else href)


def _is_note_like(
    anchor: str,
    href: str,
    link: etree._Element,
    text: str,
) -> bool:
    types = _epub_type(link)
    if any(note_type in types.split() for note_type in _NOTE_TYPES):
        return True
    hint = f"{anchor} {href} {link.get('id', '')} {link.get('class', '')}".lower()
    if _NOTE_ID_RE.search(hint):
        return True
    parent = link.getparent()
    if parent is not None and _local(parent.tag) in {"sup", "sub"}:
        return bool(_href_label(href) or _label(text))
    label = _label(text)
    if label and link.get("id", "").lower().startswith(("fn", "ftn", "noteref")):
        return True
    return False


def _unique_id(base: str, used: Set[str]) -> str:
    base = re.sub(r"[^0-9A-Za-z_.-]+", "-", base or "").strip("-._")
    if not base:
        base = "not"
    if base[0].isdigit():
        base = "not-" + base
    candidate = base
    index = 2
    while candidate in used:
        candidate = f"{base}-{index}"
        index += 1
    return candidate


def _relative_href(source_rel: str, target_rel: str, anchor: str) -> str:
    if source_rel == target_rel:
        return f"#{anchor}"
    base = posixpath.dirname(source_rel)
    rel = posixpath.relpath(target_rel, base or ".")
    return f"{rel}#{anchor}"


def _element_order(tree: etree._ElementTree) -> Dict[int, int]:
    return {id(element): index for index, element in enumerate(tree.getroot().iter())}


def _note_text_score(element: etree._Element, label: str) -> bool:
    if not label:
        return False
    text = _clean_text("".join(element.itertext()))
    if not text:
        return False
    pattern = re.compile(
        r"^\s*[\[\(]?" + re.escape(label) + r"[\]\)]?[\s.:;–—-]"
    )
    return bool(pattern.match(text))


def _find_note_block(
    tree: etree._ElementTree,
    label: str,
    order: Dict[int, int],
    after: Optional[int],
    ids: Dict[str, etree._Element],
) -> Optional[etree._Element]:
    candidates: List[etree._Element] = []
    for element in tree.getroot().iter():
        if _local(element.tag) not in _BLOCK_TAGS:
            continue
        if element.get("id") or element.get("name"):
            continue
        if any(_local(child.tag) in _BLOCK_TAGS for child in element.iterdescendants()):
            continue
        if after is not None and order.get(id(element), 0) <= after:
            continue
        if _note_text_score(element, label):
            candidates.append(element)
    if len(candidates) == 1:
        return candidates[0]
    return None


def _add_id(element: etree._Element, preferred: str, ids: Dict[str, etree._Element], report: LinkFixReport) -> str:
    anchor_id = _unique_id(preferred, set(ids))
    element.set("id", anchor_id)
    ids[anchor_id] = element
    report.ids_added += 1
    return anchor_id


def _candidate_ids(
    ids: Dict[str, etree._Element],
    anchor: str,
    label: str,
    note_like: bool,
) -> List[str]:
    exact = _norm(anchor)
    scored: List[Tuple[int, str]] = []
    for candidate_id, element in ids.items():
        norm = _norm(candidate_id)
        score = 0
        if norm == exact:
            score = 100
        if note_like and label:
            if _NOTE_ID_RE.search(candidate_id):
                score = max(score, 80)
            if _label(candidate_id) == label:
                score = max(score, 70)
            if _note_text_score(element, label):
                score = max(score, 60)
        elif label and _label(candidate_id) == label:
            score = max(score, 20)
        if score:
            scored.append((score, candidate_id))
    scored.sort(key=lambda item: (-item[0], item[1]))
    if not scored:
        return []
    best = scored[0][0]
    return [candidate_id for score, candidate_id in scored if score == best]


def _resolve_target(
    source_rel: str,
    href: str,
    files_by_base: Dict[str, List[str]],
    existing: Set[str],
) -> Tuple[Optional[str], str]:
    """Returns (target relative path, fragment) for a local href."""
    target, sep, fragment = href.partition("#")
    if not target:
        return source_rel, fragment
    target = unquote(target)
    base = posixpath.dirname(source_rel)
    resolved = posixpath.normpath(posixpath.join(base, target))
    if resolved in existing:
        return resolved, fragment if sep else ""
    # Case-only or basename drift (OCR tools rename files).
    matches = files_by_base.get(posixpath.basename(target).lower(), [])
    if len(matches) == 1:
        return matches[0], fragment if sep else ""
    return None, fragment if sep else ""


def _has_backlink(
    tree: etree._ElementTree, source_rel: str, target_rel: str, ref_id: str
) -> bool:
    for element in tree.getroot().iter():
        if _local(element.tag) != "a":
            continue
        href = element.get("href", "")
        if not href or href.startswith(("#", "http:", "https:", "mailto:", "tel:", "data:")):
            continue
        target, _, fragment = href.partition("#")
        resolved = posixpath.normpath(
            posixpath.join(posixpath.dirname(target_rel), unquote(target))
        )
        if resolved == source_rel and fragment == ref_id:
            return True
    return False


def _add_backlink(
    target_element: etree._Element,
    target_tree: etree._ElementTree,
    source_rel: str,
    target_rel: str,
    ref_id: str,
    report: LinkFixReport,
) -> None:
    if _has_backlink(target_tree, source_rel, target_rel, ref_id):
        return
    backlink = etree.SubElement(target_element, "a")
    backlink.set("class", _BACKLINK_CLASS)
    backlink.set("href", _relative_href(target_rel, source_rel, ref_id))
    backlink.text = " ↩"
    report.backlinks_added += 1


def repair_links(book: EpubBook, max_fixes: int = 2000) -> LinkFixReport:
    """Repairs broken footnote anchors and adds return links.

    Only unique, textually matching targets are touched.  Ambiguous cases and
    ordinary external links are left alone and reported as warnings.
    """
    report = LinkFixReport()
    paths = [
        path
        for path in book.work_dir.rglob("*")
        if path.suffix.lower() in _XHTML_SUFFIXES
        and path.name.lower() not in _SKIP_FILES
    ]
    if not paths:
        return report

    trees: Dict[str, etree._ElementTree] = {}
    rel_by_path: Dict[Path, str] = {}
    ids_by_file: Dict[str, Dict[str, etree._Element]] = {}
    order_by_file: Dict[str, Dict[int, int]] = {}
    files_by_base: Dict[str, List[str]] = {}
    id_converted: Set[str] = set()

    for path in paths:
        try:
            rel = path.relative_to(book.work_dir).as_posix()
        except ValueError:
            continue
        try:
            tree = parse_xhtml(path)
        except Exception as exc:  # noqa: BLE001
            report.warnings.append(f"Bağlantı dosyası okunamadı ({rel}): {exc}")
            continue
        trees[rel] = tree
        rel_by_path[path] = rel
        files_by_base.setdefault(path.name.lower(), []).append(rel)
        ids: Dict[str, etree._Element] = {}
        for element in tree.getroot().iter():
            if not isinstance(element.tag, str):
                continue
            element_id = (element.get("id") or "").strip()
            if not element_id:
                continue
            if element_id in ids:
                report.warnings.append(
                    f"Yinelenen kimlik ({rel}#{element_id}); bağlantı "
                    "hedefi belirsiz bırakıldı."
                )
                continue
            ids[element_id] = element
        # EPUB 2 books often use <a name="fn1"> instead of id.  Promote it to
        # a real id so EPUB 3 readers and our own hrefs agree.
        for element in tree.getroot().iter():
            if not isinstance(element.tag, str) or element.get("id"):
                continue
            name = (element.get("name") or "").strip()
            if not name or name in ids:
                continue
            element.set("id", name)
            ids[name] = element
            report.ids_added += 1
            id_converted.add(rel)
        ids_by_file[rel] = ids
        order_by_file[rel] = _element_order(tree)

    report.files_scanned = len(trees)
    existing = set(trees)
    modified: Set[str] = set(id_converted)

    # Keep a flat index of every id for cross-file footnote repair.
    flat_ids: List[Tuple[str, str, etree._Element]] = [
        (rel, element_id, element)
        for rel, ids in ids_by_file.items()
        for element_id, element in ids.items()
    ]

    for source_rel, tree in list(trees.items()):
        source_ids = ids_by_file[source_rel]
        order = order_by_file[source_rel]
        for link in list(tree.getroot().iter()):
            if _local(link.tag) != "a":
                continue
            href = link.get("href", "")
            if not href or href.startswith(
                ("http:", "https:", "mailto:", "tel:", "data:", "javascript:")
            ):
                continue
            report.links_scanned += 1
            text = _clean_text("".join(link.itertext()))
            target_rel, anchor = _resolve_target(
                source_rel, href, files_by_base, existing
            )
            if target_rel is None:
                # File part is missing: try a note-number match book-wide.
                label = _href_label(href) or _label(text)
                note_like = _is_note_like(anchor, href, link, text)
                matches = [
                    (rel, element_id)
                    for rel, element_id, element in flat_ids
                    if note_like
                    and label
                    and _label(element_id) == label
                    and _NOTE_ID_RE.search(element_id)
                ]
                if len(matches) == 1:
                    new_rel, element_id = matches[0]
                    new_href = _relative_href(source_rel, new_rel, element_id)
                    link.set("href", new_href)
                    report.links_repaired += 1
                    report.fixes.append(
                        LinkFix(source_rel, href, new_href, "dosya")
                    )
                    modified.add(source_rel)
                    continue
                report.warnings.append(
                    f"Bağlantı hedef dosyası bulunamadı ({source_rel}: {href})."
                )
                continue

            target_ids = ids_by_file.get(target_rel, {})
            if not anchor or anchor in target_ids:
                continue

            report.broken_links += 1
            label = _href_label(anchor) or _label(text)
            note_like = _is_note_like(anchor, href, link, text)
            candidates = _candidate_ids(
                target_ids, anchor, label, note_like
            )
            chosen: Optional[str] = candidates[0] if len(candidates) == 1 else None
            if chosen is None and note_like and label:
                block = _find_note_block(
                    trees[target_rel],
                    label,
                    order_by_file[target_rel],
                    order.get(id(link)) if target_rel == source_rel else None,
                    target_ids,
                )
                if block is not None:
                    chosen = _add_id(block, anchor, target_ids, report)
            if chosen is None and note_like and label:
                # The anchor may point at the wrong file entirely.  Accept
                # only a book-wide *unique* paragraph that starts with the
                # note number, never a guess between two candidates.
                block_hits: List[Tuple[str, etree._Element]] = []
                for rel, other_tree in trees.items():
                    block = _find_note_block(
                        other_tree,
                        label,
                        order_by_file[rel],
                        order.get(id(link)) if rel == source_rel else None,
                        ids_by_file[rel],
                    )
                    if block is not None:
                        block_hits.append((rel, block))
                if len(block_hits) == 1:
                    target_rel, block = block_hits[0]
                    target_ids = ids_by_file[target_rel]
                    chosen = _add_id(block, anchor, target_ids, report)
            if chosen is None and note_like and label:
                # Last resort: a unique note target elsewhere in the book.
                matches = [
                    (rel, element_id)
                    for rel, element_id, element in flat_ids
                    if rel != target_rel
                    and _label(element_id) == label
                    and _NOTE_ID_RE.search(element_id)
                ]
                if len(matches) == 1:
                    target_rel, chosen = matches[0]
                    target_ids = ids_by_file[target_rel]
            if chosen is None:
                report.warnings.append(
                    f"Dipnot hedefi belirsiz ({source_rel}: {href})."
                )
                continue

            new_href = _relative_href(source_rel, target_rel, chosen)
            link.set("href", new_href)
            report.links_repaired += 1
            report.fixes.append(LinkFix(source_rel, href, new_href, "çapa"))
            modified.add(source_rel)

            if note_like:
                ref_id = (link.get("id") or "").strip()
                if not ref_id:
                    ref_id = _unique_id(f"fnref{label or '1'}", set(source_ids))
                    link.set("id", ref_id)
                    source_ids[ref_id] = link
                    report.ids_added += 1
                _add_backlink(
                    target_ids[chosen],
                    trees[target_rel],
                    source_rel,
                    target_rel,
                    ref_id,
                    report,
                )
                modified.add(target_rel)

            if len(report.fixes) >= max_fixes:
                report.warnings.append(
                    f"Bağlantı onarımı {max_fixes} düzeltmede durduruldu."
                )
                break

    for rel in modified:
        write_xhtml(book.work_dir / rel, trees[rel])
    return report
