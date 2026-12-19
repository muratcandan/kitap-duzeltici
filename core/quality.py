"""Lightweight post-save EPUB quality checks for the desktop report."""
from __future__ import annotations

from pathlib import Path
from typing import Dict

from core.epub_io import validate_packaged_epub


def inspect_epub(path: Path) -> Dict[str, object]:
    archive_stats: Dict[str, int] = {"files": 0, "images": 0}
    errors = (
        validate_packaged_epub(path, archive_stats)
        if path.exists()
        else ["Dosya yok."]
    )
    return {
        "valid": not errors,
        "errors": errors,
        "files": archive_stats["files"],
        "images": archive_stats["images"],
    }
