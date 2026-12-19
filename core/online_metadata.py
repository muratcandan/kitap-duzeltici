"""Optional online metadata lookup (Open Library + optional Google Books).

Entirely opt-in: nothing is fetched unless the user explicitly asks. A single
search is a few tens of kilobytes; downloading a cover image is ~50-200 KB.
Open Library needs no API key; Google Books can be used with a user-supplied key
for richer results (description, page count).
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

import httpx

SEARCH_URL = "https://openlibrary.org/search.json"
WORK_URL = "https://openlibrary.org{key}.json"
COVER_URL = "https://covers.openlibrary.org/b/id/{cover_id}-M.jpg"
TIMEOUT = 15.0


def search_books(query: str, max_results: int = 6, google_key: Optional[str] = None) -> List[Dict[str, object]]:
    """Returns a list of candidate metadata dicts. Never raises."""
    query = (query or "").strip()
    if not query:
        return []

    # Prefer Google Books when a key is supplied (richer data).
    if google_key:
        try:
            params = {"q": query, "maxResults": max_results, "printType": "books", "key": google_key}
            with httpx.Client(timeout=TIMEOUT) as client:
                resp = client.get("https://www.googleapis.com/books/v1/volumes", params=params)
                resp.raise_for_status()
                data = resp.json()
            out: List[Dict[str, object]] = []
            for item in data.get("items", []) or []:
                info = item.get("volumeInfo", {}) or {}
                image_links = info.get("imageLinks", {}) or {}
                thumb = image_links.get("thumbnail") or image_links.get("smallThumbnail")
                if thumb:
                    thumb = thumb.replace("http://", "https://")
                out.append(
                    {
                        "title": info.get("title") or "",
                        "authors": info.get("authors") or [],
                        "description": info.get("description") or "",
                        "language": info.get("language") or "",
                        "page_count": info.get("pageCount"),
                        "thumbnail": thumb,
                        "key": None,
                    }
                )
            if out:
                return out
        except Exception:  # noqa: BLE001
            pass

    # Open Library (no key required).
    try:
        with httpx.Client(timeout=TIMEOUT) as client:
            resp = client.get(SEARCH_URL, params={"q": query, "limit": max_results})
            resp.raise_for_status()
            data = resp.json()
    except Exception:  # noqa: BLE001
        return []
    out = []
    for doc in data.get("docs", []) or []:
        cover_id = doc.get("cover_i")
        thumb = COVER_URL.format(cover_id=cover_id) if cover_id else None
        authors = doc.get("author_name") or []
        first_sentence = doc.get("first_sentence")
        snippet = ""
        if isinstance(first_sentence, list) and first_sentence:
            snippet = first_sentence[0]
        elif isinstance(first_sentence, str):
            snippet = first_sentence
        out.append(
            {
                "title": doc.get("title") or "",
                "authors": authors,
                "description": snippet,
                "language": (doc.get("language") or [""])[0] if doc.get("language") else "",
                "page_count": doc.get("number_of_pages_median"),
                "thumbnail": thumb,
                "key": doc.get("key"),
            }
        )
    return out


def fetch_description(key: Optional[str]) -> str:
    if not key:
        return ""
    try:
        with httpx.Client(timeout=TIMEOUT) as client:
            resp = client.get(WORK_URL.format(key=key))
            resp.raise_for_status()
            data = resp.json()
    except Exception:  # noqa: BLE001
        return ""
    desc = data.get("description")
    if isinstance(desc, dict):
        desc = desc.get("value", "")
    return str(desc or "")


def download_image(url: str) -> Optional[bytes]:
    if not url:
        return None
    try:
        with httpx.Client(timeout=TIMEOUT, follow_redirects=True) as client:
            resp = client.get(url)
            resp.raise_for_status()
            if not resp.content:
                return None
            return resp.content
    except Exception:  # noqa: BLE001
        return None


def apply_online_metadata(book: EpubBook, chosen: Dict[str, object], download_cover: bool = True) -> List[str]:
    from lxml import etree

    OPF_NS = "http://www.idpf.org/2007/opf"
    DC_NS = "http://purl.org/dc/elements/1.1/"

    opf = etree.parse(str(book.opf_abs_path))
    root = opf.getroot()
    meta = root.find(f"{{{OPF_NS}}}metadata")
    manifest = root.find(f"{{{OPF_NS}}}manifest")

    def set_dc(name: str, value: str) -> bool:
        if not value:
            return False
        el = meta.find(f"{{{DC_NS}}}{name}")
        if el is None:
            el = etree.SubElement(meta, f"{{{DC_NS}}}{name}")
        if (el.text or "").strip():
            return False
        el.text = value
        return True

    changes: List[str] = []
    title = str(chosen.get("title") or "").strip()
    if title and set_dc("title", title):
        changes.append(f"Başlık → {title}")
    authors = chosen.get("authors") or []
    if authors:
        author_str = ", ".join(str(a) for a in authors)
        if set_dc("creator", author_str):
            changes.append(f"Yazar → {author_str}")
    description = str(chosen.get("description") or "").strip()
    if description:
        if set_dc("description", description[:2000]):
            changes.append("Açıklama eklendi")
    language = str(chosen.get("language") or "").strip()
    if language and set_dc("language", language):
        changes.append(f"Dil → {language}")

    if download_cover:
        thumb = chosen.get("thumbnail")
        if isinstance(thumb, str) and thumb:
            data = download_image(thumb)
            if data:
                opf_dir = book.opf_abs_path.parent
                img_dir = opf_dir / "images"
                img_dir.mkdir(parents=True, exist_ok=True)
                img_name = "cover_online.jpg"
                img_rel = "images/" + img_name
                (img_dir / img_name).write_bytes(data)
                existing = {it.get("id") for it in manifest.findall(f"{{{OPF_NS}}}item")}
                item_id = "cover-image-online"
                if item_id in existing:
                    item_id = "cover-image-online-2"
                item = etree.SubElement(manifest, f"{{{OPF_NS}}}item")
                item.set("id", item_id)
                item.set("href", img_rel)
                item.set("media-type", "image/jpeg")
                has_cover_meta = any(
                    m.get("name") == "cover" for m in meta.findall(f"{{{OPF_NS}}}meta")
                )
                if not has_cover_meta:
                    m = etree.SubElement(meta, f"{{{OPF_NS}}}meta")
                    m.set("name", "cover")
                    m.set("content", item_id)
                changes.append("Kapak görseli indirildi ve eklendi")
            else:
                changes.append("Kapak görseli indirilemedi")

    opf.write(str(book.opf_abs_path), encoding="utf-8", xml_declaration=True)
    return changes