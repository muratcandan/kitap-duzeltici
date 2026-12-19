"""EPUB metadata completion and (optional) EPUB 2 → 3 conversion.

Only *missing* fields are filled; existing metadata is never overwritten, so a
book that already carries a title/author/language/cover keeps its own values.
"""
from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import List, Optional

from lxml import etree

from core.epub_io import EpubBook, parse_xhtml, write_xhtml

OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
XHTML_NS = "http://www.w3.org/1999/xhtml"
NCX_NS = "http://www.daisy.org/z3986/2005/ncx/"


def _opf(book: EpubBook):
    return etree.parse(str(book.opf_abs_path))


def _metadata(opf):
    return opf.getroot().find(f"{{{OPF_NS}}}metadata")


def _dc(meta, name: str):
    return meta.find(f"{{{DC_NS}}}{name}")


def _set_dc(meta, name: str, value: str) -> None:
    el = _dc(meta, name)
    if el is None:
        el = etree.SubElement(meta, f"{{{DC_NS}}}{name}")
    el.text = value


def _first_heading_title(book: EpubBook) -> Optional[str]:
    try:
        for href in book.spine_ids and book.spine_hrefs() or []:
            path = book.resolve_href(href)
            if not path.exists():
                continue
            tree = parse_xhtml(path)
            for el in tree.getroot().iter():
                tag = el.tag.rsplit("}", 1)[-1].lower()
                if tag in ("h1", "h2") and (el.text or "").strip():
                    return (el.text or "").strip()
    except Exception:  # noqa: BLE001
        return None
    return None


def _cover_image_id(book: EpubBook, manifest) -> Optional[str]:
    # 1. explicit <meta name="cover" content="id">
    opf = _opf(book)
    meta = _metadata(opf)
    for m in meta.findall(f"{{{OPF_NS}}}meta"):
        if m.get("name") == "cover" and m.get("content"):
            return m.get("content")
    # 2. manifest item with properties="cover-image"
    for item in manifest.findall(f"{{{OPF_NS}}}item"):
        if "cover-image" in (item.get("properties") or "").split():
            return item.get("id")
    # 3. an image whose href/id smells like a cover
    for item in manifest.findall(f"{{{OPF_NS}}}item"):
        mt = item.get("media-type", "")
        if not mt.startswith("image/"):
            continue
        hint = (item.get("id", "") + " " + item.get("href", "")).lower()
        if "cover" in hint:
            return item.get("id")
    return None


def _ensure_cover_meta(opf, cover_id: str) -> bool:
    meta = _metadata(opf)
    for m in meta.findall(f"{{{OPF_NS}}}meta"):
        if m.get("name") == "cover":
            return False  # already present
    m = etree.SubElement(meta, f"{{{OPF_NS}}}meta")
    m.set("name", "cover")
    m.set("content", cover_id)
    return True


def _ncx_nav_points(book: EpubBook) -> List[tuple]:
    if not book.ncx_id:
        return []
    item = book.manifest.get(book.ncx_id)
    if item is None:
        return []
    path = book.resolve_href(item.href)
    if not path.exists():
        return []
    try:
        tree = etree.parse(str(path))
    except Exception:  # noqa: BLE001
        return []
    points: List[tuple] = []

    def walk(navpoint, depth=1):
        label_el = navpoint.find(f"{{{NCX_NS}}}navLabel/{{{NCX_NS}}}text")
        content_el = navpoint.find(f"{{{NCX_NS}}}content")
        if label_el is not None and content_el is not None and content_el.get("src"):
            points.append((depth, (label_el.text or "").strip(), content_el.get("src")))
        for child in navpoint.findall(f"{{{NCX_NS}}}navPoint"):
            walk(child, depth + 1)

    for np in tree.getroot().findall(f".//{{{NCX_NS}}}navPoint"):
        # only top-level navPoints are direct children of navMap
        pass
    navmap = tree.getroot().find(f"{{{NCX_NS}}}navMap")
    if navmap is None:
        return points
    for np in navmap.findall(f"{{{NCX_NS}}}navPoint"):
        walk(np, 1)
    return points


def _write_nav_xhtml(book: EpubBook, points: List[tuple]) -> str:
    """Returns the relative href of the created nav document."""
    # Place nav.xhtml next to the OPF.
    opf_dir = book.opf_abs_path.parent
    nav_rel = "nav.xhtml"
    nav_abs = opf_dir / nav_rel
    # Build nested list from flat (depth, title, src) list.
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<!DOCTYPE html>',
        f'<html xmlns="{XHTML_NS}" xmlns:epub="http://www.idpf.org/epub/3.0">',
        "<head><title>İçindekiler</title></head>",
        "<body>",
        '  <nav epub:type="toc" id="toc">',
        "    <h1>İçindekiler</h1>",
        "    <ol>",
    ]
    # Simple flat list (good enough for a generated nav).
    for _depth, title, src in points:
        lines.append(f'      <li><a href="{src}">{_escape(title)}</a></li>')
    lines += ["    </ol>", "  </nav>", "</body>", "</html>"]
    nav_abs.write_text("\n".join(lines), encoding="utf-8")
    return nav_rel


def _escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def fix_metadata(book: EpubBook, convert_to_epub3: bool = False) -> List[str]:
    """Fills in missing metadata. Returns a list of human-readable changes."""
    changes: List[str] = []
    opf = _opf(book)
    root = opf.getroot()
    meta = _metadata(opf)
    manifest = root.find(f"{{{OPF_NS}}}manifest")

    # Title
    title_el = _dc(meta, "title")
    title = (title_el.text or "").strip() if title_el is not None else ""
    if not title:
        candidate = _first_heading_title(book) or book.opf_abs_path.stem
        # Clean filename-ish stems.
        candidate = re.sub(r"[_\-]+", " ", candidate).strip()
        if not candidate:
            candidate = "Adsız Kitap"
        _set_dc(meta, "title", candidate)
        changes.append(f"Başlık eksikti → '{candidate}'")

    # Creator
    creator_el = _dc(meta, "creator")
    creator = (creator_el.text or "").strip() if creator_el is not None else ""
    if not creator:
        _set_dc(meta, "creator", "Bilinmeyen Yazar")
        changes.append("Yazar eksikti → 'Bilinmeyen Yazar' (yer tutucu)")

    # Language
    lang_el = _dc(meta, "language")
    lang = (lang_el.text or "").strip() if lang_el is not None else ""
    if not lang:
        _set_dc(meta, "language", "tr")
        changes.append("Dil eksikti → 'tr'")

    # Identifier
    id_el = _dc(meta, "identifier")
    if id_el is None or not (id_el.text or "").strip():
        new_id = f"urn:uuid:{uuid.uuid4()}"
        _set_dc(meta, "identifier", new_id)
        # ensure unique-identifier attribute points at it
        if not root.get("unique-identifier"):
            root.set("unique-identifier", "uid")
        id_el = _dc(meta, "identifier")
        if id_el is not None:
            id_el.set("id", "uid")
        changes.append("Tanımlayıcı (UUID) eklendi")

    # Cover
    cover_id = _cover_image_id(book, manifest)
    if cover_id is not None:
        if _ensure_cover_meta(opf, cover_id):
            changes.append(f"Kapak referansı eklendi ({cover_id})")
    else:
        changes.append("Kapak görseli bulunamadı; kapak eklenmedi")

    # EPUB 2 -> 3 conversion
    if convert_to_epub3:
        root.set("version", "3.0")
        # nav document
        nav_href = None
        for item in manifest.findall(f"{{{OPF_NS}}}item"):
            if "nav" in (item.get("properties") or "").split():
                nav_href = item.get("href")
                break
        if nav_href is None:
            points = _ncx_nav_points(book)
            if not points:
                # Fall back to spine headings
                for href in book.spine_hrefs():
                    path = book.resolve_href(href)
                    if not path.exists():
                        continue
                    try:
                        tree = parse_xhtml(path)
                    except Exception:  # noqa: BLE001
                        continue
                    for el in tree.getroot().iter():
                        tag = el.tag.rsplit("}", 1)[-1].lower()
                        if tag in ("h1", "h2") and (el.text or "").strip():
                            points.append((1, (el.text or "").strip(), href))
            if points:
                nav_rel = _write_nav_xhtml(book, points)
                nav_id = "nav"
                # avoid duplicate id
                existing_ids = {it.get("id") for it in manifest.findall(f"{{{OPF_NS}}}item")}
                if nav_id in existing_ids:
                    nav_id = "nav_epub3"
                item = etree.SubElement(manifest, f"{{{OPF_NS}}}item")
                item.set("id", nav_id)
                item.set("href", nav_rel)
                item.set("media-type", "application/xhtml+xml")
                item.set("properties", "nav")
                changes.append("EPUB 3 gezinme belgesi (nav.xhtml) oluşturuldu")
        changes.append("OPF sürümü 3.0 olarak güncellendi")

    opf.write(str(book.opf_abs_path), encoding="utf-8", xml_declaration=True)
    return changes