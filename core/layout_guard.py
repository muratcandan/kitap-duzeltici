"""Düzen koruması: görsel, CSS ve manifest sorunlarını onarır.

OCR kaynaklı EPUB'larda sık görülen ve okuma deneyimini bozan sorunlar:

* manifest'te olmayan (veya spine'da karşılığı bulunmayan) dosyalar,
* büyük/küçük harf farkı yüzünden bulunamayan görsel ve CSS yolları
  (``Images/Kapak.JPG`` ↔ ``images/kapak.jpg``),
* sayfaya sığmayan, taşan görseller (``max-width`` yok),

Bu modül bunları yerel olarak, sıfır token ile onarır.  Metne dokunmaz;
yalnızca yolları, manifest kayıtlarını ve görsel stilini düzeltir.
"""
from __future__ import annotations

import posixpath
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import unquote

from lxml import etree

from core.epub_io import OPF_NS, EpubBook, parse_xhtml, write_xhtml

IMG_STYLE_ID = "layout-guard-style"
IMG_STYLE = (
    "img, svg image { max-width: 100%; height: auto; }"
)
REMOTE_PREFIXES = ("http:", "https:", "mailto:", "tel:", "data:", "#", "//")
XHTML_SUFFIXES = {".xhtml", ".html", ".htm"}


@dataclass
class LayoutReport:
    manifest_added: List[str] = field(default_factory=list)
    manifest_removed: List[str] = field(default_factory=list)
    fixed_references: List[str] = field(default_factory=list)
    missing_references: List[str] = field(default_factory=list)
    css_injected: int = 0
    spine_repaired: int = 0
    warnings: List[str] = field(default_factory=list)

    @property
    def total_fixes(self) -> int:
        return (
            len(self.manifest_added)
            + len(self.manifest_removed)
            + len(self.fixed_references)
            + self.css_injected
            + self.spine_repaired
        )

    def to_dict(self) -> Dict[str, object]:
        return {
            "manifest_added": self.manifest_added,
            "manifest_removed": self.manifest_removed,
            "fixed_references": self.fixed_references,
            "missing_references": self.missing_references,
            "css_injected": self.css_injected,
            "spine_repaired": self.spine_repaired,
            "warnings": self.warnings,
        }


def _local_name(tag: str) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].lower()


def _opf_element(root: etree._Element, local: str) -> Optional[etree._Element]:
    el = root.find(f"{{{OPF_NS}}}{local}")
    if el is None:
        el = root.find(local)
    return el


def _child_tag(parent: etree._Element, local: str) -> str:
    tag = parent.tag if isinstance(parent.tag, str) else ""
    if tag.startswith("{"):
        return "{" + tag[1:].split("}", 1)[0] + "}" + local
    return local


def _media_type(path: Path) -> str:
    suffix = path.suffix.lower()
    return {
        ".xhtml": "application/xhtml+xml",
        ".html": "application/xhtml+xml",
        ".htm": "application/xhtml+xml",
        ".css": "text/css",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".gif": "image/gif",
        ".svg": "image/svg+xml",
        ".webp": "image/webp",
        ".ttf": "font/ttf",
        ".otf": "font/otf",
        ".woff": "font/woff",
        ".woff2": "font/woff2",
        ".js": "application/javascript",
        ".ncx": "application/x-dtbncx+xml",
    }.get(suffix, "application/octet-stream")


def _rel_to_workdir(book: EpubBook, path: Path) -> str:
    try:
        return path.resolve().relative_to(book.work_dir.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _workdir_rel(book: EpubBook, opf_relative_href: str) -> str:
    if book.opf_dir_rel and book.opf_dir_rel != ".":
        return posixpath.normpath(
            posixpath.join(book.opf_dir_rel, opf_relative_href)
        )
    return posixpath.normpath(opf_relative_href)


def _opf_relative(book: EpubBook, workdir_rel: str) -> str:
    prefix = (book.opf_dir_rel or "").rstrip("/")
    if prefix and prefix != ".":
        if workdir_rel == prefix:
            return ""
        if workdir_rel.startswith(prefix + "/"):
            return workdir_rel[len(prefix) + 1:]
    return workdir_rel


def _case_map(book: EpubBook) -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    for path in book.work_dir.rglob("*"):
        if not path.is_file():
            continue
        rel = _rel_to_workdir(book, path)
        if rel.startswith("META-INF/") or rel in {"mimetype", book.opf_rel_path}:
            continue
        mapping.setdefault(rel.lower(), rel)
    return mapping


def _resolve_reference(
    book: EpubBook,
    doc_workdir_rel: str,
    href: str,
    case_map: Dict[str, str],
) -> Tuple[Optional[str], Optional[str]]:
    """Returns ``(new_href, actual_workdir_rel)`` or ``(None, None)``.

    ``new_href`` is relative to the document and only differs when the case
    of an existing file had to be corrected.
    """
    target, sep, anchor = href.partition("#")
    if not target or href.startswith(REMOTE_PREFIXES):
        return None, None
    base_dir = posixpath.dirname(doc_workdir_rel)
    decoded = unquote(target)
    target_rel = posixpath.normpath(posixpath.join(base_dir, decoded))
    actual = case_map.get(target_rel.lower())
    if actual is None:
        # A file that is not in the case map (e.g. generated after the map was
        # built) may still exist; trust it then.
        if (book.work_dir / target_rel).exists():
            return None, target_rel
        return None, None
    if actual == target_rel:
        return None, actual
    new_target = posixpath.relpath(actual, base_dir) if base_dir else actual
    if sep and anchor:
        new_target += "#" + anchor
    return new_target, actual


def _inject_style(tree: etree._ElementTree) -> bool:
    root = tree.getroot()
    head = None
    for el in root.iter():
        if _local_name(el.tag) == "head":
            head = el
            break
    if head is None:
        return False
    for el in head:
        if el.get("id") == IMG_STYLE_ID:
            return False
    head_tag = head.tag if isinstance(head.tag, str) else "head"
    if head_tag.startswith("{"):
        style_tag = "{" + head_tag[1:].split("}", 1)[0] + "}style"
    else:
        style_tag = "style"
    style = etree.SubElement(head, style_tag)
    style.set("id", IMG_STYLE_ID)
    style.set("type", "text/css")
    style.text = IMG_STYLE
    return True


def audit_and_repair_layout(book: EpubBook) -> LayoutReport:
    """Audits and repairs manifest gaps, resource paths and image overflow."""
    report = LayoutReport()
    case_map = _case_map(book)

    opf_tree = etree.parse(str(book.opf_abs_path))
    opf_root = opf_tree.getroot()
    manifest_el = _opf_element(opf_root, "manifest")
    spine_el = _opf_element(opf_root, "spine")
    if manifest_el is None:
        report.warnings.append("OPF içinde manifest bulunamadı; düzen onarılamadı.")
        return report

    items: Dict[str, etree._Element] = {}
    href_to_item: Dict[str, etree._Element] = {}
    used_ids: Set[str] = set()
    for item in list(manifest_el):
        if not isinstance(item.tag, str):
            continue
        item_id = item.get("id", "")
        href = item.get("href", "")
        if item_id:
            used_ids.add(item_id)
        if href:
            items[item_id] = item
            href_to_item[href] = item

    # 1) Manifest items whose file is missing: try a case-insensitive match.
    for item in list(items.values()):
        href = item.get("href", "")
        if not href:
            continue
        target_rel = _workdir_rel(book, unquote(href))
        actual = case_map.get(target_rel.lower())
        if actual is None:
            report.missing_references.append(href)
            report.warnings.append(f"Manifest dosyası bulunamadı: {href}")
            continue
        if actual == target_rel:
            continue
        new_href = _opf_relative(book, actual)
        item.set("href", new_href)
        href_to_item.pop(href, None)
        href_to_item[new_href] = item
        report.fixed_references.append(f"{href} → {new_href}")

    # 2) Spine entries that point at a missing manifest id.  Match by filename
    #    as a last resort so the reading order survives.
    if spine_el is not None:
        for ref in list(spine_el):
            if not isinstance(ref.tag, str):
                continue
            idref = ref.get("idref", "")
            if idref in items:
                continue
            stem = idref.rsplit("_", 1)[0]
            match = next(
                (
                    item_id
                    for item_id, item in items.items()
                    if item.get("href", "").rsplit("/", 1)[-1].rsplit(".", 1)[0] == stem
                    or item_id == stem
                ),
                None,
            )
            if match:
                ref.set("idref", match)
                report.spine_repaired += 1
            else:
                spine_el.remove(ref)
                report.manifest_removed.append(idref)
                report.warnings.append(
                    f"Spine'da karşılığı olmayan kayıt kaldırıldı: {idref}"
                )

    # 3) Walk content documents: fix resource paths and add the image guard.
    referenced: Set[str] = set()
    content_hrefs = {
        item.get("href", "")
        for item in items.values()
        if item.get("media-type", "") in {"application/xhtml+xml", "text/html"}
    }
    nav_hrefs = {
        item.get("href", "")
        for item in items.values()
        if "nav" in (item.get("properties") or "").split()
    }
    if spine_el is not None:
        for ref in spine_el:
            if not isinstance(ref.tag, str):
                continue
            item = items.get(ref.get("idref", ""))
            if item is not None and item.get("href"):
                content_hrefs.add(item.get("href", ""))

    for href in sorted(content_hrefs):
        if not href:
            continue
        path = book.resolve_href(href)
        if not path.exists():
            continue
        doc_workdir_rel = _workdir_rel(book, unquote(href))
        try:
            tree = parse_xhtml(path)
        except Exception as exc:  # noqa: BLE001
            report.warnings.append(f"{href} okunamadı: {exc}")
            continue
        modified = False
        for element in tree.getroot().iter():
            if not isinstance(element.tag, str):
                continue
            attrs: List[str] = []
            local = _local_name(element.tag)
            if local in {"img", "source", "audio", "video", "script", "iframe"}:
                attrs = ["src"]
            elif local in {"image", "use"}:
                attrs = ["href", "{http://www.w3.org/1999/xlink}href"]
            elif local == "link":
                attrs = ["href"]
            elif local == "object":
                attrs = ["data"]
            for attr in attrs:
                value = element.get(attr)
                if not value:
                    continue
                new_value, actual = _resolve_reference(
                    book, doc_workdir_rel, value, case_map
                )
                if actual is not None:
                    referenced.add(actual)
                if new_value and new_value != value:
                    element.set(attr, new_value)
                    report.fixed_references.append(f"{href}: {value} → {new_value}")
                    modified = True
                elif actual is None and not value.startswith(REMOTE_PREFIXES):
                    if len(report.missing_references) < 50:
                        report.missing_references.append(f"{href}: {value}")
        if href not in nav_hrefs and _inject_style(tree):
            report.css_injected += 1
            modified = True
        if modified:
            write_xhtml(path, tree)

    # 4) Add manifest entries for content files that exist but are unlisted.
    for path in book.work_dir.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in XHTML_SUFFIXES:
            continue
        rel = _rel_to_workdir(book, path)
        if rel.startswith("META-INF/") or rel == book.opf_rel_path:
            continue
        opf_href = _opf_relative(book, rel)
        if opf_href in href_to_item:
            continue
        item_id = _unique_id(used_ids, path.stem or "doc")
        item = etree.SubElement(manifest_el, _child_tag(manifest_el, "item"))
        item.set("id", item_id)
        item.set("href", opf_href)
        item.set("media-type", "application/xhtml+xml")
        items[item_id] = item
        href_to_item[opf_href] = item
        report.manifest_added.append(opf_href)

    # 5) Referenced resources (images, CSS, fonts) missing from the manifest.
    for rel in sorted(referenced):
        opf_href = _opf_relative(book, rel)
        if opf_href in href_to_item:
            continue
        path = book.work_dir / rel
        if not path.exists():
            continue
        item_id = _unique_id(used_ids, path.stem or "res")
        item = etree.SubElement(manifest_el, _child_tag(manifest_el, "item"))
        item.set("id", item_id)
        item.set("href", opf_href)
        item.set("media-type", _media_type(path))
        href_to_item[opf_href] = item
        report.manifest_added.append(opf_href)

    if report.manifest_added or report.manifest_removed or report.fixed_references or report.spine_repaired:
        opf_tree.write(
            str(book.opf_abs_path),
            encoding="utf-8",
            xml_declaration=True,
            pretty_print=False,
        )
    return report


def _unique_id(existing: Set[str], base: str) -> str:
    candidate = base or "item"
    index = 1
    while candidate in existing:
        index += 1
        candidate = f"{base}_{index}"
    existing.add(candidate)
    return candidate
