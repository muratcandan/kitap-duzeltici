from __future__ import annotations

import os
import posixpath
import shutil
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote

from bs4 import BeautifulSoup
from lxml import etree

CONTAINER_NS = "urn:oasis:names:tc:opendocument:xmlns:container"
OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
XHTML_NS = "http://www.w3.org/1999/xhtml"


@dataclass
class ManifestItem:
    item_id: str
    href: str
    media_type: str
    properties: str = ""


@dataclass
class EpubBook:
    work_dir: Path
    opf_rel_path: str
    opf_dir_rel: str
    title: str
    author: str
    language: str
    identifier: str
    manifest: Dict[str, ManifestItem]
    spine_ids: List[str]
    ncx_id: Optional[str] = None
    nav_id: Optional[str] = None
    # Chapter detection reuses immutable block analysis between passes. Any
    # operation that changes heading structure clears this cache.
    chapter_blocks_cache: Dict[str, object] = field(default_factory=dict, repr=False)

    @property
    def opf_abs_path(self) -> Path:
        return self.work_dir / self.opf_rel_path

    @property
    def opf_dir_abs(self) -> Path:
        if not self.opf_dir_rel or self.opf_dir_rel == ".":
            return self.work_dir
        return self.work_dir / self.opf_dir_rel

    def resolve_href(self, href: str) -> Path:
        clean_href = unquote(href.split("#")[0])
        return (self.opf_dir_abs / clean_href).resolve()

    def spine_hrefs(self) -> List[str]:
        hrefs: List[str] = []
        for item_id in self.spine_ids:
            item = self.manifest.get(item_id)
            if item and ("html" in item.media_type or item.href.lower().endswith((".xhtml", ".html", ".htm"))):
                hrefs.append(item.href)
        return hrefs


def unpack_epub(epub_path: Path, work_dir: Path) -> EpubBook:
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(epub_path, "r") as zf:
        # Guard against zip-slip: never let an entry escape work_dir.
        for info in zf.infolist():
            target = (work_dir / info.filename).resolve()
            if not str(target).startswith(str(work_dir.resolve()) + os.sep) and target != work_dir.resolve():
                raise ValueError(f"Güvensiz EPUB girişi: {info.filename}")
        zf.extractall(work_dir)

    return load_epub_dir(work_dir)


def load_epub_dir(work_dir: Path) -> EpubBook:
    """Reads an already-unpacked EPUB directory.

    The preview workflow unpacks once, shows the proposed fixes, and only then
    writes the result; this lets the second phase reopen the same directory
    without unpacking the archive again.
    """
    container_path = work_dir / "META-INF" / "container.xml"
    if not container_path.exists():
        raise ValueError("Geçersiz EPUB: META-INF/container.xml bulunamadı.")

    container_tree = etree.parse(str(container_path))
    rootfile_el = container_tree.find(f".//{{{CONTAINER_NS}}}rootfile")
    if rootfile_el is None:
        rootfile_el = container_tree.find(".//rootfile")
    if rootfile_el is None or "full-path" not in rootfile_el.attrib:
        raise ValueError("Geçersiz EPUB: container.xml içinde rootfile bulunamadı.")

    opf_rel_path = rootfile_el.attrib["full-path"]
    opf_dir_rel = posixpath.dirname(opf_rel_path)
    opf_abs = work_dir / opf_rel_path
    if not opf_abs.exists():
        raise ValueError(f"OPF dosyası bulunamadı: {opf_rel_path}")

    opf_tree = etree.parse(str(opf_abs))
    opf_root = opf_tree.getroot()

    def _find_dc(tag: str, default: str = "") -> str:
        el = opf_root.find(f".//{{{DC_NS}}}{tag}")
        if el is not None and el.text:
            return el.text.strip()
        return default

    title = _find_dc("title", "Bilinmeyen Kitap")
    author = _find_dc("creator", "Bilinmeyen Yazar")
    language = _find_dc("language", "tr")
    identifier = _find_dc("identifier", "urn:uuid:epub-fixer-book")

    manifest: Dict[str, ManifestItem] = {}
    nav_id: Optional[str] = None
    ncx_id: Optional[str] = None

    manifest_el = opf_root.find(f"{{{OPF_NS}}}manifest")
    if manifest_el is None:
        manifest_el = opf_root.find("manifest")
    if manifest_el is None:
        raise ValueError("OPF içinde manifest bulunamadı.")

    for item_el in manifest_el:
        if not isinstance(item_el.tag, str):
            continue
        item_id = item_el.attrib.get("id", "")
        href = item_el.attrib.get("href", "")
        media_type = item_el.attrib.get("media-type", "")
        props = item_el.attrib.get("properties", "")
        if item_id and href:
            manifest[item_id] = ManifestItem(
                item_id=item_id,
                href=href,
                media_type=media_type,
                properties=props,
            )
            if "nav" in props.split():
                nav_id = item_id
            if media_type == "application/x-dtbncx+xml":
                ncx_id = item_id

    spine_el = opf_root.find(f"{{{OPF_NS}}}spine")
    if spine_el is None:
        spine_el = opf_root.find("spine")
    if spine_el is None:
        raise ValueError("OPF içinde spine bulunamadı.")

    if not ncx_id and "toc" in spine_el.attrib:
        ncx_id = spine_el.attrib["toc"]

    spine_ids: List[str] = []
    for itemref in spine_el:
        if not isinstance(itemref.tag, str):
            continue
        idref = itemref.attrib.get("idref", "")
        if idref:
            spine_ids.append(idref)

    return EpubBook(
        work_dir=work_dir,
        opf_rel_path=opf_rel_path,
        opf_dir_rel=opf_dir_rel,
        title=title,
        author=author,
        language=language,
        identifier=identifier,
        manifest=manifest,
        spine_ids=spine_ids,
        ncx_id=ncx_id,
        nav_id=nav_id,
    )


def parse_xhtml(file_path: Path) -> etree._ElementTree:
    raw = file_path.read_bytes()
    parser = etree.XMLParser(recover=False, remove_blank_text=False, resolve_entities=False)
    try:
        return etree.fromstring(raw, parser=parser).getroottree()
    except etree.XMLSyntaxError:
        # Fallback: parse messy HTML via BeautifulSoup and convert to valid XHTML tree
        soup = BeautifulSoup(raw.decode("utf-8", errors="replace"), "html.parser")
        html_str = str(soup)
        recover_parser = etree.XMLParser(recover=True, resolve_entities=False)
        root = etree.fromstring(html_str.encode("utf-8"), parser=recover_parser)
        return root.getroottree()


def write_xhtml(file_path: Path, tree: etree._ElementTree) -> None:
    file_path.parent.mkdir(parents=True, exist_ok=True)
    xml_bytes = etree.tostring(
        tree,
        encoding="utf-8",
        xml_declaration=True,
        pretty_print=False,
    )
    file_path.write_bytes(xml_bytes)


def validate_epub_xml(book: EpubBook) -> List[str]:
    errors: List[str] = []
    parser = etree.XMLParser(recover=False, resolve_entities=False)
    for href in book.spine_hrefs():
        path = book.resolve_href(href)
        if not path.exists():
            errors.append(f"Eksik spine dosyası: {href}")
            continue
        try:
            etree.parse(str(path), parser=parser)
        except etree.XMLSyntaxError as exc:
            errors.append(f"XML sözdizimi hatası ({href}): {exc}")
    return errors


def pack_epub(
    work_dir: Path,
    output_path: Path,
    progress_cb: Optional[Callable[[int, int], None]] = None,
) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    mimetype_path = work_dir / "mimetype"
    if not mimetype_path.exists():
        mimetype_path.write_bytes(b"application/epub+zip")

    with zipfile.ZipFile(output_path, "w") as zf:
        # EPUB spec: mimetype MUST be first and MUST be uncompressed (ZIP_STORED)
        zf.write(mimetype_path, "mimetype", compress_type=zipfile.ZIP_STORED)

        entries = []
        for root, _, files in os.walk(work_dir):
            for fname in sorted(files):
                if fname in (".DS_Store", "Thumbs.db") or fname.endswith(".job.db"):
                    continue
                abs_path = Path(root) / fname
                rel_path = abs_path.relative_to(work_dir).as_posix()
                if rel_path != "mimetype":
                    entries.append((abs_path, rel_path))
        total = max(1, len(entries))
        if progress_cb:
            progress_cb(0, total)
        for index, (abs_path, rel_path) in enumerate(entries, start=1):
            zf.write(abs_path, rel_path, compress_type=zipfile.ZIP_DEFLATED)
            if progress_cb:
                progress_cb(index, total)


def validate_packaged_epub(
    epub_path: Path,
    stats: Optional[Dict[str, int]] = None,
) -> List[str]:
    """Post-flight check on the produced file. Catches the mistakes that make
    Kindle reject a book ('bozuk dosya'): bad mimetype entry, dangling
    manifest hrefs, broken XHTML."""
    errors: List[str] = []
    try:
        zf = zipfile.ZipFile(epub_path, "r")
    except zipfile.BadZipFile as exc:
        return [f"ZIP okunamadı: {exc}"]

    with zf:
        infos = zf.infolist()
        if stats is not None:
            names = [info.filename for info in infos]
            stats["files"] = len(names)
            stats["images"] = sum(
                name.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".svg"))
                for name in names
            )
        if not infos:
            return ["EPUB boş."]
        first = infos[0]
        if first.filename != "mimetype":
            errors.append("mimetype ilk girdi değil (Kindle reddedebilir).")
        if first.compress_type != zipfile.ZIP_STORED:
            errors.append("mimetype sıkıştırılmış (ZIP_STORED olmalı).")
        if first.filename == "mimetype" and zf.read("mimetype").strip() != b"application/epub+zip":
            errors.append("mimetype içeriği yanlış.")

        if "META-INF/container.xml" not in zf.namelist():
            errors.append("META-INF/container.xml yok.")
            return errors

        container = etree.fromstring(zf.read("META-INF/container.xml"))
        rootfile = container.find(f".//{{{CONTAINER_NS}}}rootfile")
        if rootfile is None:
            rootfile = container.find(".//rootfile")
        if rootfile is None:
            errors.append("container.xml içinde rootfile yok.")
            return errors

        opf_path = rootfile.get("full-path", "")
        if opf_path not in zf.namelist():
            errors.append(f"OPF bulunamadı: {opf_path}")
            return errors

        opf_dir = posixpath.dirname(opf_path)
        opf = etree.fromstring(zf.read(opf_path))

        manifest: Dict[str, str] = {}
        for item in opf.iter():
            if not isinstance(item.tag, str) or not item.tag.endswith("}item") and item.tag != "item":
                continue
            item_id = item.get("id", "")
            href = unquote(item.get("href", ""))
            if item_id and href:
                manifest[item_id] = href
                target = posixpath.normpath(posixpath.join(opf_dir, href)) if opf_dir else href
                if target not in zf.namelist():
                    errors.append(f"Manifest dosyası eksik: {target}")

        for itemref in opf.iter():
            if not isinstance(itemref.tag, str) or not itemref.tag.endswith("}itemref"):
                continue
            idref = itemref.get("idref", "")
            if idref and idref not in manifest:
                errors.append(f"Spine geçersiz idref: {idref}")

        parser = etree.XMLParser(recover=False, resolve_entities=False)
        for name in zf.namelist():
            if name.lower().endswith((".xhtml", ".html", ".htm", ".ncx", ".opf")):
                try:
                    etree.fromstring(zf.read(name), parser=parser)
                except etree.XMLSyntaxError as exc:
                    errors.append(f"XML hatası ({name}): {exc}")

    return errors
