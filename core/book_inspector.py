"""Fast, read-only EPUB inspector & OCR Health Score calculator (<0.2 s).

Reads directly from the EPUB ZIP archive without unpacking to disk, so the
desktop Studio can immediately display the book's cover artwork, metadata,
word count, reading time, and an OCR quality health score the moment a file
is dropped in.
"""
from __future__ import annotations

import posixpath
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional
from xml.etree import ElementTree as ET

_TAG_STRIP_RE = re.compile(r"<[^>]+>")
_WORD_RE = re.compile(r"[A-Za-zÇĞİÖŞÜçğıöşüÂÎÛâîû0-9]+")
_DIGIT_OCR_RE = re.compile(r"\b[A-Za-zÇĞİÖŞÜçğıöşü]+[0-9]+[A-Za-zÇĞİÖŞÜçğıöşü]+\b")
_MIXED_CASE_RE = re.compile(r"\b[a-zçğıöşü]+[A-ZÇĞİÖŞÜ][a-zçğıöşüA-ZÇĞİÖŞÜ]*\b")
_HYPHEN_BREAK_RE = re.compile(r"[a-zçğıöşü]-\s*\n\s*[a-zçğıöşü]")
_SPACE_PUNCT_RE = re.compile(r"\S[ \t]+[,.;:!?]")
_STRAY_PAGE_RE = re.compile(r"<p[^>]*>\s*[-–—]?\s*\d{1,4}\s*[-–—]?\s*</p>", re.IGNORECASE)


@dataclass
class BookInspection:
    path: str
    title: str = ""
    author: str = ""
    language: str = ""
    epub_version: str = ""
    file_size_bytes: int = 0
    spine_count: int = 0
    word_count: int = 0
    reading_minutes: int = 0
    cover_bytes: Optional[bytes] = None
    health_score: int = 100
    health_grade: str = "Mükemmel"
    digit_ocr_hits: int = 0
    mixed_case_hits: int = 0
    hyphen_hits: int = 0
    stray_page_hits: int = 0
    typography_hits: int = 0

    @property
    def size_label(self) -> str:
        mb = self.file_size_bytes / (1024 * 1024)
        if mb >= 1.0:
            return f"{mb:.1f} MB"
        kb = max(1, self.file_size_bytes // 1024)
        return f"{kb} KB"

    @property
    def reading_label(self) -> str:
        mins = max(1, self.reading_minutes)
        if mins < 60:
            return f"~{mins} dk"
        h, m = divmod(mins, 60)
        return f"~{h} sa {m} dk" if m else f"~{h} sa"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _resolve_zip_path(opf_dir: str, href: str) -> str:
    clean = href.split("#", 1)[0].split("?", 1)[0]
    joined = posixpath.normpath(posixpath.join(opf_dir, clean)) if opf_dir else posixpath.normpath(clean)
    return joined.lstrip("/")


def _find_cover_bytes(
    zf: zipfile.ZipFile,
    opf_root: ET.Element,
    opf_dir: str,
    manifest: Dict[str, tuple[str, str, str]],
) -> Optional[bytes]:
    names = set(zf.namelist())
    cover_href: Optional[str] = None

    # 1. EPUB 3 properties="cover-image"
    for _item_id, (href, media_type, props) in manifest.items():
        if "cover-image" in props.split() and media_type.startswith("image/"):
            cover_href = href
            break

    # 2. EPUB 2 <meta name="cover" content="item-id"/>
    if cover_href is None:
        for el in opf_root.iter():
            if _local(el.tag) == "meta" and el.attrib.get("name", "").lower() == "cover":
                cid = el.attrib.get("content", "")
                if cid in manifest:
                    cover_href = manifest[cid][0]
                    break

    # 3. Heuristic: image manifest item with "cover" or "kapak" in id/href
    if cover_href is None:
        for item_id, (href, media_type, _props) in manifest.items():
            if media_type.startswith("image/") and any(
                tok in (item_id + " " + href).lower() for tok in ("cover", "kapak")
            ):
                cover_href = href
                break

    if cover_href is None:
        return None
    zpath = _resolve_zip_path(opf_dir, cover_href)
    if zpath not in names:
        # Case-insensitive fallback
        lower_map = {n.lower(): n for n in names}
        zpath = lower_map.get(zpath.lower(), "")
    if not zpath:
        return None
    try:
        data = zf.read(zpath)
        return data if data and len(data) <= 12 * 1024 * 1024 else None
    except Exception:  # noqa: BLE001
        return None


def inspect_epub_fast(epub_path: Path) -> BookInspection:
    """Inspects an EPUB archive in memory without writing to disk."""
    epub_path = Path(epub_path)
    info = BookInspection(
        path=str(epub_path),
        title=epub_path.stem,
        file_size_bytes=epub_path.stat().st_size if epub_path.exists() else 0,
    )
    if not epub_path.exists():
        return info

    try:
        with zipfile.ZipFile(epub_path, "r") as zf:
            names = set(zf.namelist())
            opf_path = ""
            if "META-INF/container.xml" in names:
                c_root = ET.fromstring(zf.read("META-INF/container.xml"))
                for el in c_root.iter():
                    if _local(el.tag) == "rootfile" and el.attrib.get("full-path"):
                        opf_path = el.attrib["full-path"]
                        break
            if not opf_path:
                opf_path = next((n for n in names if n.lower().endswith(".opf")), "")
            if not opf_path or opf_path not in names:
                return info

            opf_dir = posixpath.dirname(opf_path)
            opf_root = ET.fromstring(zf.read(opf_path))
            info.epub_version = opf_root.attrib.get("version", "2.0")

            for el in opf_root.iter():
                tag = _local(el.tag)
                txt = (el.text or "").strip()
                if not txt:
                    continue
                if tag == "title" and info.title == epub_path.stem:
                    info.title = txt
                elif tag == "creator" and not info.author:
                    info.author = txt
                elif tag == "language" and not info.language:
                    info.language = txt

            manifest: Dict[str, tuple[str, str, str]] = {}
            for el in opf_root.iter():
                if _local(el.tag) == "item":
                    iid = el.attrib.get("id", "")
                    href = el.attrib.get("href", "")
                    mt = el.attrib.get("media-type", "")
                    props = el.attrib.get("properties", "")
                    if iid and href:
                        manifest[iid] = (href, mt, props)

            spine_hrefs: List[str] = []
            for el in opf_root.iter():
                if _local(el.tag) == "itemref":
                    idref = el.attrib.get("idref", "")
                    if idref in manifest:
                        spine_hrefs.append(manifest[idref][0])

            info.spine_count = len(spine_hrefs)
            info.cover_bytes = _find_cover_bytes(zf, opf_root, opf_dir, manifest)

            total_words = 0
            digit_hits = 0
            mixed_hits = 0
            hyphen_hits = 0
            page_hits = 0
            typo_hits = 0

            for href in spine_hrefs:
                zpath = _resolve_zip_path(opf_dir, href)
                if zpath not in names:
                    continue
                raw = zf.read(zpath).decode("utf-8", errors="ignore")
                # Slice to body if present for faster, cleaner signal
                body_idx = raw.lower().find("<body")
                chunk = raw[body_idx:] if body_idx >= 0 else raw
                page_hits += len(_STRAY_PAGE_RE.findall(chunk))
                text = _TAG_STRIP_RE.sub(" ", chunk)
                words = _WORD_RE.findall(text)
                total_words += len(words)
                digit_hits += len(_DIGIT_OCR_RE.findall(text))
                mixed_hits += len(_MIXED_CASE_RE.findall(text))
                hyphen_hits += len(_HYPHEN_BREAK_RE.findall(text))
                typo_hits += len(_SPACE_PUNCT_RE.findall(text))

            info.word_count = total_words
            info.reading_minutes = max(1, round(total_words / 220)) if total_words else 0
            info.digit_ocr_hits = digit_hits
            info.mixed_case_hits = mixed_hits
            info.hyphen_hits = hyphen_hits
            info.stray_page_hits = page_hits
            info.typography_hits = typo_hits

            # Compute normalized OCR Health Score (0-100)
            denom = max(500, total_words)
            weighted_issues = (
                digit_hits * 4.0
                + mixed_hits * 3.5
                + hyphen_hits * 1.2
                + page_hits * 1.5
                + typo_hits * 0.6
            )
            penalty = min(75.0, (weighted_issues / denom) * 1800.0)
            score = max(15, min(100, round(100.0 - penalty)))
            info.health_score = score
            if score >= 92:
                info.health_grade = "Mükemmel"
            elif score >= 78:
                info.health_grade = "İyi — hafif temizlik"
            elif score >= 58:
                info.health_grade = "Orta — OCR onarımı önerilir"
            else:
                info.health_grade = "Yoğun OCR gürültüsü"
    except Exception:  # noqa: BLE001
        pass

    return info
