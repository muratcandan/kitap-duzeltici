"""OPF, nav.xhtml, and toc.ncx builders for EPUB chapter restructuring."""
from __future__ import annotations

import posixpath
from dataclasses import dataclass, field
from typing import List

from lxml import etree

from core.epub_io import EpubBook, write_xhtml


@dataclass
class ChapterDoc:
    href: str
    title: str
    level: int


@dataclass
class RebuildResult:
    chapters: List[ChapterDoc] = field(default_factory=list)
    created_files: List[str] = field(default_factory=list)
    removed_files: List[str] = field(default_factory=list)
    spine_entries: int = 0


def _child_tag(parent: etree._Element, local: str) -> str:
    if isinstance(parent.tag, str) and parent.tag.startswith("{"):
        ns = parent.tag.split("}", 1)[0][1:]
        return f"{{{ns}}}{local}"
    return local


def _abs_from_opf(book: EpubBook, opf_relative_href: str) -> str:
    if book.opf_dir_rel and book.opf_dir_rel != ".":
        return posixpath.normpath(posixpath.join(book.opf_dir_rel, opf_relative_href))
    return posixpath.normpath(opf_relative_href)


def _unique_id(existing: set, base: str) -> str:
    candidate = base
    i = 1
    while candidate in existing:
        i += 1
        candidate = f"{base}_{i}"
    existing.add(candidate)
    return candidate


def _ensure_manifest_item(
    manifest_el: etree._Element,
    existing_ids: set,
    preferred_id: str,
    href: str,
    media_type: str,
    properties: str = "",
) -> str:
    for item in manifest_el:
        if not isinstance(item.tag, str):
            continue
        if item.get("href") == href:
            if properties and properties not in (item.get("properties") or ""):
                item.set("properties", properties)
            return item.get("id", preferred_id)

    item_id = _unique_id(existing_ids, preferred_id)
    item = etree.SubElement(manifest_el, _child_tag(manifest_el, "item"))
    item.set("id", item_id)
    item.set("href", href)
    item.set("media-type", media_type)
    if properties:
        item.set("properties", properties)
    return item_id


def _relative_from(base_dir: str, target: str) -> str:
    """TOC/nav hrefs are relative to the TOC file, not to the OPF."""
    if not base_dir:
        return target
    return posixpath.relpath(target, base_dir)


@dataclass
class _TocNode:
    item: ChapterDoc
    children: List["_TocNode"] = field(default_factory=list)


def _toc_tree(toc: List[ChapterDoc]) -> List[_TocNode]:
    roots: List[_TocNode] = []
    stack: List[_TocNode] = []
    for item in toc:
        node = _TocNode(item)
        while stack and stack[-1].item.level >= item.level:
            stack.pop()
        if stack:
            stack[-1].children.append(node)
        else:
            roots.append(node)
        stack.append(node)
    return roots


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _render_nav_nodes(nodes: List[_TocNode], nav_dir: str, indent: str) -> List[str]:
    lines = [f"{indent}<ol>"]
    for node in nodes:
        href = _escape(_relative_from(nav_dir, node.item.href))
        lines.append(f'{indent}  <li><a href="{href}">{_escape(node.item.title)}</a>')
        if node.children:
            lines.extend(_render_nav_nodes(node.children, nav_dir, indent + "    "))
        lines.append(f"{indent}  </li>")
    lines.append(f"{indent}</ol>")
    return lines


def _write_nav(book: EpubBook, nav_href: str, toc: List[ChapterDoc]) -> None:
    nav_dir = posixpath.dirname(nav_href)
    tree = _toc_tree(toc)
    items = "\n".join(_render_nav_nodes(tree, nav_dir, "    ")) if tree else ""
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
<head><title>İçindekiler</title></head>
<body>
  <nav epub:type="toc" id="toc">
    <h1>İçindekiler</h1>
{items}
  </nav>
</body>
</html>
"""
    nav_abs = book.work_dir / _abs_from_opf(book, nav_href)
    write_xhtml(nav_abs, etree.fromstring(xml.encode("utf-8")).getroottree())


def _render_ncx_nodes(
    nodes: List[_TocNode], ncx_dir: str, counter: List[int], indent: str
) -> List[str]:
    lines: List[str] = []
    for node in nodes:
        counter[0] += 1
        play = counter[0]
        href = _escape(_relative_from(ncx_dir, node.item.href))
        lines.append(f'{indent}<navPoint id="np{play}" playOrder="{play}">')
        lines.append(f"{indent}  <navLabel><text>{_escape(node.item.title)}</text></navLabel>")
        lines.append(f'{indent}  <content src="{href}"/>')
        if node.children:
            lines.extend(
                _render_ncx_nodes(node.children, ncx_dir, counter, indent + "  ")
            )
        lines.append(f"{indent}</navPoint>")
    return lines


def _write_ncx(
    book: EpubBook,
    ncx_href: str,
    toc: List[ChapterDoc],
    identifier: str,
    title: str,
) -> None:
    ncx_dir = posixpath.dirname(ncx_href)
    tree = _toc_tree(toc)
    counter = [0]
    points = "\n".join(_render_ncx_nodes(tree, ncx_dir, counter, "    "))
    depth = max((c.level for c in toc), default=1)
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <head>
    <meta name="dtb:uid" content="{_escape(identifier)}"/>
    <meta name="dtb:depth" content="{depth}"/>
    <meta name="dtb:totalPageCount" content="0"/>
    <meta name="dtb:maxPageNumber" content="0"/>
  </head>
  <docTitle><text>{_escape(title)}</text></docTitle>
  <navMap>
{points}
  </navMap>
</ncx>
"""
    ncx_abs = book.work_dir / _abs_from_opf(book, ncx_href)
    ncx_abs.parent.mkdir(parents=True, exist_ok=True)
    ncx_abs.write_bytes(xml.encode("utf-8"))


def write_opf(book: EpubBook, tree: etree._ElementTree) -> None:
    tree.write(
        str(book.opf_abs_path),
        encoding="utf-8",
        xml_declaration=True,
        pretty_print=False,
    )
