"""Persists a completed preview so the approval step can be resumed."""
from __future__ import annotations

import json
import os
from dataclasses import fields
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from core.models import ChapterCandidate, FixProposal, JobStats
from core.paths import app_data_dir
from core.pipeline import JobOptions, JobReport


def _path() -> Path:
    return app_data_dir() / "pending_preview.json"


def _serializable_options(options: JobOptions) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for item in fields(JobOptions):
        name = item.name
        if name in {"user_dict", "cancel_event"}:
            continue
        value = getattr(options, name)
        if isinstance(value, Path):
            value = str(value)
        result[name] = value
    return result


def save_pending_preview(
    report: JobReport,
    options: JobOptions,
    chosen: Optional[list[ChapterCandidate]],
    preview_candidates: Optional[list[ChapterCandidate]],
) -> None:
    if not report.work_dir or not Path(report.work_dir).exists():
        return
    payload = {
        "source": report.source,
        "work_dir": report.work_dir,
        "options": _serializable_options(options),
        "chosen": [c.__dict__ for c in chosen] if chosen else None,
        "preview_candidates": [c.__dict__ for c in preview_candidates]
        if preview_candidates
        else None,
        "report": {
            "source": report.source,
            "title": report.title,
            "stats": report.stats.__dict__,
            "sanitizer": report.sanitizer,
            "chapters": report.chapters,
            "proposals": report.proposals,
            "proposals_detail": [p.__dict__ for p in report.proposals_detail],
            "work_dir": report.work_dir,
            "metadata_changes": report.metadata_changes,
            "headings": report.headings,
            "heading_fixes": report.heading_fixes,
            "heading_llm": report.heading_llm,
            "link_fixes": report.link_fixes,
            "layout": report.layout,
            "batch_id": report.batch_id,
            "errors": report.errors,
        },
    }
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(temp, 0o600)
    temp.replace(path)


def clear_pending_preview() -> None:
    try:
        _path().unlink(missing_ok=True)
    except OSError:
        pass


def load_pending_preview() -> Optional[Tuple[JobReport, JobOptions, Optional[list[ChapterCandidate]], Optional[list[ChapterCandidate]]]]:
    path = _path()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        work_dir = Path(data["work_dir"])
        source = Path(data["source"])
        if not work_dir.exists() or not source.exists():
            clear_pending_preview()
            return None
        raw_report = data["report"]
        report = JobReport(
            source=str(raw_report.get("source", source)),
            title=str(raw_report.get("title", "")),
            stats=JobStats(**(raw_report.get("stats") or {})),
            sanitizer=raw_report.get("sanitizer") or {},
            chapters=raw_report.get("chapters") or [],
            proposals=raw_report.get("proposals") or [],
            proposals_detail=[FixProposal(**p) for p in raw_report.get("proposals_detail", [])],
            work_dir=str(raw_report.get("work_dir") or work_dir),
            metadata_changes=raw_report.get("metadata_changes") or [],
            headings=raw_report.get("headings") or {},
            heading_fixes=raw_report.get("heading_fixes") or {},
            heading_llm=raw_report.get("heading_llm") or {},
            link_fixes=raw_report.get("link_fixes") or {},
            layout=raw_report.get("layout") or {},
            batch_id=str(raw_report.get("batch_id", "")),
            errors=raw_report.get("errors") or [],
        )
        raw_options = dict(data.get("options") or {})
        for name in ("output_path", "report_path", "report_dir"):
            if raw_options.get(name):
                raw_options[name] = Path(raw_options[name])
        allowed = {f.name for f in fields(JobOptions)} - {"user_dict", "cancel_event"}
        options = JobOptions(**{k: v for k, v in raw_options.items() if k in allowed})

        def candidates(raw: Any) -> Optional[list[ChapterCandidate]]:
            return [ChapterCandidate(**item) for item in raw] if raw else None

        return report, options, candidates(data.get("chosen")), candidates(data.get("preview_candidates"))
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        clear_pending_preview()
        return None
