"""Toplu işlem: bir klasördeki tüm EPUB'ları sırayla işler.

Dosya adı `_fixed.epub` ile bitenler ve gizli dosyalar atlanır; böylece bir
önceki çalıştırmanın çıktıları yeniden işlenmez. Her kitap kendi raporunu ve
yedeğini üretir.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional

from core.models import AppConfig
from core.pipeline import JobReport, JobOptions, run_job


@dataclass
class BatchItem:
    source: Path
    report: Optional[JobReport] = None
    error: str = ""


@dataclass
class BatchReport:
    folder: Path
    items: List[BatchItem] = field(default_factory=list)

    @property
    def processed(self) -> int:
        return sum(1 for i in self.items if i.report is not None)

    @property
    def failed(self) -> int:
        return sum(1 for i in self.items if i.error)


def find_epubs(folder: Path) -> List[Path]:
    folder = Path(folder)
    found: List[Path] = []
    for path in sorted(folder.iterdir()):
        if not path.is_file() or path.suffix.lower() != ".epub":
            continue
        if path.name.startswith("."):
            continue
        if path.name.endswith("_fixed.epub"):
            continue
        found.append(path)
    return found


def run_batch(
    folder: Path,
    config: AppConfig,
    options: JobOptions,
    root: Path,
    on_book: Optional[Callable[[int, int, Path], None]] = None,
    on_progress: Optional[Callable[[str, float], None]] = None,
) -> BatchReport:
    batch = BatchReport(folder=Path(folder))
    files = find_epubs(folder)
    total = len(files)
    batch_id = options.batch_id or f"batch-{int(time.time())}"
    options.batch_id = batch_id

    for index, path in enumerate(files, start=1):
        if on_book:
            on_book(index, total, path)
        item = BatchItem(source=path)
        try:
            opts = JobOptions(**{**options.__dict__, "batch_id": batch_id})
            # preserve output path default (None) so it is derived per book
            opts.output_path = None
            item.report = run_job(path, config, opts, root, progress=on_progress)
        except Exception as exc:  # noqa: BLE001 - keep going on per-file failures
            item.error = str(exc)
        batch.items.append(item)
    return batch
